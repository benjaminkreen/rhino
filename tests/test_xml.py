"""XML parsing: safety, manuscripts and manifests. Author extraction is in test_authors.py."""

import json
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from helpers import ARTICLES, MANIFESTS, article_xml, package_entries

from rhino.doi import Doi
from rhino.xml.article import (
    AssetMetadata,
    disambiguate_assets,
    parse_manuscript,
    parse_related_articles,
)
from rhino.xml.engine import XmlContentError, normalize_space, on_saxon_thread
from rhino.xml.manifest import ManifestError, parse_manifest


@on_saxon_thread
def text_of(parse, data):
    return parse(data).text


@on_saxon_thread
def markup_of(parse, data, query):
    return parse(data).find(query).xml


# The parser


def test_external_entities_are_not_read(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("SECRET")
    document = f'<!DOCTYPE a [<!ENTITY x SYSTEM "file://{secret}">]><a>[&x;]</a>'
    assert text_of(document.encode()) == "[]"
    document = f'<!DOCTYPE a [<!ENTITY % x SYSTEM "file://{secret}"> %x;]><a>ok</a>'
    assert text_of(document.encode()) == "ok"


def test_entity_expansion_is_limited():
    entities = "".join(f'<!ENTITY e{i} "{f"&e{i - 1};" * 10}">' for i in range(1, 10))
    document = f'<!DOCTYPE a [<!ENTITY e0 "lol">{entities}]><a>&e9;</a>'
    with pytest.raises(XmlContentError):
        text_of(document.encode())


@pytest.mark.parametrize("data", [b"", b"text", b"<a><b></a>", b"\xff<a/>"])
def test_malformed(data):
    with pytest.raises(XmlContentError):
        text_of(data)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "iso-8859-1"])
def test_encodings(encoding):
    name = "utf-8" if encoding == "utf-8-sig" else encoding
    document = f'<?xml version="1.0" encoding="{name}"?><a>Jörn</a>'
    assert text_of(document.encode(encoding)) == "Jörn"


def test_markup_declares_only_the_namespaces_it_uses():
    document = b"""<a xmlns:x="urn:x" xmlns:y="urn:y"><b/><c x:d="1">\xc2\xa0&amp;</c></a>"""
    assert markup_of(document, "//b") == "<b/>"
    assert markup_of(document, "//c") == '<c xmlns:x="urn:x" x:d="1">\u00a0&amp;</c>'


def test_normalize_space_keeps_no_break_spaces():
    assert normalize_space("\n a \u2003\t b\u00a0 ") == "a b\u00a0"


def test_concurrent_use():
    data = (ARTICLES / "pone.0005723.xml").read_bytes()
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: parse_manuscript(data).doi.name, range(40)))
    assert results == ["10.1371/journal.pone.0005723"] * 40


# Manuscripts


def test_related_articles():
    (related,) = parse_related_articles((ARTICLES / "pcbi.0020083.xml").read_bytes())
    assert (related.type, related.specific_use) == ("companion", "friend")


def asset(title, description):
    return AssetMetadata("testAssetDoi", title, description)


@pytest.mark.parametrize(
    "good, others",
    [
        (asset("title", "description"), [asset("", "")]),
        (asset("title", "description"), [asset("title", "")]),
        (asset("title", "description"), [asset("", "description")]),
        (asset("title", "description"), [asset("title", ""), asset("", "description")]),
        (asset("title", ""), [asset("", "")]),
        (asset("", "description"), [asset("", "")]),
    ],
)
def test_disambiguate_assets(good, others):
    assert disambiguate_assets([good, *others]) == good
    assert disambiguate_assets([*reversed(others), good]) == good


@pytest.mark.parametrize(
    "assets",
    [
        [("title", ""), ("", "description")],
        [("title1", "description1"), ("title2", "description2")],
        [("title1", "description1"), ("title2", "description2"), ("title3", "description3")],
        [("title1", "description1"), ("title2", "")],
        [("title1", "description1"), ("", "description2")],
        [("title1", "description1"), ("title2", ""), ("", "description3")],
        [("title", "description1"), ("title", "description2"), ("title", "")],
        [("title1", "description"), ("title2", "description"), ("", "description")],
        [("title1", ""), ("title2", "")],
        [("", "description1"), ("", "description2")],
    ],
)
def test_ambiguous_assets(assets):
    assets = [asset(*a) for a in assets]
    for candidates in (assets, assets[::-1]):
        with pytest.raises(XmlContentError, match="Ambiguous asset nodes"):
            disambiguate_assets(candidates)


