"""Subject categories. The remote classification server is played by a stub."""

import datetime as dt

import pytest
from helpers import ARTICLES, article_path

from rhino.services import taxonomy
from rhino.services.taxonomy import (
    TaxonomyError,
    WeightedTerm,
    categorization_content,
    most_weighted,
    parse_term,
)
from rhino.xml.article import parse_manuscript

A = "10.1371/journal.pone.0000001"
PATH = article_path(A) + "/categories"


@pytest.mark.parametrize(
    "raw, path, weight",
    [
        (
            "<TERM>/Biology and life sciences/Computational biology/Computational neuroscience/"
            "Single neuron function|(5) neuron*(5)</TERM>",
            "/Biology and life sciences/Computational biology/Computational neuroscience/"
            "Single neuron function",
            5,
        ),
        (
            "<TERM>/Medicine and health sciences/Geriatrics/Frailty|(19) frailty(18) frail*(1)"
            "</TERM>",
            "/Medicine and health sciences/Geriatrics/Frailty",
            19,
        ),
        (
            "<TERM>/Biology and life sciences/Anatomy/Head/Face/Nose|(311) nose(311)</TERM>",
            "/Biology and life sciences/Anatomy/Head/Face/Nose",
            311,
        ),
        (
            "<TERM>/People and places/Demography|(7) demographics(7)</TERM>",
            "/People and places/Demography",
            7,
        ),
        (
            "<TERM> /Medicine and health sciences/Neurology/Cognitive neurology| (67) cognit*(2)"
            "</TERM>",
            "/Medicine and health sciences/Neurology/Cognitive neurology",
            67,
        ),
    ],
)
def test_parse_term(raw, path, weight):
    assert parse_term(raw) == WeightedTerm(path, weight)


def test_parse_invalid_term():
    """The server occasionally returns a term that isn't an absolute path."""
    with pytest.raises(TaxonomyError):
        parse_term("<TERM>Background noise (acoustics)|(1) background noise(1)</TERM>")


@pytest.mark.parametrize(
    "count, terms, expected",
    [
        (0, "", ""),
        (1, "", ""),
        (1, "/a 1", "/a 1"),
        (2, "/a 1", "/a 1"),
        (2, "/a 2, /b 3, /c 1", "/b 3, /a 2"),
        (2, "/a 2, /b 2, /c 1", "/a 2, /b 2"),  # equal weights keep their order
        (2, "/b 2, /a 2, /c 1", "/b 2, /a 2"),
        (
            2,
            "/a/x 6, /b/x 5, /c/y 4, /d/y 3, /e/z 2, /f/z 1",
            "/a/x 6, /b/x 5, /c/y 4, /d/y 3",
        ),
        (
            2,
            "/a/x 6, /b/x 5, /c/y 4, /d/y 3, /e/z 2, /f/x 1",
            "/a/x 6, /b/x 5, /c/y 4, /d/y 3, /f/x 1",
        ),
    ],
)
def test_most_weighted(count, terms, expected):
    def parse(text):
        pairs = (part.split() for part in text.split(", ") if part)
        return [WeightedTerm(path, int(weight)) for path, weight in pairs]

    assert most_weighted(parse(terms), count) == parse(expected)


def test_categorization_content():
    content = categorization_content((ARTICLES / "pone.0048915.xml").read_bytes())
    assert content.startswith("Maternal Deprivation Exacerbates the Response to a High Fat Diet")
    assert "Maternal deprivation (MD) during neonatal life has diverse long-term effects" in content


@pytest.mark.parametrize(
    "fixture",
    [
        "pntd.0001008.xml",  # an editorial without an abstract
        "pone.0040598.xml",  # non-standard section titles
        "pbio.0020302.xml",  # only a one-sentence abstract
    ],
)
def test_categorization_content_is_substantial(fixture):
    data = (ARTICLES / fixture).read_bytes()
    abstract = parse_manuscript(data).fields["abstractText"] or ""
    assert len(categorization_content(data)) > max(500, 2 * len(abstract))


# The API


class Server:
    def __init__(self):
        self.terms = []
        self.requests = []

    def post(self, url, message):
        self.requests.append((url, message))
        elements = "".join(
            f"<VectorElement>&lt;TERM&gt;{t}&lt;/TERM&gt;</VectorElement>" for t in self.terms
        )
        wrapper = "<VectorElement>MAITERMS</VectorElement>"
        return f"<TMMAI><VectorReturn>{wrapper}{elements}{wrapper}</VectorReturn></TMMAI>".encode()


