"""Configuration, DOI lookup, editorial files, the command line, and a deployed service."""

import datetime as dt
import json
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import boto3
import pytest
from helpers import article_path, article_zip
from moto.server import ThreadedMotoServer
from werkzeug.serving import make_server

from rhino import create_app
from rhino.config import Config, ConfigError
from rhino.http import to_json
from rhino.models import Journal

A = "10.1371/journal.pone.0000001"
CORPUS = {"contentRepo": {"corpus": {"bucket": "corpus"}}}


def test_index(api):
    assert "/articles/<doi:doi>/revisions" in api.get_json("/")["routes"]


def test_config(api):
    assert api.get_json("/config?type=build")["version"]
    assert set(api.get_json("/config?type=run")) == {"host", "started"}
    assert api.get_json("/config?type=repo") == {
        "editorial": {"bucket": "editorial"},
        "corpus": {"bucket": "corpus", "secondaryBuckets": ["preprints"]},
    }
    for path in ("/config?type=bogus", "/config"):
        message = api.error("GET", path, 400)
        assert message.endswith("Options are: [build, repo, run]")
    api.get("/config/userApi", 404)


def test_dois(api):
    figure = f"{A}.g001"
    api.publish(A, figures=[figure])
    api.ingest(article_zip(A))
    api.post("/journals/PLoSONE/volumes", json={"doi": "10.1/v"})
    api.post("/journals/PLoSONE/volumes/10.1++v/issues", json={"doi": "10.1/i"})
    comment = api.post(article_path(A) + "/comments", json={}).get_json()

    def resolve(doi):
        return api.get_json("/dois/" + doi.replace("/", "++"))

    overview = api.get_json(article_path(A))
    assert resolve(A) == {"doi": A, "type": "article", "article": overview}
    # Only the ingestions that have the asset are listed.
    assert resolve(figure) == {
        "doi": figure,
        "type": "asset",
        "article": {"doi": A, "ingestions": {"1": [1]}, "revisions": {"1": 1}},
    }
    assert resolve(comment["commentUri"])["type"] == "comment"
    assert resolve(comment["commentUri"])["article"] == overview
    journal = api.get_json("/journals/PLoSONE")
    assert resolve("10.1/v") == {"doi": "10.1/v", "type": "volume", "journal": journal}
    assert resolve("10.1/i") == {"doi": "10.1/i", "type": "issue", "journal": journal}
    assert api.error("GET", "/dois/10.1++x", 404) == "DOI not found: 10.1/x"


def test_editorial_files(api, s3):
    s3.put_object(Bucket="editorial", Key="page.html/1", Body=b"<p>", ContentType="text/html")
    response = api.get("/repo/page.html/1")
    assert (response.data, response.mimetype) == (b"<p>", "text/html")
    assert api.error("GET", "/repo/page.html/2", 404) == "Object not found: page.html, version 2"


def test_errors_are_plain_text(api):
    assert api.error("GET", "/nonsense", 404)
    assert api.error("PUT", "/journals", 405)


def test_timestamps():
    utc = dt.datetime(2014, 12, 5, 4, 0, 0, 7000, dt.UTC)
    assert to_json(utc) == "2014-12-05T04:00:00.007Z"
    assert to_json(utc.replace(tzinfo=None)) == "2014-12-05T04:00:00.007Z"
    for hours in range(-12, 15):
        local = utc.astimezone(dt.timezone(dt.timedelta(hours=hours, minutes=30)))
        assert to_json(local) == "2014-12-05T04:00:00.007Z"


def test_null_fields_are_left_out():
    assert to_json({"a": None, "b": [{"c": None, "d": 0}]}) == {"b": [{"d": 0}]}


# Configuration


def test_example_configuration(monkeypatch):
    monkeypatch.delenv("RHINO_DATABASE_URL", raising=False)
    config = Config.load("rhino.example.yaml")
    assert config.corpus.all_buckets == ("corpus", "preprints")
    assert config.competing_interest_policy_start == dt.date(2009, 3, 20)
    assert config.revision_date_meta_name == "Publication Update"


