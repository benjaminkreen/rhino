import itertools

import pytest

from rhino.doi import URI_PREFIXES, Doi, InvalidEscapedDoi, escape, unescape

# All printable ASCII characters, and whitespace, other than the ones that need escaping.
UNESCAPED = (
    "\t\n\v\f\r !\"#$%&'()*,-.0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`"
    "abcdefghijklmnopqrstuvwxyz{|}~"
)


def test_no_prefix_hides_another():
    for a, b in itertools.permutations(URI_PREFIXES.values(), 2):
        assert not a.startswith(b)


@pytest.mark.parametrize("source, target", list(itertools.product(URI_PREFIXES, repeat=2)))
def test_uri_styles(source, target):
    doi = Doi("10.1371/foo")
    uri = doi.as_uri(source)
    assert uri == URI_PREFIXES[source] + "10.1371/foo"
    assert Doi(uri) == doi
    assert Doi(Doi(uri).as_uri(target)) == doi


def test_case_insensitive_equality():
    lower, upper = Doi("10.1371/foo/bar"), Doi("10.1371/FOO/bar")
    assert lower == upper
    assert hash(lower) == hash(upper)
    assert upper.name == "10.1371/FOO/bar"


@pytest.mark.parametrize(
    "name, escaped",
    [
        ("", ""),
        (UNESCAPED, UNESCAPED),
        ("/", "++"),
        ("+", "+-"),
        ("++", "+-+-"),
        ("+-", "+--"),
        ("//", "++++"),
        ("/+", "+++-"),
        ("+/", "+-++"),
        ("\u2603", "\u2603"),
        ("\u2603/\u2603+\u2603", "\u2603++\u2603+-\u2603"),
        ("10.1371/journal.pone.0000000", "10.1371++journal.pone.0000000"),
        (
            "10.1371/annotation/877a3639-4318-4ff2-9578-28e3de88b176",
            "10.1371++annotation++877a3639-4318-4ff2-9578-28e3de88b176",
        ),
        ("10.1371/journal+pone/+0000000", "10.1371++journal+-pone+++-0000000"),
        ("10.1371++journal+-pone+++-0000000", "10.1371+-+-journal+--pone+-+-+--0000000"),
        ("10.1093/comjnl/bxv087", "10.1093++comjnl++bxv087"),
        ("10.1093/comjnl+bxv087", "10.1093++comjnl+-bxv087"),
    ],
)
def test_escaping(name, escaped):
    assert escape(name) == escaped
    assert unescape(escaped).name == name


@pytest.mark.parametrize(
    "escaped",
    ["info:doi++10.1371++journal.pone.0000000", "doi:10.1371++journal.pone.0000000"],
)
def test_unescaping_a_uri(escaped):
    assert unescape(escaped).name == "10.1371/journal.pone.0000000"


INVALID = [
    "/", "+", "+++", "+a", "+/", "+++a", "a+a", "+\n",
    "10.1371/journal.pone.0000000",
    "10.1371+journal.pone.0000000",
    "10.1371++journal.pone.0000000+",
]  # fmt: skip


@pytest.mark.parametrize("escaped", INVALID)
def test_invalid_escaping(escaped):
    with pytest.raises(InvalidEscapedDoi):
        unescape(escaped)


def test_invalid_escaping_in_a_url(api):
    assert "Invalid escaped DOI" in api.error("GET", "/articles/10.1371+x", 400)


def test_plus_sign_in_a_url(api):
    assert api.get_json("/articles/10.1093++comjnl+-bxv087")["doi"] == "10.1093/comjnl+bxv087"
