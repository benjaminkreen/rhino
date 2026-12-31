"""Listing articles, ingestions, revisions and relationships."""

import datetime as dt

import pytest
from helpers import BIOLOGY_EISSN, article_path, article_zip
from sqlalchemy import update

from rhino.models import Article
from rhino.services.articles import INVERSE_TYPES, invert_type, parse_since

A, B, C = (f"10.1371/journal.pone.000000{i}" for i in (1, 2, 3))


def test_overview(api):
    empty = {"doi": A, "ingestions": {}, "revisions": {}}
    assert api.get_json(article_path(A)) == empty  # unknown articles aren't an error
    for _ in range(3):
        api.ingest(article_zip(A))
    api.post(article_path(A) + "/revisions?ingestion=2")
    api.post(article_path(A) + "/revisions?ingestion=3")
    api.post(article_path(A) + "/revisions?ingestion=3")
    assert api.get_json(article_path(A)) == {
        "doi": A,
        "ingestions": {"1": [], "2": [1], "3": [2, 3]},
        "revisions": {"1": 2, "2": 3, "3": 3},
    }


def test_not_found(api):
    path = article_path(A)
    assert api.error("GET", path + "/revisions", 404) == f"Article not found: {A}"
    assert "Ingestion not found" in api.error("GET", path + "/ingestions/1", 404)
    assert "Revision not found" in api.error("GET", path + "/revisions/1", 404)
    assert "Article not found" in api.error("GET", path + "/relationships", 404)


def test_preprint_doi(api):
    api.ingest(article_zip(A))
    path = article_path(A) + "/ingestions/1"
    assert api.post(f"{path}?preprintDoi=10.1/pre", 200).get_json()["preprintDoi"] == "10.1/pre"
    assert api.get_json(path)["preprintDoi"] == "10.1/pre"
    api.delete(path)
    assert "preprintDoi" not in api.get_json(path)
    assert "preprintDoi" in api.error("POST", path, 400)


def test_conditional_get(api):
    api.ingest(article_zip(A))
    path = article_path(A) + "/ingestions/1"
    modified = api.get(path).headers["Last-Modified"]
    for suffix in ("", "/items", "/authors"):
        assert api.get(path + suffix, 304, headers={"If-Modified-Since": modified}).data == b""
    old = {"If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"}
    assert api.get(path, 200, headers=old).data


# Listing


def set_created(query, doi, created):
    query(lambda s: s.execute(update(Article).where(Article.doi == doi).values(created=created)))


def test_pages(api, query):
    now = dt.datetime.now(dt.UTC).replace(tzinfo=None)
    for days, doi in ((10, B), (5, A), (0, C)):
        api.ingest(article_zip(doi))
        set_created(query, doi, now - dt.timedelta(days=days, minutes=1))
    assert api.get_json("/articles/page/1") == [C, A, B]
    assert api.get_json("/articles/page/1?orderBy=oldest") == [B, A, C]
    assert api.get_json("/articles/page/1?pageSize=2") == [C, A]
    assert api.get_json("/articles/page/2?pageSize=2") == [B]
    assert api.get_json("/articles/page/3?pageSize=2") == []
    assert api.get_json("/articles/page/0?pageSize=1") == [C]
    assert api.get_json("/articles/page/1?since=7d") == [C, A]
    assert api.get_json("/articles/page/1?since=2h") == [C]
    assert api.get_json("/articles/page/1?since=nonsense") == [C, A, B]
    assert "orderBy" in api.error("GET", "/articles/page/1?orderBy=random", 400)
    assert "pageSize" in api.error("GET", "/articles/page/1?pageSize=many", 400)


@pytest.mark.parametrize(
    "rule, expected",
    [
        ("1y", dt.datetime(2019, 3, 31, 12)),
        ("1m", dt.datetime(2020, 2, 29, 12)),  # there's no February 31
        ("3m", dt.datetime(2019, 12, 31, 12)),
        ("2D", dt.datetime(2020, 3, 29, 12)),
        ("13h", dt.datetime(2020, 3, 30, 23)),
        ("30", dt.datetime(2020, 3, 31, 11, 30)),
        ("", None),
        ("d", None),
        ("-1d", None),
        ("99999999999d", None),
        ("9999y", None),
        (None, None),
    ],
)
def test_since(rule, expected):
    assert parse_since(rule, dt.datetime(2020, 3, 31, 12)) == expected


