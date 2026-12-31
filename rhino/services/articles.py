"""Articles, their ingestions and revisions, and the relationships between them."""

import datetime as dt
import re

from sqlalchemy import delete, func, select

from ..errors import NotFound, RestError
from ..models import (
    Article,
    ArticleFile,
    ArticleIngestion,
    ArticleItem,
    ArticleRelationship,
    ArticleRevision,
)
from ..storage import ObjectRef
from ..xml.article import parse_related_articles

MAX_PAGE_SIZE = 1000


def get_article(session, doi):
    return session.scalar(select(Article).where(Article.doi == doi.name))


def read_article(session, doi):
    article = get_article(session, doi)
    if article is None:
        raise NotFound(f"Article not found: {doi}")
    return article


def read_articles(session, dois):
    """Look up distinct articles, in the order given. Returns them with the names not found."""
    names = list(dict.fromkeys(doi.name for doi in dois))
    found = {}
    for name in names:
        article = session.scalar(select(Article).where(Article.doi == name))
        if article is not None:
            found[name] = article
    return list(found.values()), [name for name in names if name not in found]


def read_ingestion(session, doi, number):
    ingestion = session.scalar(
        select(ArticleIngestion)
        .join(ArticleIngestion.article)
        .where(Article.doi == doi.name, ArticleIngestion.ingestion_number == number)
    )
    if ingestion is None:
        raise NotFound(f"Ingestion not found: {doi}, ingestion {number}")
    return ingestion


def _revisions_of(doi):
    return (
        select(ArticleRevision)
        .join(ArticleRevision.ingestion)
        .join(ArticleIngestion.article)
        .where(Article.doi == doi.name)
    )


def get_revision(session, doi, number):
    return session.scalar(_revisions_of(doi).where(ArticleRevision.revision_number == number))


def read_revision(session, doi, number):
    revision = get_revision(session, doi, number)
    if revision is None:
        raise NotFound(f"Revision not found: {doi}, revision {number}")
    return revision


def list_revisions(session, doi):
    return session.scalars(_revisions_of(doi).order_by(ArticleRevision.revision_number)).all()


def get_latest_revision(session, article):
    return session.scalar(
        select(ArticleRevision)
        .join(ArticleRevision.ingestion)
        .where(ArticleIngestion.article_id == article.id)
        .order_by(ArticleRevision.revision_number.desc())
        .limit(1)
    )


def read_latest_revision(session, article):
    revision = get_latest_revision(session, article)
    if revision is None:
        raise NotFound(f"No revisions found for {article.doi}")
    return revision


def find_revisions_dated(session, column, start, end, bucket=None):
    """Revisions whose ingestion has a date (``column``) within an inclusive range."""
    query = (
        select(ArticleRevision)
        .join(ArticleRevision.ingestion)
        .where(column >= start, column <= end)
        .order_by(ArticleRevision.id)
    )
    if bucket is not None:
        query = query.where(ArticleIngestion.files.any(ArticleFile.bucket_name == bucket))
    return session.scalars(query).all()


def list_dois(session, page, page_size, oldest_first=False, since=None):
    page_size = min(max(page_size, 1), MAX_PAGE_SIZE)
    query = select(Article.doi)
    if since is not None:
        query = query.where(Article.created >= since)
    created = Article.created.asc() if oldest_first else Article.created.desc()
    query = query.order_by(created, Article.id).limit(page_size)
    return session.scalars(query.offset((max(page, 1) - 1) * page_size)).all()


def parse_since(rule, now):
    """Turn an age such as ``3m`` into a time. Unrecognized rules mean no limit.

    The units are years, months, days and hours. A bare number is in minutes.
    """
    match = re.fullmatch(r"(\d+)([ymdh]?)", (rule or "").strip().lower())
    if match is None:
        return None
    count, unit = int(match[1]), match[2]
    try:
        if unit in ("y", "m"):
            month_index = now.year * 12 + now.month - 1 - count * (12 if unit == "y" else 1)
            year, month = divmod(month_index, 12)
            first = now.replace(year=year, month=month + 1, day=1)
            next_month = (first + dt.timedelta(days=31)).replace(day=1)
            last_day = (next_month - dt.timedelta(days=1)).day
            return first.replace(day=min(now.day, last_day))
        return now - dt.timedelta(**{{"d": "days", "h": "hours", "": "minutes"}[unit]: count})
    except (OverflowError, ValueError):
        return None


# Files


def file_ref(file):
    return ObjectRef(file.bucket_name, file.crepo_key, file.crepo_uuid)