@pytest.fixture
def server(monkeypatch):
    server = Server()
    monkeypatch.setattr(taxonomy, "_post", server.post)
    return server


def test_populate(api, server):
    api.publish(A, title="Cats &amp; dogs")
    assert api.get_json(PATH) == []
    server.terms = [
        "/Biology/Cats|(3) cat(3)",
        "/Biology/Dogs|(5) dog(5)",
        "/Earth sciences/Geography/Oslo|(9) oslo(9)",  # excluded by configuration
    ]
    api.post(PATH, 200)
    assert api.get_json(PATH) == [
        {"path": "/Biology/Dogs", "weight": 5},
        {"path": "/Biology/Cats", "weight": 3},
    ]
    url, message = server.requests[0]
    assert url == "http://taxonomy.test/"
    assert "project='plosthes'" in message
    assert "&lt;article-id pub-id-type=&quot;doi&quot;&gt;" + A in message
    assert "Cats &amp;amp; dogs" in message  # escaped in the content, and again in the request

    server.terms = ["/Biology/Cats|(7) cat(7)", "/Biology/Fish|(1) fish(1)"]
    api.post(PATH, 200)
    assert api.get_json(PATH) == [
        {"path": "/Biology/Cats", "weight": 7},
        {"path": "/Biology/Fish", "weight": 1},
    ]


def test_corrections_are_not_categorized(api, server):
    api.publish(A, article_type="Correction")
    api.post(PATH, 200)
    assert not server.requests


def test_raw_terms(api, server):
    api.publish(A, title="Cats &lt;3 dogs")
    server.terms = ["/Biology/Cats|(3) cat(3)"]
    assert api.get_json(PATH + "?raw") == ["/Biology/Cats|(3) cat(3)"]
    response = api.get(PATH + "?rawCategoriesAndText")
    assert response.mimetype == "text/html"
    assert response.text == "<pre>Cats &lt;3 dogs\n\n/Biology/Cats|(3) cat(3)</pre>"


def test_flags(api, server):
    api.publish(A)
    server.terms = ["/Biology/Cats|(3) cat(3)", "/Pets/Cats|(2) cat(2)"]
    api.post(PATH, 200)
    today = dt.datetime.now(dt.UTC).date().isoformat()

    def flags():
        found = api.get_json(f"/categoryFlags?created&fromDate={today}&toDate={today}")
        return [(f["category"]["path"], f.get("userProfileId")) for f in found]

    def change(action, user=""):
        assert api.post(f"{PATH}?flag={action}&categoryTerm=Cats{user}", 200).get_json() == {}

    both = ("/Biology/Cats", "/Pets/Cats")
    change("add", "&userId=1")
    change("add", "&userId=1")  # a user can only flag a category once
    assert flags() == [(path, 1) for path in both]
    change("remove", "&userId=2")
    assert len(flags()) == 2
    change("remove", "&userId=1")
    assert flags() == []

    change("add")
    change("add")  # anonymous flags accumulate, and are removed one at a time
    assert len(flags()) == 4
    change("remove")
    assert sorted(flags()) == [(path, None) for path in both]

    # They disappear along with the assignment.
    server.terms = ["/Pets/Cats|(2) cat(2)"]
    api.post(PATH, 200)
    assert flags() == [("/Pets/Cats", None)]
    assert api.get_json("/categoryFlags?created&fromDate=2001-01-01&toDate=2001-01-02") == []

    message = api.error("POST", f"{PATH}?flag=x&categoryTerm=Cats", 400)
    assert message == "action must be 'add' or 'remove'"
    assert "categoryTerm" in api.error("POST", f"{PATH}?flag=add", 400)


def test_unavailable_server(api, monkeypatch):
    api.publish(A)

    def refuse(*_args, **_kwargs):
        raise ConnectionRefusedError

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    assert api.error("POST", PATH, 502) == "The taxonomy server is not available"
    monkeypatch.setattr(taxonomy, "_post", lambda *_: b"nonsense")
    assert "Invalid XML" in api.error("POST", PATH, 502)
