"""Journals, volumes and issues."""

from sqlalchemy import select

from ..doi import Doi
from ..errors import NotFound, RestError
from ..models import Issue, IssueArticle, Journal, Volume
from . import articles


def list_journals(session):
    return session.scalars(select(Journal).order_by(Journal.id)).all()


def get_journal(session, key):
    return session.scalar(select(Journal).where(Journal.journal_key == key))


def read_journal(session, key):
    journal = get_journal(session, key)
    if journal is None:
        raise NotFound(f"No journal found with key: {key}")
    return journal


def get_volume(session, doi):
    return session.scalar(select(Volume).where(Volume.doi == doi.name))


def read_volume(session, doi, journal_key=None):
    """Find a volume and, if a journal is given, insist that the volume belongs to it."""
    volume = get_volume(session, doi)
    if volume is None or (journal_key and volume.journal.journal_key != journal_key):
        raise NotFound(f"Volume not found with DOI: {doi}")
    return volume


def get_issue(session, doi):
    return session.scalar(select(Issue).where(Issue.doi == doi.name))


def read_issue(session, doi, journal_key=None, volume_doi=None):
    issue = get_issue(session, doi)
    if (
        issue is None
        or (volume_doi and issue.volume.doi != volume_doi.name)
        or (journal_key and issue.volume.journal.journal_key != journal_key)
    ):
        raise NotFound(f"Issue not found with DOI: {doi}")
    return issue


def set_current_issue(session, journal, issue_doi):
    issue = read_issue(session, Doi(issue_doi))
    if issue.volume.journal_id != journal.id:
        raise RestError(
            f"Issue with DOI {issue.doi} not found in journal with key {journal.journal_key}"
        )
    journal.current_issue = issue


def create_volume(session, journal_key, doi, display_name):
    if not doi:
        raise RestError("Volume DOI required")
    journal = read_journal(session, journal_key)
    volume = Volume(display_name=display_name or "")
    _set_volume_doi(session, volume, Doi(doi))
    journal.volumes.append(volume)
    return volume


def update_volume(session, volume, doi=None, display_name=None):
    if doi is not None:
        _set_volume_doi(session, volume, Doi(doi))
    if display_name is not None:
        volume.display_name = display_name


def _set_volume_doi(session, volume, doi):
    existing = get_volume(session, doi)
    if existing is not None and existing is not volume:
        raise RestError(f"Volume already exists with DOI: {doi}")
    volume.doi = doi.name


def delete_volume(session, volume):
    if volume.issues:
        raise RestError(
            "Volume has issues and cannot be deleted until all issues have been deleted."
        )
    session.delete(volume)


def create_issue(session, volume, doi, **changes):
    if not doi:
        raise RestError("issueUri required")
    issue = Issue(volume=volume, display_name="")
    with session.no_autoflush:
        update_issue(session, issue, doi=doi, **changes)
    session.add(issue)
    return issue


def update_issue(
    session, issue, doi=None, display_name=None, image_article_doi=None, article_order=None
):
    if doi is not None:
        doi = Doi(doi)
        existing = get_issue(session, doi)
        if existing is not None and existing is not issue:
            raise RestError(f"Issue already exists with DOI: {doi}")
        issue.doi = doi.name
    if display_name is not None:
        issue.display_name = display_name
    # Leaving the image article out of an update removes it, as clients have come to expect.
    issue.image_article = (
        articles.read_article(session, Doi(image_article_doi)) if image_article_doi else None
    )
    if article_order is not None:
        found, missing = articles.read_articles(session, [Doi(d) for d in article_order])
        if missing:
            raise NotFound(f"Articles not found with DOIs: [{', '.join(missing)}]")
        links = {link.article_id: link for link in issue.article_links}
        issue.article_links = [
            links.get(a.id) or IssueArticle(article=a, sort_order=0) for a in found
        ]
        for position, link in enumerate(issue.article_links):
            link.sort_order = position


def delete_issue(session, issue):
    journals = session.scalars(
        select(Journal.journal_key).where(Journal.current_issue_id == issue.id)
    ).all()
    if journals:
        raise RestError(
            f"Cannot delete issue: {issue.doi}. "
            f"It is the current issue for: [{', '.join(journals)}]"
        )
    session.delete(issue)


def image_figure_doi(session, issue):
    """The DOI of the only figure of the issue's image article."""
    revision = articles.get_latest_revision(session, issue.image_article)
    figures = (
        [i.doi for i in revision.ingestion.items if i.item_type in ("figure", "table")]
        if revision
        else []
    )
    if len(figures) != 1:
        raise RestError(
            f"Issue image article must have exactly one figure: {issue.image_article.doi} "
            f"has {len(figures)}",
            500,
        )
    return figures[0]
