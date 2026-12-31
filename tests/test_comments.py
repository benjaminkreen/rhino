"""Comments and comment flags."""

import datetime as dt
import re

import pytest
from helpers import article_path, article_zip
from sqlalchemy import update

from rhino.doi import escape
from rhino.models import Comment

A, B = "10.1371/journal.pone.0000001", "10.1371/journal.pone.0000002"
COMMENTS = article_path(A) + "/comments"
BODY = {
    "creatorUserId": "10363",
    "title": "Title",
    "body": "Body",
    "highlightedText": "Quote",
    "competingInterestStatement": "",
    "authorEmailAddress": "jane@example.com",
    "authorName": "Jane",
}


@pytest.fixture
def post(api):
    api.ingest(article_zip(A))

    def post(**changes):
        return api.post(COMMENTS, json={**BODY, **changes}).get_json()

    return post


def path_of(comment):
    return f"{COMMENTS}/{escape(comment['commentUri'])}"


def test_create(api, post):
    created = post()
    assert re.fullmatch(r"10\.1371/annotation/[0-9a-f-]{36}", created["commentUri"])
    assert created["creator"] == {"userId": "10363"}
    assert created["parentArticle"] == {"doi": A}
    assert created["article"]["doi"] == A
    assert created["competingInterestStatement"] == {
        "creatorWasPrompted": True,
        "hasCompetingInterests": False,
    }
    for name in ("title", "body", "highlightedText", "authorEmailAddress", "authorName"):
        assert created[name] == BODY[name]
    assert created["isRemoved"] is False
    assert (created["replies"], created["replyTreeSize"]) == ([], 0)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", created["created"])
    assert created["mostRecentActivity"] == created["created"]
    assert api.get_json(path_of(created)) == created
    assert api.get_json(f"/comments/{escape(created['commentUri'])}") == created


def test_blank_fields(api, post):
    created = api.post(COMMENTS, json={}).get_json()
    for name in ("title", "body", "highlightedText", "authorEmailAddress", "authorName"):
        assert created[name] == ""
    assert "creator" not in created
    message = api.error("POST", COMMENTS, 400, json={"creatorUserId": "x"})
    assert message == "Invalid creatorUserId: x"


def test_competing_interests(api, post, query):
    declared = post(competingInterestStatement="Shares")
    assert declared["competingInterestStatement"] == {
        "creatorWasPrompted": True,
        "hasCompetingInterests": True,
        "body": "Shares",
    }
    assert "competingInterestBody" not in declared
    query(lambda s: s.execute(update(Comment).values(created=dt.datetime(2009, 3, 19))))
    post(title="New")
    old, _ = api.get_json(COMMENTS)
    assert old["competingInterestStatement"]["creatorWasPrompted"] is True
    api.patch(path_of(declared), {"competingInterestStatement": ""})
    assert api.get_json(path_of(declared))["competingInterestStatement"] == {
        "creatorWasPrompted": False,
        "hasCompetingInterests": False,
    }


def test_replies(api, post):
    root = post(title="root")
    reply = post(title="reply", parentCommentId=root["commentUri"])
    nested = post(title="nested", parentCommentId=reply["commentUri"])
    post(title="second", parentCommentId=root["commentUri"])
    other = post(title="other")

    assert [c["title"] for c in api.get_json(COMMENTS)] == ["root", "other"]
    tree = api.get_json(path_of(root))
    assert tree["replyTreeSize"] == 3
    assert [r["title"] for r in tree["replies"]] == ["reply", "second"]
    assert tree["replies"][0]["replies"][0]["title"] == "nested"
    assert tree["mostRecentActivity"] == tree["replies"][1]["created"]
    assert nested["parent"]["commentUri"] == reply["commentUri"]

    api.patch(path_of(other), {"isRemoved": "true"})
    assert api.get_json(COMMENTS + "?count") == {"all": 4, "root": 1, "removed": 1}

    assert "has replies" in api.delete(path_of(reply), 400).text
    api.delete(path_of(nested))
    api.delete(path_of(reply))
    assert api.get_json(path_of(root))["replyTreeSize"] == 1


