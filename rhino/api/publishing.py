from flask import Blueprint, Response

from .. import rhino, views
from ..errors import NotFound
from ..http import (
    cacheable,
    json_response,
    read_json_object,
    text_field,
    text_list_field,
)
from ..services import publishing

blueprint = Blueprint("publishing", __name__)

_VOLUMES = "/journals/<journal_key>/volumes"
_VOLUME = _VOLUMES + "/<doi:volume_doi>"
_ISSUE = _VOLUME + "/issues/<doi:issue_doi>"


# Journals


@blueprint.get("/journals")
def get_journals():
    return json_response([views.journal(j) for j in publishing.list_journals(rhino().db.session)])


@blueprint.get("/journals/<journal_key>")
def get_journal(journal_key):
    journal = publishing.read_journal(rhino().db.session, journal_key)
    return cacheable(journal.last_modified, lambda: views.journal(journal))


@blueprint.patch("/journals/<journal_key>")
def patch_journal(journal_key):
    session = rhino().db.write_session
    journal = publishing.read_journal(session, journal_key)
    issue_doi = text_field(read_json_object(), "currentIssueDoi")
    if issue_doi is not None:
        publishing.set_current_issue(session, journal, issue_doi)
        session.commit()
    return json_response(views.journal(journal))


@blueprint.get("/journals/<journal_key>/currentIssue")
def get_current_issue(journal_key):
    journal = publishing.read_journal(rhino().db.session, journal_key)
    if journal.current_issue is None:
        raise NotFound(f"Current issue is not set for {journal_key}")
    return _serve_issue(journal.current_issue)


# Volumes


def _serve_volume(volume):
    return cacheable(volume.last_modified, lambda: views.volume(volume))


@blueprint.get("/volumes/<doi:volume_doi>")
@blueprint.get(_VOLUME)
def get_volume(volume_doi, journal_key=None):
    return _serve_volume(publishing.read_volume(rhino().db.session, volume_doi, journal_key))


@blueprint.get(_VOLUMES)
def get_volumes(journal_key):
    journal = publishing.read_journal(rhino().db.session, journal_key)
    return json_response([views.volume(v) for v in journal.volumes])


@blueprint.post(_VOLUMES)
def post_volume(journal_key):
    session = rhino().db.write_session
    volume = publishing.create_volume(session, journal_key, *_volume_fields())
    session.commit()
    return json_response(views.volume(volume), 201)


@blueprint.patch(_VOLUME)
def patch_volume(journal_key, volume_doi):
    session = rhino().db.write_session
    volume = publishing.read_volume(session, volume_doi, journal_key)
    publishing.update_volume(session, volume, *_volume_fields())
    session.commit()
    return json_response(views.volume(volume))


def _volume_fields():
    body = read_json_object()
    return text_field(body, "doi"), text_field(body, "displayName")


@blueprint.delete(_VOLUME)
def delete_volume(journal_key, volume_doi):
    session = rhino().db.write_session
    publishing.delete_volume(session, publishing.read_volume(session, volume_doi, journal_key))
    session.commit()
    return json_response(volume_doi.name)


# Issues


def _serve_issue(issue):
    return cacheable(issue.last_modified, lambda: views.issue(rhino().db.write_session, issue))


@blueprint.get("/issues/<doi:issue_doi>")
@blueprint.get(_ISSUE)
def get_issue(issue_doi, journal_key=None, volume_doi=None):
    return _serve_issue(
        publishing.read_issue(rhino().db.session, issue_doi, journal_key, volume_doi)
    )


@blueprint.get("/issues/<doi:issue_doi>/contents")
@blueprint.get(_ISSUE + "/contents")
def get_issue_contents(issue_doi, journal_key=None, volume_doi=None):
    session = rhino().db.session
    issue = publishing.read_issue(session, issue_doi, journal_key, volume_doi)
    return json_response([views.latest_revision(session, a) for a in issue.articles])


@blueprint.get(_VOLUME + "/issues")
def get_issues(journal_key, volume_doi):
    session = rhino().db.session
    volume = publishing.read_volume(session, volume_doi, journal_key)
    return json_response([views.issue(session, i) for i in volume.issues])


@blueprint.post(_VOLUME + "/issues")
def post_issue(journal_key, volume_doi):
    session = rhino().db.write_session
    volume = publishing.read_volume(session, volume_doi, journal_key)
    issue = publishing.create_issue(session, volume, **_issue_fields())
    session.commit()
    return json_response(views.issue(session, issue), 201)


@blueprint.patch(_ISSUE)
def patch_issue(journal_key, volume_doi, issue_doi):
    session = rhino().db.write_session
    issue = publishing.read_issue(session, issue_doi, journal_key, volume_doi)
    publishing.update_issue(session, issue, **_issue_fields())
    session.commit()
    return json_response(views.issue(session, issue))


def _issue_fields():
    body = read_json_object()
    return {
        "doi": text_field(body, "doi"),
        "display_name": text_field(body, "displayName"),
        "image_article_doi": text_field(body, "imageArticleDoi"),
        "article_order": text_list_field(body, "articleOrder"),
    }


@blueprint.delete(_ISSUE)
def delete_issue(journal_key, volume_doi, issue_doi):
    session = rhino().db.write_session
    publishing.delete_issue(
        session, publishing.read_issue(session, issue_doi, journal_key, volume_doi)
    )
    session.commit()
    return Response(status=200)