def test_invalid_configuration(tmp_path):
    with pytest.raises(ConfigError, match="contentRepo.corpus is required"):
        Config.from_mapping({})
    with pytest.raises(ConfigError, match="contentRepo.editorial.bucket is required"):
        Config.from_mapping({"contentRepo": {**CORPUS["contentRepo"], "editorial": {"a": 1}}})
    with pytest.raises(ConfigError, match="not found"):
        Config.load(tmp_path / "nonexistent.yaml")


def test_database_url_from_environment(monkeypatch):
    monkeypatch.setenv("RHINO_DATABASE_URL", "sqlite://")
    assert Config.from_mapping({**CORPUS, "databaseUrl": "sqlite:///x"}).database_url == "sqlite://"


def test_command_line(s3, tmp_path, monkeypatch):
    monkeypatch.setenv("RHINO_DATABASE_URL", f"sqlite:///{tmp_path}/new.db")
    app = create_app(CORPUS)
    runner = app.test_cli_runner()
    assert "ready" in runner.invoke(args=["init-db"]).output
    assert "Created bucket corpus" in runner.invoke(args=["init-storage"]).output
    assert "Created" not in runner.invoke(args=["init-storage"]).output
    journal = ["add-journal", "PLoSONE", "PLOS ONE", "1932-6203"]
    assert runner.invoke(args=journal).output == "Added journal PLoSONE.\n"
    assert "already exists" in runner.invoke(args=journal).output
    keys = [j["journalKey"] for j in app.test_client().get("/journals").get_json()]
    assert keys == ["PLoSONE"]


# Over HTTP


def test_concurrent_requests_with_an_s3_server(tmp_path, monkeypatch):
    """Use a threaded server, and a storage server at an address of its own."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("RHINO_DATABASE_URL", raising=False)
    storage = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    storage.start()
    host, port = storage.get_host_and_port()
    address = f"http://{host}:{port}"
    app = create_app(
        {
            "databaseUrl": f"sqlite:///{tmp_path}/rhino.db",
            "contentRepo": {"corpus": {"bucket": "corpus", "address": address}},
        }
    )
    with app.app_context():
        rhino = app.extensions["rhino"]
        rhino.db.create_schema()
        assert rhino.storage.create_buckets() == ["corpus"]
        rhino.db.session.add(Journal(journal_key="PLoSONE", title="P", eissn="1932-6203"))
        rhino.db.session.commit()
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def request(path, data=None, headers=None):
        with urllib.request.urlopen(
            urllib.request.Request(base + path, data, headers or {}), timeout=30
        ) as response:
            return response.read()

    def ingest(i):
        boundary = "boundary"
        body = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="archive"; '
                'filename="a.zip"\r\n\r\n'
            ).encode()
            + article_zip(f"10.1371/a{i}")
            + f"\r\n--{boundary}--\r\n".encode()
        )
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        doi = json.loads(request("/articles", body, headers))["doi"]
        path = article_path(doi) + "/ingestions/1"
        request(path + "/authors")
        return doi, request(f"{path}/items/10.1371++a{i}/files/printable?download")

    try:
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(ingest, range(24)))
        assert results == [(f"10.1371/a{i}", b"PDF") for i in range(24)]

        # Simultaneous changes to one article each get a number of their own.
        path = article_path("10.1371/a0")
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda _: ingest(0), range(16)))
            list(pool.map(lambda _: request(path + "/revisions?ingestion=1", b""), range(16)))
        overview = json.loads(request(path))
        assert list(overview["ingestions"]) == [str(n) for n in range(1, 18)]
        assert overview["ingestions"]["1"] == list(range(1, 17))

        client = boto3.client("s3", endpoint_url=address, region_name="us-east-1")
        assert client.list_objects_v2(Bucket="corpus")["KeyCount"] == 72 + 16 * 3
    finally:
        server.shutdown()
        server.server_close()
        storage.stop()