def test_dated(api):
    revised = [("Publication Update", "2020-06-01")]
    api.publish(A, date=(2020, 1, 1), custom_meta=revised)
    api.publish(B, date=(2020, 1, 2))
    api.ingest(article_zip(C, date=(2020, 1, 2)))  # has no revision, so isn't listed

    def find(parameters):
        return [r["doi"] for r in api.get_json("/articles?" + parameters)]

    assert find("published&fromDate=2020-01-01&toDate=2020-01-02") == [A, B]
    assert find("published&fromDate=2020-01-02&toDate=2020-01-09") == [B]
    assert find("published&fromDate=2020-01-01&toDate=2020-01-09&bucketName=corpus") == [A, B]
    assert find("published&fromDate=2020-01-01&toDate=2020-01-09&bucketName=preprints") == []
    assert find("revised&fromDate=2020-06-01&toDate=2020-06-01") == [A]
    assert find("revised&fromDate=2020-06-02&toDate=2020-06-03") == []
    assert "toDate" in api.error("GET", "/articles?published&fromDate=2020-01-01", 400)
    assert "fromDate" in api.error("GET", "/articles?published&fromDate=x&toDate=x", 400)
    assert "published" in api.error("GET", "/articles", 400)


# Revisions


def test_revisions(api):
    api.ingest(article_zip(A, title="One"))
    api.ingest(article_zip(A, title="Two"))
    path = article_path(A) + "/revisions"

    created = api.post(path + "?ingestion=1").get_json()
    assert created == {
        "doi": A,
        "revisionNumber": 1,
        "ingestion": {
            "journal": {"journalKey": "PLoSONE", "title": "PLOS ONE", "eIssn": "1932-6203"},
            "ingestionNumber": 1,
            "title": "<article-title>One</article-title>",
            "publicationDate": "2020-01-31",
            "articleType": "Research Article",
        },
    }
    assert api.post(path + "?ingestion=2").get_json()["revisionNumber"] == 2
    assert api.get_json(path + "/2")["ingestion"]["ingestionNumber"] == 2

    # A revision can be moved to another ingestion, or created with a chosen number.
    moved = api.post(path + "?ingestion=2&revision=1").get_json()
    assert (moved["revisionNumber"], moved["ingestion"]["ingestionNumber"]) == (1, 2)
    api.post(path + "?ingestion=1&revision=7")
    assert api.post(path + "?ingestion=1").get_json()["revisionNumber"] == 8

    api.delete(path + "/8")
    assert [r["revisionNumber"] for r in api.get_json(path)] == [1, 2, 7]
    api.get(path + "/8", 404)
    api.delete(path + "/8", 404)
    api.post(path + "?ingestion=3", 404)
    api.post(path + "?ingestion=1&revision=0", 400)
    assert "ingestion" in api.error("POST", path, 400)


# Relationships


def test_type_inversion_round_trip():
    for relationship_type, inverse in INVERSE_TYPES.items():
        assert INVERSE_TYPES[inverse] == relationship_type


@pytest.mark.parametrize(
    "relationship_type, inverse",
    [
        ("companion", "companion"),
        ("retracted-article", "retraction-forward"),
        ("corrrection-forward", "corrected-article"),
        ("article-commentary", "commentary"),
        ("novel", "novel-inverted"),
    ],
)
def test_type_inversion(relationship_type, inverse):
    assert invert_type(relationship_type) == inverse


def related(api, doi):
    return [(r["doi"], r["type"]) for r in api.get_json(article_path(doi) + "/relationships")]


def test_relationships(api):
    api.publish(A, date=(2020, 1, 1), eissn=BIOLOGY_EISSN)
    links = [("corrected-article", A), ("companion", C), ("companion", "10.1/unknown")]
    api.publish(B, date=(2020, 1, 2), related=links)
    # Articles that weren't in the system when the revision was made are left out.
    assert related(api, B) == [(A, "corrected-article")]
    assert api.get_json(article_path(A) + "/relationships") == [
        {
            "doi": B,
            "title": "<article-title>A title</article-title>",
            "type": "correction-forward",
            "journal": {"journalKey": "PLoSONE", "title": "PLOS ONE", "eIssn": "1932-6203"},
            "revisionNumber": 1,
            "publicationDate": "2020-01-02",
        }
    ]

    # They are picked up by the next revision. An article needs no revision to be linked to.
    api.ingest(article_zip(C))
    api.post(article_path(B) + "/revisions?ingestion=1")
    assert related(api, B) == [(A, "corrected-article"), (C, "companion")]
    assert related(api, C) == [(B, "companion")]


def test_reciprocal_relationships_are_reported_once(api):
    api.ingest(article_zip(B))
    api.publish(A, related=[("companion", B)])
    api.publish(B, related=[("companion", A)])
    assert related(api, A) == [(B, "companion")]


def test_relationships_follow_the_latest_revision(api):
    api.ingest(article_zip(B))
    api.ingest(article_zip(A, related=[("companion", B)]))
    api.ingest(article_zip(A))
    path = article_path(A) + "/revisions"
    api.post(path + "?ingestion=1")
    assert related(api, A) == [(B, "companion")]
    api.post(path + "?ingestion=2")
    assert related(api, A) == []
    api.delete(path + "/1")  # it isn't the latest, so this makes no difference
    assert related(api, A) == []
    api.post(path + "?ingestion=1&revision=1")
    assert related(api, A) == []
    api.delete(path + "/2")
    assert related(api, A) == [(B, "companion")]
    api.delete(path + "/1")
