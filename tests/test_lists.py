"""Article lists."""

import pytest
from helpers import article_path, article_zip

A, B, C = (f"10.1371/journal.pone.000000{i}" for i in (1, 2, 3))
KEY = "rhino-cell-collection"
PATH = f"/lists/collection/journals/PLoSONE/keys/{KEY}"


def definition(**changes):
    return {
        "type": "collection",
        "journal": "PLoSONE",
        "key": KEY,
        "title": "The Cell Collection",
        "articleDois": [B, A],
        **changes,
    }


@pytest.fixture
def created(api):
    api.publish(A)
    api.publish(B)
    api.ingest(article_zip(C))
    return api.post("/lists", json=definition()).get_json()


def dois(view):
    return [article["doi"] for article in view["articles"]]


def test_create(api, created):
    assert created["type"] == "collection"
    assert created["journalKey"] == "PLoSONE"
    assert created["key"] == KEY
    assert created["title"] == "The Cell Collection"
    assert dois(created) == [B, A]
    assert created["articles"][1] == api.get_json(article_path(A) + "/revisions/1")
    assert api.get_json(PATH) == created


def test_create_twice(api, created):
    message = api.error("POST", "/lists", 400, json=definition())
    assert message == f"List already exists: collection/PLoSONE/{KEY}"


@pytest.mark.parametrize(
    "changes, status, message",
    [
        ({"type": None}, 400, "type, journal, and key are required"),
        ({"key": "a b"}, 400, "must not contain spaces or slashes"),
        ({"title": None}, 400, "title required"),
        ({"articleDois": None}, 400, "articleDois required"),
        ({"articleDois": [1]}, 400, "'articleDois' must be a list of strings"),
        ({"journal": "x"}, 400, "Journal not found: x"),
        ({"articleDois": ["10.1/x"]}, 404, 'Articles not found with DOIs: ["10.1/x"]'),
    ],
)
def test_invalid(api, changes, status, message):
    assert message in api.error("POST", "/lists", status, json=definition(**changes))


def test_patch(api, created):
    assert api.patch(PATH, {"title": "Next"}).data == b""
    view = api.get_json(PATH)
    assert (view["title"], dois(view)) == ("Next", [B, A])
    for order in ([A, B, C], [C, A], [], [A, A]):
        api.patch(PATH, {"articleDois": order})
        assert dois(api.get_json(PATH)) == list(dict.fromkeys(order))

    assert "Garbagio!" in api.patch(PATH, {"articleDois": ["Garbagio!"]}, 404).text
    assert "cannot be changed" in api.patch(PATH, {"key": "x"}, 400).text
    missing = "/lists/collection/journals/PLoSONE/keys/wombat"
    message = api.patch(missing, {"title": "x"}, 404).text.strip()
    assert message == "List does not exist: collection/PLoSONE/wombat"


def test_find(api, created):
    api.post("/lists", json=definition(journal="PLoSBiology", articleDois=[A]))
    api.post("/lists", json=definition(type="admin", articleDois=[]))

    def find(path):
        return [(v["type"], v["journalKey"]) for v in api.get_json(path)]

    one, biology, admin = (
        ("collection", "PLoSONE"), ("collection", "PLoSBiology"), ("admin", "PLoSONE"),
    )  # fmt: skip
    assert find("/lists") == [one, biology, admin]
    assert all("articles" not in view for view in api.get_json("/lists"))
    assert find("/lists/collection") == [one, biology]
    assert find("/lists/collection/journals/PLoSONE") == [one]
    assert find("/lists/nonsense") == []
    assert find(article_path(A) + "?lists") == [one, biology]
    assert find(article_path(B) + "?lists") == [one]
    assert find(article_path(C) + "?lists") == []
    api.get(article_path("10.1/x") + "?lists", 404)
    api.get("/lists/nonsense/journals/PLoSONE/keys/x", 404)