CUSTOM_META = ("Publication Update", "PLOS Publication Stage")


def test_custom_metadata():
    data = article_xml(
        "10.1/a", custom_meta=[(CUSTOM_META[0], "2020-02-03"), (CUSTOM_META[1], "uncorrected")]
    ).encode()
    manuscript = parse_manuscript(data, *CUSTOM_META)
    assert manuscript.revision_date.isoformat() == "2020-02-03"
    assert manuscript.publication_stage == "uncorrected"
    unconfigured = parse_manuscript(data)
    assert unconfigured.revision_date is unconfigured.publication_stage is None


@pytest.mark.parametrize(
    "custom_meta",
    [
        [(CUSTOM_META[0], "soon")],
        [(CUSTOM_META[0], "")],
        [(CUSTOM_META[1], "one"), (CUSTOM_META[1], "two")],
    ],
)
def test_invalid_custom_metadata(custom_meta):
    with pytest.raises(XmlContentError):
        parse_manuscript(article_xml("10.1/a", custom_meta=custom_meta).encode(), *CUSTOM_META)


@pytest.mark.parametrize(
    "old, new",
    [
        ('pub-id-type="doi">10.1/a', 'pub-id-type="other">10.1/a'),
        ('<issn pub-type="epub">1932-6203</issn>', ""),
        ("<license-p>Free to use.</license-p>", ""),
        ("<month>1</month>", "<month>Jan</month>"),
        ("<day>31</day>", "<day>32</day>"),
        ('pub-type="epub"><day>', 'pub-type="ppub"><day>'),
    ],
)
def test_missing_or_invalid_metadata(old, new):
    document = article_xml("10.1/a")
    assert old in document
    with pytest.raises(XmlContentError):
        parse_manuscript(document.replace(old, new).encode())


# The reference data was exported from the first version of the system. It predates some changes
# of format, which the comparison below allows for.

REFERENCES = sorted(path.stem for path in ARTICLES.glob("*.json"))

# This attaches one DOI to two different supplements.
AMBIGUOUS = "pmed.0030297"

KNOWN_DIFFERENCES = {
    ("pbio.0020365", "assets"),  # the reference has extra ".t001-M" pseudo-assets
    ("pone.0027190", "assets"),  # the reference has an ".xml" pseudo-asset
    ("pone.0095728", "assets"),  # the reference has a striking image from outside the manuscript
    ("pone.0021661", "descriptions"),  # the caption was edited after the export
}


def read_manuscript(stem):
    path = ARTICLES / f"{stem}.xml"
    if path.exists():
        return path.read_bytes()
    with zipfile.ZipFile(ARTICLES / f"{stem}.zip") as archive:
        return archive.read(f"{stem}.xml")


def inner(markup):
    return re.sub(r"^<[^>]*>|</[^>]*>$", "", markup or "")


def loosely(markup):
    """Markup without the insignificant differences between serializers."""
    markup = re.sub(r"<([^>\s]+)([^>]*?)\s*/>", r"<\1\2></\1>", markup or "")
    markup = re.sub(r"(<[^>]*?)&amp;", r"\1&", markup)
    return re.sub(r"\s", "", markup)


