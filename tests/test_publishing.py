"""Journals, volumes and issues."""

import pytest
from helpers import article_path, article_zip

A, B = "10.1371/journal.pone.0000001", "10.1371/journal.pone.0000002"
VOLUME = {"doi": "10.1371/volume.pone.v47", "displayName": "TestVolume"}
ISSUE = {"doi": "10.1371/issue.pone.v47.i23", "displayName": "TestIssue"}
VOLUMES = "/journals/PLoSONE/volumes"
VOLUME_PATH = VOLUMES + "/10.1371++volume.pone.v47"
ISSUES = VOLUME_PATH + "/issues"
ISSUE_PATH = ISSUES + "/10.1371++issue.pone.v47.i23"
VOLUME_VIEW = {**VOLUME, "journalKey": "PLoSONE"}
ISSUE_VIEW = {**ISSUE, "parentVolume": VOLUME_VIEW}


@pytest.fixture
def issue(api):
    api.post(VOLUMES, json=VOLUME)
    return api.post(ISSUES, json=ISSUE).get_json()


def test_journals(api):
    journals = api.get_json("/journals")
    assert [j["journalKey"] for j in journals] == ["PLoSONE", "PLoSBiology", "ApertaRxiv"]
    assert api.get_json("/journals/PLoSONE") == journals[0]
    assert journals[0] == {"journalKey": "PLoSONE", "title": "PLOS ONE", "eIssn": "1932-6203"}
    assert api.error("GET", "/journals/x", 404) == "No journal found with key: x"


def test_current_issue(api, issue):
    path = "/journals/PLoSONE"
    message = api.error("GET", path + "/currentIssue", 404)
    assert message == "Current issue is not set for PLoSONE"
    api.patch(path, {"currentIssueDoi": ISSUE["doi"]})
    assert api.get_json(path + "/currentIssue") == ISSUE_VIEW

    message = api.patch("/journals/PLoSBiology", {"currentIssueDoi": ISSUE["doi"]}, 400).text
    assert "not found in journal with key PLoSBiology" in message
    api.patch(path, {"currentIssueDoi": "10.1/x"}, 404)

    message = api.delete(ISSUE_PATH, 400).text
    assert "Cannot delete issue" in message and "PLoSONE" in message


def test_volumes(api):
    assert api.get_json(VOLUMES) == []
    assert api.post(VOLUMES, json=VOLUME).get_json() == VOLUME_VIEW
    assert api.post(VOLUMES, json={"doi": "10.1371/v2"}).get_json()["displayName"] == ""
    assert [v["doi"] for v in api.get_json(VOLUMES)] == [VOLUME["doi"], "10.1371/v2"]
    assert api.get_json(VOLUME_PATH) == VOLUME_VIEW
    assert api.get_json("/volumes/10.1371++volume.pone.v47") == VOLUME_VIEW

    assert "already exists" in api.error("POST", VOLUMES, 400, json=VOLUME)
    assert api.error("POST", VOLUMES, 400, json={}) == "Volume DOI required"
    api.error("POST", "/journals/x/volumes", 404, json=VOLUME)
    api.get("/journals/PLoSBiology/volumes/10.1371++volume.pone.v47", 404)

    assert api.patch(VOLUME_PATH, {"displayName": "New"}).get_json()["displayName"] == "New"
    assert "already exists" in api.patch(VOLUME_PATH, {"doi": "10.1371/v2"}, 400).text
    api.patch(VOLUME_PATH, {"doi": "10.1371/v3"})
    api.get(VOLUME_PATH, 404)
    api.delete(VOLUMES + "/10.1371++v3")
    assert [v["doi"] for v in api.get_json(VOLUMES)] == ["10.1371/v2"]


def test_volume_with_issues_is_not_deleted(api, issue):
    assert "Volume has issues" in api.delete(VOLUME_PATH, 400).text
    api.delete(ISSUE_PATH)
    api.delete(VOLUME_PATH)
    api.get(VOLUME_PATH, 404)


def test_issues(api, issue):
    assert issue == ISSUE_VIEW
    assert api.get_json(ISSUES) == [ISSUE_VIEW]
    assert api.get_json(ISSUE_PATH) == ISSUE_VIEW
    assert api.get_json("/issues/10.1371++issue.pone.v47.i23") == ISSUE_VIEW
    assert api.error("POST", ISSUES, 400, json={}) == "issueUri required"
    assert "already exists" in api.error("POST", ISSUES, 400, json=ISSUE)
    assert "Issue not found" in api.error("GET", "/issues/10.1371++x", 404)
    api.post(ISSUES, json={"doi": "10.1371/aa"})
    assert [i["doi"] for i in api.get_json(ISSUES)] == ["10.1371/aa", ISSUE["doi"]]


def test_issue_contents(api, issue):
    api.publish(A)
    api.ingest(article_zip(B))  # has no revision, so only its DOI is known
    assert api.get_json(ISSUE_PATH + "/contents") == []
    for order in ([A, B], [B, A], [A], [A, B]):
        api.patch(ISSUE_PATH, {"articleOrder": order})
        assert [a["doi"] for a in api.get_json(ISSUE_PATH + "/contents")] == order
    first, second = api.get_json("/issues/10.1371++issue.pone.v47.i23/contents")
    assert first == api.get_json(article_path(A) + "/revisions/1")
    assert second == {"doi": B}
    assert "10.1/x" in api.patch(ISSUE_PATH, {"articleOrder": [A, "10.1/x"]}, 404).text
    api.delete(ISSUE_PATH)


def test_issue_image(api, issue):
    figure = f"{A}.g001"
    api.publish(A, figures=[figure])
    api.publish(B)
    view = api.patch(ISSUE_PATH, {"imageArticleDoi": A}).get_json()
    assert view["imageArticle"] == {"doi": A, "figureImageDoi": figure}
    assert api.get_json(ISSUE_PATH) == view
    # Leaving it out of an update removes it.
    assert "imageArticle" not in api.patch(ISSUE_PATH, {"displayName": "x"}).get_json()
    api.patch(ISSUE_PATH, {"imageArticleDoi": "10.1/x"}, 404)


@pytest.mark.parametrize(
    "body, message",
    [
        (b"", "Request body must contain JSON"),
        (b"{", "Request body contains invalid JSON"),
        (b"[]", "Request body must be a JSON object"),
        (b'{"doi": ["x"]}', "'doi' must be a string"),
    ],
)
def test_invalid_bodies(api, body, message):
    assert api.error("POST", VOLUMES, 400, data=body) == message


def test_conditional_get(api, issue):
    for path in ("/journals/PLoSONE", VOLUME_PATH, ISSUE_PATH):
        modified = api.get(path).headers["Last-Modified"]
        api.get(path, 304, headers={"If-Modified-Since": modified})
