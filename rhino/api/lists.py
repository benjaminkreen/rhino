from flask import Blueprint, Response

from .. import rhino, views
from ..errors import RestError
from ..http import json_response, read_json_object, text_field, text_list_field
from ..services import lists

blueprint = Blueprint("lists", __name__)


def render_lists(found, with_articles=True):
    session = rhino().db.session
    return json_response(
        [views.article_list(session, found_list, with_articles) for found_list in found]
    )


@blueprint.post("/lists")
def post_list():
    session = rhino().db.write_session
    body = read_json_object()
    created = lists.create_list(
        session,
        text_field(body, "type"),
        text_field(body, "journal"),
        text_field(body, "key"),
        text_field(body, "title"),
        text_list_field(body, "articleDois"),
    )
    session.commit()
    return json_response(views.article_list(session, created), 201)


@blueprint.get("/lists")
def get_all_lists():
    return render_lists(lists.find_lists(rhino().db.session), with_articles=False)


@blueprint.get("/lists/<list_type>")
def get_lists_of_type(list_type):
    return render_lists(lists.find_lists(rhino().db.session, list_type))


@blueprint.get("/lists/<list_type>/journals/<journal>")
def get_lists_of_journal(list_type, journal):
    return render_lists(lists.find_lists(rhino().db.session, list_type, journal))


@blueprint.get("/lists/<list_type>/journals/<journal>/keys/<key>")
def get_list(list_type, journal, key):
    session = rhino().db.session
    return json_response(
        views.article_list(session, lists.read_list(session, list_type, journal, key))
    )


@blueprint.patch("/lists/<list_type>/journals/<journal>/keys/<key>")
def patch_list(list_type, journal, key):
    session = rhino().db.write_session
    body = read_json_object()
    if any(body.get(name) is not None for name in ("type", "journal", "key")):
        raise RestError("type, journal, and key cannot be changed with PATCH")
    lists.update_list(
        session,
        lists.read_list(session, list_type, journal, key),
        text_field(body, "title"),
        text_list_field(body, "articleDois"),
    )
    session.commit()
    return Response(status=200)