@pytest.mark.parametrize("stem", [stem for stem in REFERENCES if stem != AMBIGUOUS])
def test_against_reference_data(stem):
    expected = json.loads((ARTICLES / f"{stem}.json").read_text("utf-8"))
    manuscript = parse_manuscript(read_manuscript(stem))
    fields = manuscript.fields

    assert manuscript.doi == Doi(expected["doi"])
    assert loosely(inner(fields["title"])) == loosely(expected["title"])
    assert loosely(inner(fields["description"])) == loosely(expected.get("description"))
    # A stray separator precedes the license in the reference if there's no copyright holder.
    assert fields["rights"] == normalize_space(expected["rights"].removeprefix(". "))
    assert fields["publicationDate"].isoformat() == expected["date"][:10]
    heading = expected["types"][0].rsplit("/", 1)[-1]
    assert fields["articleType"] == heading.replace("%20", " ").replace("%2F", "/")
    for name in (
        "eIssn", "language", "format", "eLocationId", "volume", "issue",
        "publisherLocation", "publisherName",
    ):  # fmt: skip
        assert fields[name] == (expected.get(name) or None), name

    assert manuscript.editors == [
        {
            "fullName": e["fullName"],
            "givenNames": e["givenNames"],
            "surname": e["surnames"],
            "suffix": e["suffix"],
        }
        for e in expected["editors"]
    ]
    assert {(r.doi, r.type) for r in manuscript.related_articles} == {
        (Doi(r["otherArticleDoi"]), r["type"]) for r in expected["relatedArticles"]
    }

    actual_assets = {Doi(a.doi): a for a in manuscript.assets}
    expected_assets = {Doi(a["doi"]): a for a in expected["assets"]}
    expected_assets.pop(manuscript.doi, None)
    if (stem, "assets") not in KNOWN_DIFFERENCES:
        assert actual_assets.keys() == expected_assets.keys()
    for doi in actual_assets.keys() & expected_assets.keys():
        actual, reference = actual_assets[doi], expected_assets[doi]
        assert loosely(actual.title) == loosely(reference.get("title"))
        if (stem, "descriptions") not in KNOWN_DIFFERENCES:
            description = loosely(inner(actual.description))
            assert description == loosely(reference.get("description"))


def test_ambiguous_manuscript():
    with pytest.raises(XmlContentError, match=r"Ambiguous asset nodes.*sd001"):
        parse_manuscript(read_manuscript(AMBIGUOUS))


# Manifests


def test_manifest():
    manifest = parse_manifest((MANIFESTS / "manifest.xml").read_bytes())
    assert manifest.article.uri == "info:doi/10.1111/dupp.0000001"
    assert set(manifest.article.files) == {"manuscript", "printable"}
    assert [o.uri[-4:] for o in manifest.objects] == [f"s00{i}" for i in range(1, 8)]
    assert [o.is_striking_image for o in manifest.objects] == [True] + [False] * 6
    assert manifest.objects[0].files["supplementary"].mimetype == "image/ext"
    assert [f.entry for f in manifest.ancillary_files] == ["manifest.xml", "manifest.dtd"]


@pytest.mark.parametrize(
    "fixture, message",
    [
        ("empty_manifest.xml", "'article' node must have 'uri' attribute"),
        ("duplicate_assets_manifest.xml", "Manifest has assets with duplicate uri: info:doi/"),
    ],
)
def test_invalid_manifest_fixtures(fixture, message):
    with pytest.raises(ManifestError, match=message):
        parse_manifest((MANIFESTS / fixture).read_bytes())


@pytest.mark.parametrize(
    "old, new, message",
    [
        (' uri="info:doi/10.1111/dupp.0000001"', "", "'article' node must have 'uri' attribute"),
        ('type="manuscript"', "", "'representation' node must have 'type' attribute"),
        ('<object type="supplementaryMaterial"', "<object", "'object' node must have 'type'"),
        ('<object type="supplementaryMaterial"', '<object type="x"', "Unrecognized asset type: x"),
        ('type="printable"', 'type="manuscript"', "duplicate type: manuscript"),
        ("<article ", '<article type="article" ', "should not have 'type' attribute"),
        ('entry="manifest.dtd"', "", "'file' node must have 'entry' attribute"),
    ],
)
def test_invalid_manifests(old, new, message):
    text = (MANIFESTS / "manifest.xml").read_text("utf-8")
    assert old in text
    with pytest.raises(ManifestError, match=re.escape(message)):
        parse_manifest(text.replace(old, new).encode())


def test_manifest_without_article():
    with pytest.raises(ManifestError, match="Manifest does not have <article> element"):
        parse_manifest(b"<manifest><articleBundle/></manifest>")


def test_package_fixture_manifests():
    for name in ("PrePrint", "RelatedArticle"):
        entries = package_entries(MANIFESTS.parent / "packages" / name)
        assert parse_manifest(entries["manifest.xml"]).entry_names == set(entries)
