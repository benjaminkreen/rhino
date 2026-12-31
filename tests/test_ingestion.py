"""POST /articles, and reading back what it stored."""

import io
import re

import pytest
from helpers import (
    ARTICLES,
    BIOLOGY_EISSN,
    PACKAGES,
    Api,
    article_entries,
    article_path,
    article_zip,
    pack,
    package_entries,
    unpack,
)
from sqlalchemy import func, select

from rhino.models import Article, ArticleFile, ArticleIngestion
from rhino.storage import ObjectStorage

DOI = "10.1371/journal.pone.0000001"

RELATED = "10.1371/journal.pone.0170224"
PREPRINT = "10.24196/journal.aarx.2001421"


def stored_objects(s3, bucket="corpus"):
    return s3.list_objects_v2(Bucket=bucket).get("Contents", [])


def test_real_article(api, s3):
    entries = package_entries(PACKAGES / "RelatedArticle")
    created = api.ingest(pack(entries))

    assert created["doi"] == RELATED
    assert created["ingestionNumber"] == 1
    assert created["bucketName"] == "corpus"
    assert created["journal"] == {
        "journalKey": "PLoSONE",
        "title": "PLOS ONE",
        "eIssn": "1932-6203",
    }
    assert created["articleType"] == "Research Article"
    assert created["title"].startswith("<article-title")
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", created["publicationDate"])
    assert "assets" not in created
    linked = created["assetsLinkedFromManuscript"]
    assert f"{RELATED}.g001" in [asset["doi"] for asset in linked]
    assert created["strikingImage"]["doi"] == f"{RELATED}.strk"
    assert created["strikingImage"]["itemType"] == "standaloneStrikingImage"

    path = article_path(RELATED) + "/ingestions/1"
    assert api.get_json(path) == created

    items = api.get_json(path + "/items")
    assert len(stored_objects(s3)) == len(entries)
    assert len(items["ancillary"]) + sum(len(i["files"]) for i in items["items"].values()) == len(
        entries
    )
    assert items["items"][RELATED]["itemType"] == "article"
    assert set(items["items"][RELATED]["files"]) == {"manuscript", "printable"}
    figure = items["items"][f"{RELATED}.g001"]
    assert figure["itemType"] == "figure"
    assert set(figure["files"]) == {"original", "small", "inline", "medium", "large"}
    manuscript = items["items"][RELATED]["files"]["manuscript"]
    assert manuscript["bucketName"] == "corpus"
    assert manuscript["crepoKey"] == f"{RELATED}.XML"
    assert manuscript["size"] == len(entries["pone.0170224.xml"])

    authors = api.get_json(path + "/authors")
    assert authors["authors"][0]["fullName"]
    assert set(authors) == {
        "authors", "authorContributions", "competingInterests", "correspondingAuthorList",
    }  # fmt: skip


def test_repacked_archive_equals_the_original(api):
    entries = package_entries(PACKAGES / "RelatedArticle")
    api.ingest(pack(entries))
    response = api.get(article_path(RELATED) + "/ingestions/1/ingestible")
    assert response.mimetype == "application/zip"
    assert "filename=journal.pone.0170224.zip" in response.headers["Content-Disposition"]
    assert unpack(response.data) == entries
    # The result can itself be ingested.
    assert api.ingest(response.data)["ingestionNumber"] == 2


def test_secondary_bucket(api, s3):
    """An article sent to a secondary bucket is matched to a journal by name."""
    created = api.ingest(pack(package_entries(PACKAGES / "PrePrint")), bucket="preprints")
    assert created["doi"] == PREPRINT
    assert created["bucketName"] == "preprints"
    assert created["journal"]["journalKey"] == "ApertaRxiv"
    assert stored_objects(s3, "preprints")
    assert not stored_objects(s3, "corpus")


def test_unknown_journal_name_in_secondary_bucket(api):
    message = api.ingest(article_zip(DOI), status=400, bucket="preprints")
    assert message == "Journal key from XML was not matched to a journal: Journal"


def test_unknown_bucket(api, s3):
    message = api.ingest(article_zip(DOI), status=400, bucket="nonsense")
    assert message.startswith("Invalid bucket name: nonsense. Allowed values are: [corpus,")


