"""Metadata from an article manuscript in the NLM/JATS vocabulary."""

import datetime as dt
from dataclasses import dataclass

from ..doi import Doi
from .engine import XmlContentError, normalize_space, on_saxon_thread

_META = "/article/front/article-meta"
_JOURNAL_META = "/article/front/journal-meta"

# Elements that can be an asset on their own.
_ASSETS = "//supplementary-material|//inline-formula|//disp-formula|//graphic|//sub-article"
# Elements that can be an asset if they contain a <graphic>.
_GRAPHIC_PARENTS = ("table-wrap", "fig", "disp-formula")


@dataclass(frozen=True)
class AssetMetadata:
    doi: str
    title: str
    description: str


@dataclass(frozen=True)
class RelatedArticle:
    doi: Doi
    type: str | None
    specific_use: str | None


@dataclass(frozen=True)
class Manuscript:
    doi: Doi
    # Scalar fields in the order, and under the names, in which the API presents them.
    fields: dict
    editors: list[dict]
    related_articles: list[RelatedArticle]
    assets: list[AssetMetadata]
    # Names of the elements that represent each asset.
    asset_elements: dict[Doi, list[str]]
    revision_date: dt.date | None
    publication_stage: str | None


@on_saxon_thread
def parse_manuscript(parse, data, revision_date_name=None, publication_stage_name=None):
    """Read everything Rhino stores or serves about a manuscript, except its authors.

    The two names are those of the ``custom-meta`` entries that hold optional values.
    """
    root = parse(data)
    doi = root.read(f"{_META}/article-id[@pub-id-type='doi']")
    if doi is None:
        raise XmlContentError("DOI not found")
    doi = Doi(doi)
    asset_nodes = _find_asset_nodes(root)
    revision_date, publication_stage = _custom_metadata(
        root, revision_date_name, publication_stage_name
    )
    return Manuscript(
        doi=doi,
        fields=_fields(root, doi),
        editors=[
            _person(n)
            for n in root.find_all(f"{_META}/contrib-group/contrib[@contrib-type='editor']/name")
        ],
        related_articles=_related_articles(root),
        assets=[_asset_metadata(d, nodes) for d, nodes in asset_nodes.items()],
        asset_elements={d: [n.name for n in nodes] for d, nodes in asset_nodes.items()},
        revision_date=revision_date,
        publication_stage=publication_stage,
    )


@on_saxon_thread
def parse_related_articles(parse, data):
    return _related_articles(parse(data))


def _fields(root, doi):
    if root.find(f"{_JOURNAL_META}/issn") is None:
        raise XmlContentError("Required eIssn tag is omitted")
    abstract = root.find(f"{_META}/abstract")
    description = (
        root.find(f"{_META}/abstract[@abstract-type='toc']")
        or root.find(f"{_META}/abstract[@abstract-type='summary']")
        or abstract
    )
    return {
        "doi": doi.name,
        "title": _markup(root.find(f"{_META}/title-group/article-title")),
        "eIssn": root.read(f"{_JOURNAL_META}/issn[@pub-type='epub']")
        or root.read(f"{_JOURNAL_META}/issn"),
        "journalName": root.read(f"{_JOURNAL_META}/journal-title-group/journal-title"),
        "description": _markup(description),
        "abstractText": _markup(abstract),
        "rights": _rights(root),
        "language": (root.read("/article/@xml:lang") or "en").lower(),
        "format": "text/xml",
        "pageCount": _page_count(root),
        "eLocationId": root.read(f"{_META}/elocation-id"),
        "publicationDate": _publication_date(root),
        "volume": root.read(f"{_META}/volume"),
        "issue": root.read(f"{_META}/issue"),
        "publisherLocation": root.read(f"{_JOURNAL_META}/publisher/publisher-loc"),
        "publisherName": root.read(f"{_JOURNAL_META}/publisher/publisher-name"),
        "url": doi.as_uri(),
        "nlmArticleType": root.read("/article/@article-type"),
        "articleType": _heading(root),
    }


def _markup(node):
    return normalize_space(node.xml) if node else None


def _rights(root):
    permissions = f"{_META}/permissions"
    statement = root.read(f"{permissions}/copyright-statement")
    if statement is not None:
        return statement
    holder = root.read(f"{permissions}/copyright-holder")
    license_text = root.read(f"{permissions}/license/license-p")
    if license_text is None:
        raise XmlContentError("Required license statement is omitted")
    return license_text if holder is None else f"{holder}. {license_text}"


def _page_count(root):
    count = root.read(f"{_META}/counts/page-count/@count")
    try:
        return None if count is None else int(count)
    except ValueError:
        raise XmlContentError("Expected number for page count") from None


