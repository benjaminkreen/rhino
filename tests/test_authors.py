import json

import pytest
from helpers import ARTICLES, FIXTURES, article_xml

from rhino.xml.authors import full_name, parse_authors

EXPECTED = json.loads((FIXTURES / "expected_authors.json").read_text("utf-8"))

DEFAULTS = {
    "givenNames": None,
    "surnames": None,
    "suffix": None,
    "onBehalfOf": None,
    "orcid": None,
    "corresponding": None,
    "equalContrib": False,
    "deceased": False,
    "relatedFootnote": False,
    "currentAddresses": [],
    "affiliations": [],
    "customFootnotes": [],
    "roles": [],
}


@pytest.mark.parametrize("fixture", EXPECTED)
def test_authors(fixture):
    actual = parse_authors((ARTICLES / fixture).read_bytes())["authors"]
    for author in actual:
        name = full_name(author["givenNames"], author["surnames"], author["suffix"])
        assert author.pop("fullName") == name
    assert actual == [{**DEFAULTS, **author} for author in EXPECTED[fixture]]


@pytest.mark.parametrize(
    "parts, expected",
    [
        (("Jane", "Doe", "Jr."), "Jane Doe Jr."),
        (("Jane", "Doe", None), "Jane Doe"),
        (("Jane", None, None), "Jane"),
        ((None, "Doe", None), "Doe"),
    ],
)
def test_full_name(parts, expected):
    assert full_name(*parts) == expected


def test_corresponding_author_list():
    result = parse_authors((ARTICLES / "journal.pone.0094497.xml").read_bytes())
    link = '<a href="mailto:guido.cavaletti@unimibit">guido.cavaletti@unimibit</a>'
    assert result["correspondingAuthorList"] == [f"{link} (RM)", f"{link} (GC)"]


FRONT = """
<contrib-group>
  <contrib contrib-type="author" deceased="yes">
    <contrib-id contrib-id-type="orcid" authenticated="true">https://orcid.org/0-1</contrib-id>
    <name><surname>Doe</surname><given-names>Jane</given-names></name>
    <role content-type="http://credit/writing">Writing</role><role>Tea</role>
    <xref ref-type="aff" rid="aff1"/><xref ref-type="aff" rid="edit1"/>
    <xref ref-type="fn" rid="cur1"><sup>¤a</sup></xref>
    <xref ref-type="fn" rid="cur2"><sup>¤b</sup></xref>
    <xref ref-type="fn" rid="fn1"/>
  </contrib>
  <contrib contrib-type="author">
    <name><surname>Roe</surname></name><xref ref-type="fn" rid="fn1"/>
  </contrib>
  <contrib contrib-type="author"/>
</contrib-group>
<aff id="aff1"><institution>Institute</institution>, <addr-line>City</addr-line></aff>
<aff id="edit1"><addr-line>Elsewhere</addr-line></aff>
<author-notes>
  <fn fn-type="con"><p>Did it all: JD.</p></fn>
  <fn fn-type="conflict"><p>None.</p></fn>
  <fn id="cur1" fn-type="current-aff"><p>Current address: Here</p></fn>
  <fn id="cur2" fn-type="current-aff"><p>Current Address: There</p></fn>
  <fn id="fn1" fn-type="other"><p>¶ Equal.</p></fn>
</author-notes>
"""


def test_details():
    document = article_xml("10.1/a").replace("</title-group>", "</title-group>" + FRONT)
    result = parse_authors(document.encode())
    first, second = result["authors"]  # the empty third one is ignored
    assert first["deceased"] and not second["deceased"]
    assert first["orcid"] == {"value": "https://orcid.org/0-1", "authenticated": True}
    assert first["roles"] == [
        {"content": "Writing", "type": "http://credit/writing"},
        {"content": "Tea", "type": None},
    ]
    assert first["affiliations"] == ["Institute City"]
    assert first["currentAddresses"] == ["Current address: Here", "There"]
    assert first["relatedFootnote"] and second["relatedFootnote"]
    assert second["customFootnotes"] == ['<p><span class="rel-footnote">¶</span>Equal.</p>']
    assert result["authorContributions"] == ["Did it all: JD."]
    assert result["competingInterests"] == ["None."]
    assert result["correspondingAuthorList"] == []