def test_parent_must_be_on_the_same_article(api, post):
    root = post()
    api.ingest(article_zip(B))
    message = api.error(
        "POST",
        article_path(B) + "/comments",
        400,
        json={**BODY, "parentCommentId": root["commentUri"]},
    )
    assert "not from declared article" in message
    message = api.error("POST", COMMENTS, 400, json={**BODY, "parentCommentId": "10.1/x"})
    assert message == "Parent comment not found: 10.1/x"
    # Nor can a comment be addressed through another article.
    api.get(f"{article_path(B)}/comments/{escape(root['commentUri'])}", 404)


def test_patch(api, post):
    comment = post()
    changed = api.patch(path_of(comment), {"title": "New", "isRemoved": True}).get_json()
    assert (changed["title"], changed["body"], changed["isRemoved"]) == ("New", "Body", True)
    uri = "info:doi/" + comment["commentUri"]
    api.patch(path_of(comment), {"annotationUri": uri, "body": "x"})
    message = api.patch(path_of(comment), {"annotationUri": "10.1/x"}, 400).text.strip()
    assert message == "Mismatched commentUri in body"


def test_not_found(api, post):
    message = api.error("GET", "/comments/10.1371++annotation++x", 404)
    assert message == "comment not found with URI: 10.1371/annotation/x"
    api.post(article_path(B) + "/comments", 404, json=BODY)


def test_find(api, post, query):
    old = post(title="old")
    query(lambda s: s.execute(update(Comment).values(created=dt.datetime(2015, 5, 5, 23, 59))))
    post(title="new")

    def find(parameters):
        return [c["title"] for c in api.get_json("/comments?" + parameters)]

    assert find("journal=PLoSONE") == ["new", "old"]
    assert find("journal=PLoSONE&limit=1") == ["new"]
    assert find("journal=PLoSBiology") == []
    assert find("created&date=2015-05-05") == ["old"]
    assert find("created&date=2015-05-06") == []
    assert find("flagged") == []
    api.post(path_of(old) + "/flags", json={"reasonCode": "spam"})
    api.post(path_of(old) + "/flags", json={"reasonCode": "spam"})
    assert find("flagged") == ["old"]
    assert "replies" not in api.get_json("/comments?flagged")[0]
    api.get("/comments?journal=x", 404)
    api.get("/comments", 400)
    api.get("/comments?created&date=x", 400)


@pytest.mark.parametrize(
    "code, reason",
    [
        ("spam", "SPAM"),
        ("offensive", "OFFENSIVE"),
        ("inappropriate", "INAPPROPRIATE"),
        ("Create Correction", "CORRECTION"),
        ("other", "OTHER"),
        ("nonsense", "OTHER"),
        (None, "OTHER"),
    ],
)
def test_flag_reasons(api, post, code, reason):
    flag = api.post(path_of(post()) + "/flags", json={"reasonCode": code}).get_json()
    assert flag["reason"] == reason


def test_flags(api, post):
    comment = post()
    flags = path_of(comment) + "/flags"
    created = api.post(
        flags, json={"creatorUserId": "7", "body": "Look", "reasonCode": "spam"}
    ).get_json()
    assert (created["body"], created["creator"]) == ("Look", {"userId": "7"})
    assert created["flaggedComment"]["commentUri"] == comment["commentUri"]

    path = f"{flags}/{created['commentFlagId']}"
    assert api.get_json(path) == created
    assert api.get_json(flags) == [created]
    assert api.get_json("/commentFlags") == [created]
    assert api.get_json("/commentFlags?journal=PLoSONE") == [created]
    assert api.get_json("/commentFlags?journal=PLoSBiology") == []

    api.delete(path)
    message = api.error("GET", path, 404)
    assert message == f"Comment flag not found at the provided ID: {created['commentFlagId']}"
    for _ in range(2):
        api.post(flags, json={})
    api.delete(flags)
    assert api.get_json(flags) == []

    api.post(flags, json={})
    api.delete(path_of(comment))
    assert api.get_json("/commentFlags") == []