def test_reingestion(api, s3, query):
    """Each ingestion has its own number and files, but they share an article."""
    assert api.ingest(article_zip(DOI, title="One"))["ingestionNumber"] == 1
    assert api.ingest(article_zip(DOI, title="Two"))["ingestionNumber"] == 2
    assert query(lambda s: s.scalar(select(func.count()).select_from(Article))) == 1
    for number, title in ((1, "One"), (2, "Two")):
        ingestion = api.get_json(f"{article_path(DOI)}/ingestions/{number}")
        assert ingestion["title"] == f"<article-title>{title}</article-title>"
    assert len(stored_objects(s3)) == 6


def test_custom_metadata(api):
    created = api.ingest(
        article_zip(
            DOI,
            custom_meta=[
                ("Publication Update", "2020-02-03"),
                ("PLOS Publication Stage", "vor-update-to-uncorrected-proof"),
            ],
        )
    )
    assert created["revisionDate"] == "2020-02-03"
    assert created["publicationStage"] == "vor-update-to-uncorrected-proof"


# Downloading files


def file_path(item, file_type):
    escaped = item.replace("/", "++")
    return f"{article_path(DOI)}/ingestions/1/items/{escaped}/files/{file_type}"


def test_download(api):
    figure = f"{DOI}.g001"
    api.ingest(article_zip(DOI, figures=[figure]))
    response = api.get(file_path(figure, "medium") + "?download")
    assert response.data == b"PNG"
    assert response.headers["Content-Type"] == "image/png"
    assert response.headers["Content-Length"] == "3"
    # The name comes from the DOI, without the size that was part of the original extension.
    assert (
        response.headers["Content-Disposition"]
        == "attachment; filename=journal.pone.0000001.g001.PNG"
    )
    assert response.last_modified

    current = {"If-Modified-Since": response.headers["Last-Modified"]}
    assert api.get(file_path(figure, "medium") + "?download", 304, headers=current).data == b""

    head = api.call("HEAD", file_path(DOI, "printable") + "?download")
    assert head.headers["Content-Type"] == "application/pdf"


@pytest.mark.parametrize(
    "item, file_type, message",
    [
        (DOI, "nonsense", "Unrecognized type: nonsense"),
        (DOI, "medium", "Unrecognized article file"),
        ("10.1/other", "manuscript", "Item not found"),
    ],
)
def test_download_not_found(api, item, file_type, message):
    api.ingest(article_zip(DOI))
    assert message in api.error("GET", file_path(item, file_type) + "?download", 404)


def test_file_metadata_is_reserved(api):
    api.ingest(article_zip(DOI))
    message = api.error("GET", file_path(DOI, "manuscript"), 404)
    assert message == "File metadata not supported (URL reserved)"


# Rejected archives


def without(entries, name):
    return {k: v for k, v in entries.items() if k != name}


def manifest_edit(entries, old, new):
    assert old in entries["manifest.xml"]
    return {**entries, "manifest.xml": entries["manifest.xml"].replace(old, new)}


BASE = article_entries(DOI)
FIGURE = f"{DOI}.g001"
WITH_FIGURE = article_entries(DOI, figures=[FIGURE])
XML = "journal.pone.0000001.xml"
PNG = "journal.pone.0000001.g001.PNG_M"