def _publication_date(root):
    node = root.find(f"{_META}/pub-date[@pub-type='epub']") or root.find(
        f"{_META}/pub-date[@publication-format='electronic']"
    )
    if node is None:
        raise XmlContentError("Electronic publication date not found")
    parts = [node.read(name) for name in ("year", "month", "day")]
    try:
        return dt.date(*(int(part or "") for part in parts))
    except ValueError:
        raise XmlContentError(f"Invalid publication date: {parts}") from None


def _heading(root):
    headings = root.find_all(
        f"{_META}/article-categories/subj-group[@subj-group-type='heading']/subject"
    )
    if len(headings) > 1:
        raise XmlContentError(
            'Must not contain more than one subject group with subj-group-type="heading"'
        )
    return normalize_space(headings[0].text) if headings else None


def _person(node):
    style = node.read("@name-style")
    surname, given_names, suffix = (node.read(n) for n in ("surname", "given-names", "suffix"))
    if surname is None:
        raise XmlContentError(f"Required surname is omitted from node: {normalize_space(node.xml)}")
    if style == "western":
        parts = (given_names, surname, suffix)
    elif style == "eastern":
        parts = (surname, given_names, suffix)
    else:
        raise XmlContentError(f"Invalid name-style: {style}")
    return {
        "fullName": " ".join(p for p in parts if p),
        "givenNames": given_names or "",
        "surname": surname,
        "suffix": suffix or "",
    }


def _related_articles(root):
    related = []
    for node in root.find_all("//related-article"):
        doi = _href(node)
        if doi is None:
            raise XmlContentError(f"Related article has no doi. node id: {node.read('@id')}")
        related.append(
            RelatedArticle(Doi(doi), node.read("@related-article-type"), node.read("@specific-use"))
        )
    return related


def _custom_metadata(root, revision_date_name, publication_stage_name):
    values = {}
    for node in root.find_all("//custom-meta-group/custom-meta"):
        values.setdefault(node.read("meta-name"), []).append(node.read("meta-value") or "")

    def single(name):
        found = values.get(name, []) if name else []
        if len(found) > 1:
            raise XmlContentError(
                "Must not have more than one custom-meta node with "
                f"<meta-name>{name}</meta-name>. Values: {found}"
            )
        return found[0] if found else None

    revision_date = single(revision_date_name)
    if revision_date is not None:
        try:
            revision_date = dt.date.fromisoformat(revision_date)
        except ValueError:
            raise XmlContentError(
                f"'{revision_date_name}' custom-meta value must be an ISO-8601 date"
            ) from None
    return revision_date, single(publication_stage_name)


def _href(node):
    """The node's own xlink:href or, failing that, the first one inside it."""
    href = node.find("(descendant-or-self::*/@xlink:href)[1]")
    return href.text if href else None


def _asset_doi(node):
    if node.name == "sub-article":
        return node.read("front-stub/article-id[@pub-id-type='doi']")
    if node.name == "disp-formula":
        return node.read("object-id[@pub-id-type='doi']") or _href(node)
    return _href(node)


def _find_asset_nodes(root):
    nodes_by_doi = {}
    for node in root.find_all(_ASSETS):
        doi = _asset_doi(node)
        if doi is None:
            continue
        if node.name == "graphic":
            # The asset is really the figure or table that the graphic depicts.
            parent = node.find("..")
            if parent.name in _GRAPHIC_PARENTS:
                node = parent
            elif parent.name == "alternatives":
                node = parent.find("..")
        nodes_by_doi.setdefault(Doi(doi), []).append(node)
    return nodes_by_doi


def _asset_metadata(doi, nodes):
    candidates = []
    for node in nodes:
        if node.name == "sub-article":
            title = node.read("front-stub/title-group/article-title")
            description = node.read("@article-type")
        else:
            title = node.read("label")
            description = _markup(node.find("caption"))
        candidate = AssetMetadata(doi.name, title or "", description or "")
        if candidate not in candidates:
            candidates.append(candidate)
    return disambiguate_assets(candidates)


def disambiguate_assets(candidates):
    """Pick the most informative of several descriptions of one asset.

    The others may leave fields out, but it's an error for them to disagree.
    """
    best = min(candidates, key=lambda a: (not a.title, not a.description))
    ambiguous = [
        a
        for a in candidates
        if a.title not in ("", best.title) or a.description not in ("", best.description)
    ]
    if ambiguous:
        raise XmlContentError(f"Ambiguous asset nodes: {best}, {ambiguous}")
    return best
