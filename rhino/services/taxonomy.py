"""Subject categories of articles, assigned by a remote text-classification server."""

import datetime as dt
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from html import escape as escape_html
from xml.sax.saxutils import escape as escape_xml

from sqlalchemy import select

from ..db import begin_write
from ..errors import RestError
from ..models import ArticleCategoryAssignment, ArticleCategoryAssignmentFlag, Category
from ..xml.engine import XmlContentError, on_saxon_thread
from . import articles

log = logging.getLogger(__name__)

# How many of the most heavily weighted subjects to assign to each article.
CATEGORY_COUNT = 8
_UNCATEGORIZED_ARTICLE_TYPES = ("correction", "expression of concern", "retraction")
_TIMEOUT_SECONDS = 60

_REQUEST = """\
<TMMAI project='{thesaurus}' location = '.'>
  <Method name='getSuggestedTermsFullPathsPlos' returnType='java.util.Vector'/>
  <VectorParam>
    <VectorElement>
{document}    </VectorElement>
  </VectorParam>
</TMMAI>"""
_DOCUMENT = """\
      <doc>
        <header>
          <publication-date>{date}</publication-date>
          <journal-title>{journal}</journal-title>
          <article-type>{article_type}</article-type>
          <article-id pub-id-type="doi">{doi}</article-id>
        </header>
        <content>
          {content}
        </content>
      </doc>
"""

# For example "<TERM>/People and places/Demography|(7) demographics(7)</TERM>". The server
# sometimes returns a term that isn't a full path (with no leading slash), which is unusable.
_TERM = re.compile(r"<TERM>\s*(/.*)\|\s*\((\d+)\).*</TERM>")
_QUOTES = {'"': "&quot;", "'": "&apos;"}


class TaxonomyError(RestError):
    """The classification server could not be used."""

    def __init__(self, message, status=502):
        super().__init__(message, status)


@dataclass(frozen=True)
class WeightedTerm:
    path: str
    weight: int

    @property
    def leaf(self):
        return self.path.rsplit("/", 1)[-1]


@on_saxon_thread
def categorization_content(parse, manuscript):
    """The text to classify an article by: its title, abstracts and body."""
    nodes = parse(manuscript).find_all("(//article-title)[1]|//abstract|(//body)[1]")
    order = ("article-title", "abstract", "body")
    return "\n".join(n.text for n in sorted(nodes, key=lambda n: order.index(n.name))).strip()


@on_saxon_thread
def _vector_elements(parse, response):
    return [node.text for node in parse(response).find_all("//VectorElement")]


def raw_terms(session, storage, config, article):
    """Classify the latest revision. Returns the text that was sent, and the terms received."""
    if not (config.taxonomy.server and config.taxonomy.thesaurus):
        raise TaxonomyError("The taxonomy server is not configured", 503)
    ingestion = articles.read_latest_revision(session, article).ingestion
    content = categorization_content(articles.read_manuscript(storage, ingestion))
    document = _DOCUMENT.format(
        date=ingestion.publication_date.isoformat(),
        journal=escape_xml(ingestion.journal.title or ""),
        article_type=escape_xml(ingestion.article_type or ""),
        doi=escape_xml(article.doi),
        content=escape_xml(content, _QUOTES),
    )
    # The document is itself passed as text inside the request's XML.
    message = _REQUEST.format(
        thesaurus=escape_xml(config.taxonomy.thesaurus, _QUOTES),
        document=escape_xml(document, _QUOTES),
    )
    try:
        elements = _vector_elements(_post(config.taxonomy.server, message))
    except XmlContentError as e:
        raise TaxonomyError("Invalid XML returned from the taxonomy server") from e
    terms = elements[1:-1]  # the first and last elements only delimit the list
    if not terms:
        log.error("Taxonomy server returned 0 terms. %s", article.doi)
    return content, terms