@pytest.mark.parametrize(
    "archive, message",
    [
        (b"not a zip", "Invalid zip archive"),
        (pack(without(BASE, "manifest.xml")), "Archive has no manifest file"),
        (pack({**BASE, "manifest.xml": ""}), "Invalid manifest|Invalid article XML: Invalid XML"),
        (pack({**BASE, "extra": ""}), r"Files in archive not described in manifest: \[extra\]"),
        (
            pack(without(BASE, "journal.pone.0000001.pdf")),
            r"Files in manifest not included in archive: \[journal\.pone\.0000001\.pdf\]",
        ),
        (
            pack(manifest_edit(BASE, 'type="manuscript"', 'type="original"')),
            "Manuscript entry not found in manifest",
        ),
        (
            pack(manifest_edit(BASE, 'type="printable"', 'type="nonsense"')),
            "File type not recognized: nonsense",
        ),
        (
            pack(manifest_edit(WITH_FIGURE, 'type="medium"', 'type="letter"')),
            "File type is not valid for figure: letter",
        ),
        (
            pack(manifest_edit(BASE, f'uri="info:doi/{DOI}"', 'uri="info:doi/10.1/x"')),
            'Article DOI is inconsistent. From manifest: "info:doi/10.1/x" '
            f'From manuscript: "{DOI}"',
        ),
        (
            pack({**WITH_FIGURE, XML: BASE[XML]}),
            f"Asset not mentioned in manuscript: info:doi/{FIGURE}",
        ),
        (
            pack({**BASE, XML: WITH_FIGURE[XML]}),
            "Asset DOIs mentioned in manuscript are not included in package: "
            rf"\[{re.escape(FIGURE)}\]",
        ),
        (pack({**BASE, XML: "<article/>"}), "Invalid article XML: DOI not found"),
        (pack({**BASE, XML: "<article>"}), "Invalid article XML: Invalid XML"),
        (
            article_zip(DOI, eissn="0000-0000"),
            "XML contained eIssn that was not matched to a journal: 0000-0000",
        ),
    ],
)
def test_rejected_archives(api, s3, query, archive, message):
    assert re.search(message, api.ingest(archive, status=400))
    assert not stored_objects(s3)
    assert query(lambda s: s.scalar(select(func.count()).select_from(Article))) == 0


@pytest.mark.parametrize(
    "name",
    ["pone.0056182.zip", "pone.0056489.zip", "pone.0095728.zip", "bad_zips/pone.0060593.zip"],
)
def test_archives_in_the_obsolete_format(api, s3, name):
    """These have a MANIFEST.xml that follows an earlier DTD."""
    assert "manifest" in api.ingest((ARTICLES / name).read_bytes(), status=400)
    assert not stored_objects(s3)


def test_asset_of_another_article(api):
    figure = f"{DOI}.g001"
    api.ingest(article_zip(DOI, figures=[figure]))
    api.ingest(article_zip(DOI, figures=[figure]))  # the same article may reuse it
    message = api.ingest(article_zip("10.1371/journal.pone.0000002", figures=[figure]), status=400)
    assert message == (
        "Incoming article ingestion (doi:10.1371/journal.pone.0000002) has a duplicate article "
        f"asset. Duplicate asset belongs to article doi: {DOI}."
    )


def test_missing_file(api):
    assert api.error("POST", "/articles", 400) == "Required file 'archive' is not present"


def test_upload_size_limit(app):
    app.config["MAX_CONTENT_LENGTH"] = 100
    Api(app.test_client()).ingest(article_zip(DOI), status=413)


def test_nothing_is_kept_if_storage_fails(api, s3, query, monkeypatch):
    put, calls = ObjectStorage.put, []

    def fail_at_third(self, *args):
        calls.append(args)
        if len(calls) == 3:
            raise RuntimeError("Storage failed")
        return put(self, *args)

    monkeypatch.setattr(ObjectStorage, "put", fail_at_third)
    api.client.application.testing = False
    assert api.error(
        "POST", "/articles", 500, data={"archive": (io.BytesIO(article_zip(DOI)), "a")}
    )
    assert not stored_objects(s3)
    assert query(lambda s: s.scalar(select(func.count()).select_from(ArticleIngestion))) == 0


def test_nothing_is_kept_if_the_database_fails(api, s3, monkeypatch):
    monkeypatch.setattr("rhino.services.ingestion.last_ingestion_number", lambda *_: 0)
    api.ingest(article_zip(DOI))
    before = len(stored_objects(s3))
    assert "conflicts" in api.ingest(article_zip(DOI), status=409)
    assert len(stored_objects(s3)) == before


def test_stored_metadata(api, query):
    api.ingest(article_zip(DOI, eissn=BIOLOGY_EISSN, article_type="Essay", date=(2001, 2, 3)))
    ingestion, journal = query(
        lambda s: (
            (i := s.scalar(select(ArticleIngestion))),
            i.journal.journal_key,
        )
    )
    assert journal == "PLoSBiology"
    names = query(lambda s: s.scalars(select(ArticleFile.ingested_file_name)).all())
    assert set(names) == set(BASE)