def read_item_file(session, article_doi, number, item_doi, file_type):
    ingestion = read_ingestion(session, article_doi, number)
    item = session.scalar(
        select(ArticleItem).where(
            ArticleItem.ingestion_id == ingestion.id, ArticleItem.doi == item_doi.name
        )
    )
    if item is None:
        raise NotFound(f"Item not found: {item_doi} in {article_doi}, ingestion {number}")
    file = item.file(file_type)
    if file is None:
        raise NotFound(f"Unrecognized article file: {item_doi}, type {file_type}")
    return file


def manuscript_file(ingestion):
    for item in ingestion.items:
        if item.doi == ingestion.article.doi:
            file = item.file("manuscript")
            if file is not None:
                return file
    raise NotFound(f"Manuscript not found for {ingestion.article.doi}")


def read_manuscript(storage, ingestion):
    return storage.get(file_ref(manuscript_file(ingestion))).read()


# Writing revisions


def create_revision(session, storage, doi, ingestion_number):
    """Publish an ingestion under the next revision number."""
    ingestion = read_ingestion(session, doi, ingestion_number)
    latest = get_latest_revision(session, ingestion.article)
    number = 1 + (latest.revision_number if latest else 0)
    revision = ArticleRevision(ingestion=ingestion, revision_number=number)
    session.add(revision)
    refresh_relationships(session, storage, revision)
    return revision


def write_revision(session, storage, doi, number, ingestion_number):
    """Point a given revision number at an ingestion, creating the revision if necessary."""
    if number < 1:
        raise RestError("Revision numbers start at 1")
    ingestion = read_ingestion(session, doi, ingestion_number)
    previous_latest = get_latest_revision(session, ingestion.article)
    was_latest_at = previous_latest.revision_number if previous_latest else 0
    revision = get_revision(session, doi, number)
    if revision is None:
        revision = ArticleRevision(ingestion=ingestion, revision_number=number)
        session.add(revision)
    else:
        revision.ingestion = ingestion
    if number >= was_latest_at:
        refresh_relationships(session, storage, revision)
    return revision


def delete_revision(session, storage, doi, number):
    revision = read_revision(session, doi, number)
    article = revision.ingestion.article
    was_latest = get_latest_revision(session, article) is revision
    session.delete(revision)
    session.flush()
    if was_latest:
        latest = get_latest_revision(session, article)
        if latest is not None:
            refresh_relationships(session, storage, latest)


# Relationships

_INVERSE_TYPES = {
    "commentary": "commentary-article",
    "companion": "companion",
    "corrected-article": "correction-forward",
    "retracted-article": "retraction-forward",
    "object-of-concern": "concern-forward",
    "updated-article": "update-forward",
}
INVERSE_TYPES = _INVERSE_TYPES | {v: k for k, v in _INVERSE_TYPES.items()}
_TYPE_ALIASES = {
    "corrrection-forward": "correction-forward",  # misspelled in some manuscripts
    "article-commentary": "commentary-article",
}


def canonical_type(relationship_type):
    return _TYPE_ALIASES.get(relationship_type, relationship_type)


def invert_type(relationship_type):
    relationship_type = canonical_type(relationship_type)
    return INVERSE_TYPES.get(relationship_type, relationship_type + "-inverted")


def refresh_relationships(session, storage, revision):
    """Replace an article's outgoing relationships with those in its newly latest manuscript.

    Links to articles that aren't in the system are left out.
    """
    source = revision.ingestion.article
    related = parse_related_articles(read_manuscript(storage, revision.ingestion))
    session.execute(
        delete(ArticleRelationship).where(ArticleRelationship.source_article_id == source.id)
    )
    for link in related:
        target = get_article(session, link.doi)
        if target is not None:
            if link.type is None:
                raise RestError(f"Related article has no type: {link.doi}")
            session.add(
                ArticleRelationship(
                    source_article=source,
                    target_article=target,
                    type=link.type,
                    specific_use=link.specific_use,
                )
            )


def list_relationships(session, article):
    """Return ``(other article, type, specific use)`` for both directions, without repeats."""
    rows = session.scalars(
        select(ArticleRelationship)
        .where(
            (ArticleRelationship.source_article_id == article.id)
            | (ArticleRelationship.target_article_id == article.id)
        )
        .order_by(ArticleRelationship.target_article_id == article.id, ArticleRelationship.id)
    )
    found = {}
    for r in rows:
        if r.source_article_id == article.id:
            entry = (r.target_article, canonical_type(r.type), r.specific_use)
        else:
            entry = (r.source_article, invert_type(r.type), r.specific_use)
        found.setdefault((entry[0].id, *entry[1:]), entry)
    return list(found.values())


def last_ingestion_number(session, article):
    return (
        session.scalar(
            select(func.max(ArticleIngestion.ingestion_number)).where(
                ArticleIngestion.article_id == article.id
            )
        )
        or 0
    )