def _post(url, message):
    request = urllib.request.Request(
        url, message.encode("utf-8"), {"Content-Type": "application/xml; charset=UTF-8"}
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            return response.read()
    except (urllib.error.URLError, OSError) as e:
        log.error("Taxonomy server request failed", exc_info=e)
        raise TaxonomyError("The taxonomy server is not available") from e


def clean_terms(terms):
    return [term.replace("<TERM>", "").replace("</TERM>", "") for term in terms]


def terms_and_text_html(text, terms):
    body = "\n".join([text, "", *clean_terms(terms)])
    return f"<pre>{escape_html(body)}</pre>"


def parse_term(raw):
    match = _TERM.search(raw)
    if match is None:
        raise TaxonomyError(f"Invalid syntax in taxonomy server response: {raw}")
    return WeightedTerm(match[1], int(match[2]))


def most_weighted(terms, leaf_count):
    """Keep every path that ends in one of the most heavily weighted leaves, heaviest first."""
    ordered = sorted(terms, key=lambda term: -term.weight)
    leaves = list(dict.fromkeys(term.leaf for term in ordered))[:leaf_count]
    return [term for term in ordered if term.leaf in leaves]


def populate_categories(session, storage, config, article):
    """Replace the article's category assignments with freshly classified ones."""
    ingestion = articles.read_latest_revision(session, article).ingestion
    if (ingestion.article_type or "").lower() in _UNCATEGORIZED_ARTICLE_TYPES:
        return
    _, raw = raw_terms(session, storage, config, article)
    terms = [
        term
        for term in map(parse_term, raw)
        if not term.path.startswith(config.taxonomy.category_blacklist)
    ]
    if not terms:
        log.error("No usable terms. Cannot populate categories. %s", article.doi)
        return
    begin_write(session)
    assign_categories(session, article, most_weighted(terms, CATEGORY_COUNT))


def assign_categories(session, article, terms):
    weights = {}
    for term in terms:
        weights.setdefault(term.path, term.weight)
    stale = {a.category.path: a for a in assignments_of(session, article)}
    for path, weight in weights.items():
        assignment = stale.pop(path, None)
        if assignment is not None:
            assignment.weight = weight
            continue
        category = session.scalar(select(Category).where(Category.path == path))
        if category is None:
            category = Category(path=path)
        session.add(ArticleCategoryAssignment(article=article, category=category, weight=weight))
    for assignment in stale.values():
        session.delete(assignment)


def assignments_of(session, article):
    return session.scalars(
        select(ArticleCategoryAssignment)
        .where(ArticleCategoryAssignment.article_id == article.id)
        .order_by(ArticleCategoryAssignment.weight.desc(), ArticleCategoryAssignment.category_id)
    ).all()


def categories_with_term(session, article, term):
    """The article's categories whose path ends in ``term``."""
    return [
        a.category
        for a in assignments_of(session, article)
        if a.category.path.rsplit("/", 1)[-1] == term
    ]


def _flags(session, article, category, user_id):
    return session.scalars(
        select(ArticleCategoryAssignmentFlag).where(
            ArticleCategoryAssignmentFlag.article_id == article.id,
            ArticleCategoryAssignmentFlag.category_id == category.id,
            ArticleCategoryAssignmentFlag.user_profile_id == user_id
            if user_id is not None
            else ArticleCategoryAssignmentFlag.user_profile_id.is_(None),
        )
    ).all()


def add_flag(session, article, category, user_id):
    """Flag a category as wrong. A known user can do so once; anonymous flags accumulate."""
    if user_id is not None and _flags(session, article, category, user_id):
        return
    session.add(
        ArticleCategoryAssignmentFlag(article=article, category=category, user_profile_id=user_id)
    )


def remove_flag(session, article, category, user_id):
    flags = _flags(session, article, category, user_id)
    # Anonymous users are indistinguishable, so take back just one flag on their behalf.
    for flag in flags if user_id is not None else flags[:1]:
        session.delete(flag)


def flags_created_between(session, start, end):
    return session.scalars(
        select(ArticleCategoryAssignmentFlag)
        .where(
            ArticleCategoryAssignmentFlag.created >= dt.datetime.combine(start, dt.time()),
            ArticleCategoryAssignmentFlag.created
            < dt.datetime.combine(end + dt.timedelta(days=1), dt.time()),
        )
        .order_by(ArticleCategoryAssignmentFlag.id)
    ).all()
