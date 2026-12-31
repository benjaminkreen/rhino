from flask import Blueprint

from .. import rhino, views
from ..doi import Doi
from ..errors import RestError
from ..http import (
    cacheable,
    date_param,
    has_param,
    json_response,
    param,
    read_json_object,
    text_field,
)
from ..services import articles, comments
from ..services.publishing import read_journal

blueprint = Blueprint("comments", __name__)

_COMMENT = "/articles/<doi:doi>/comments/<doi:comment_doi>"


def _policy_start():
    return rhino().config.competing_interest_policy_start


def _tree(session, comment):
    siblings = comments.comments_on(session, comment.article)
    return views.comment_tree(comment, siblings, _policy_start())


def _plain(found):
    return json_response([views.comment(c, _policy_start()) for c in found])


def _flag_view(flag):
    return views.comment_flag(flag, comments.FLAG_REASONS[flag.reason], _policy_start())


def _read(doi, comment_doi, session=None):
    session = session or rhino().db.session
    article = articles.read_article(session, doi)
    return session, comments.read_comment(session, comment_doi, article)


@blueprint.get("/articles/<doi:doi>/comments")
def get_article_comments(doi):
    session = rhino().db.session
    article = articles.read_article(session, doi)
    if has_param("count"):
        return json_response(comments.count_comments(session, article))
    found = comments.comments_on(session, article)
    return json_response(
        [views.comment_tree(c, found, _policy_start()) for c in found if c.parent_id is None]
    )


@blueprint.post("/articles/<doi:doi>/comments")
def post_comment(doi):
    session = rhino().db.write_session
    article = articles.read_article(session, doi)
    body = read_json_object()
    comment = comments.create_comment(
        session, article, _comment_fields(body), text_field(body, "parentCommentId")
    )
    session.commit()
    return json_response(_tree(session, comment), 201)


@blueprint.get(_COMMENT)
def get_article_comment(doi, comment_doi):
    return json_response(_tree(*_read(doi, comment_doi)))


@blueprint.patch(_COMMENT)
def patch_comment(doi, comment_doi):
    session, comment = _read(doi, comment_doi, rhino().db.write_session)
    body = read_json_object()
    declared_uri = text_field(body, "annotationUri")
    if declared_uri is not None and Doi(declared_uri) != comment_doi:
        raise RestError("Mismatched commentUri in body")
    for name, value in _comment_fields(body).items():
        setattr(comment, name, value)
    session.commit()
    return json_response(_tree(session, comment))


@blueprint.delete(_COMMENT)
def delete_comment(doi, comment_doi):
    session, comment = _read(doi, comment_doi, rhino().db.write_session)
    comments.delete_comment(session, comment)
    session.commit()
    return json_response(comment_doi.name)


def _comment_fields(body):
    """The columns that a JSON body sets. Those it doesn't mention are left out."""
    fields = {
        column: text_field(body, name)
        for name, column in (
            ("title", "title"),
            ("body", "body"),
            ("highlightedText", "highlighted_text"),
            ("competingInterestStatement", "competing_interest_body"),
            ("authorEmailAddress", "author_email_address"),
            ("authorName", "author_name"),
        )
    }
    is_removed = text_field(body, "isRemoved")
    fields["is_removed"] = None if is_removed is None else is_removed.lower() == "true"
    fields["user_profile_id"] = _user_id(body)
    return {column: value for column, value in fields.items() if value is not None}


def _user_id(body):
    value = text_field(body, "creatorUserId")
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        raise RestError(f"Invalid creatorUserId: {value}") from None


@blueprint.get("/comments/<doi:comment_doi>")
def get_comment(comment_doi):
    session = rhino().db.session
    return json_response(_tree(session, comments.read_comment(session, comment_doi)))


@blueprint.get("/comments")
def find_comments():
    session = rhino().db.session
    if has_param("flagged"):
        return _plain(comments.flagged_comments(session))
    if has_param("created"):
        return _plain(comments.comments_created_on(session, date_param("date")))
    if has_param("journal"):
        journal = read_journal(session, param("journal", required=True))
        limit = param("limit", int)
        if limit is not None and limit < 0:
            raise RestError("limit must not be negative")
        return _plain(comments.recent_comments(session, journal, limit))
    raise RestError("One of the parameters 'flagged', 'created' or 'journal' is required")


# Flags


@blueprint.get("/commentFlags")
def get_all_flags():
    session = rhino().db.session
    key = param("journal")
    journal = read_journal(session, key) if key else None
    return json_response([_flag_view(f) for f in comments.list_flags(session, journal)])


@blueprint.get(_COMMENT + "/flags")
def get_flags(doi, comment_doi):
    session, comment = _read(doi, comment_doi)
    return json_response([_flag_view(f) for f in comments.flags_on(session, comment)])


@blueprint.post(_COMMENT + "/flags")
def post_flag(doi, comment_doi):
    session, comment = _read(doi, comment_doi, rhino().db.write_session)
    body = read_json_object()
    flag = comments.create_flag(
        session, comment, _user_id(body), text_field(body, "reasonCode"), text_field(body, "body")
    )
    session.commit()
    return json_response(_flag_view(flag), 201)


@blueprint.delete(_COMMENT + "/flags")
def delete_flags(doi, comment_doi):
    session, comment = _read(doi, comment_doi, rhino().db.write_session)
    for flag in comments.flags_on(session, comment):
        session.delete(flag)
    session.commit()
    return json_response(comment_doi.name)


@blueprint.get(_COMMENT + "/flags/<int:flag_id>")
def get_flag(doi, comment_doi, flag_id):
    session, comment = _read(doi, comment_doi)
    flag = comments.read_flag(session, comment, flag_id)
    return cacheable(flag.last_modified, lambda: _flag_view(flag))


@blueprint.delete(_COMMENT + "/flags/<int:flag_id>")
def delete_flag(doi, comment_doi, flag_id):
    session, comment = _read(doi, comment_doi, rhino().db.write_session)
    session.delete(comments.read_flag(session, comment, flag_id))
    session.commit()
    return json_response(flag_id)
