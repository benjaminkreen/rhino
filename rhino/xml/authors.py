"""Author information from an article manuscript, as ready-to-display HTML and text."""

import re
from collections import Counter

from .engine import on_saxon_thread

# Rewrites the markup of a <corresp> element as HTML. Applied in this order.
_CORRESPONDING_MARKUP = [
    (re.compile(pattern, re.ASCII), replacement)
    for pattern, replacement in (
        (r"</?corresp[^>]*>", ""),
        (
            r'<email(?:\s+xmlns:xlink\s*=\s*"http://www\.w3\.org/1999/xlink"\s*'
            r'|\s+xlink:type\s*=\s*"simple"\s*)*>(.*?)</email>',
            r'<a href="mailto:\1">\1</a>',
        ),
        (r"^(?:\* )?E-mail:", '<span class="email">* E-mail:</span>'),
        (r"\* ?To whom", '<span class="email">*</span>To whom'),
        (r"</?sec(?:\s[^>]*)?>", ""),
        (r"<list-item>", "\n<li>"),
        (r"</list-item>", "</li>"),
        (r"</list>", "</ul>"),
        (r'<list(?:\s+list-type="bullet")?>', '<ul class="bulletlist">'),
        (r'<list\s+list-type="([^"]*)">', r'<ol class="\1">'),
        (r"<list(?:\s[^>]*)?>", '<ul class="bulletlist">'),
        (r"<title[^>]*>", ""),
        (r"</?body[^>]*>", ""),
    )
]


@on_saxon_thread
def parse_authors(parse, data):
    """Return the response body of the "authors" service."""
    root = parse(data)
    return {
        "authors": _AuthorReader(root).read(),
        "authorContributions": [n.text for n in root.find_all("//author-notes/fn[@fn-type='con']")],
        "competingInterests": [n.text for n in root.find_all("//fn[@fn-type='conflict']")],
        "correspondingAuthorList": _corresponding_author_list(root),
    }


class _AuthorReader:
    def __init__(self, root):
        self._contribs = root.find_all(
            "/article/front/article-meta/contrib-group/contrib[@contrib-type='author']"
        )
        # Not every <aff> is an affiliation. Those that are have an ID that says so.
        self._affiliations = {
            _attr(n, "id"): " ".join(
                part for part in (n.read(".//institution"), n.read(".//addr-line")) if part
            )
            for n in root.find_all("//aff[starts-with(@id, 'aff')]")
        }
        self._addresses = {
            _attr(n, "id"): n.read(".//p") for n in root.find_all("//fn[@fn-type='current-aff']")
        }
        self._footnotes = {}
        for note in root.find_all("//fn[@fn-type='other']"):
            paragraph = note.find(".//p")
            self._footnotes[_attr(note, "id")] = paragraph.xml if paragraph else ""
        self._footnote_uses = Counter(
            n.text for n in root.find_all("//contrib/xref[@ref-type='fn']/@rid")
        )
        self._correspondence = {}
        for node in root.find_all("//author-notes/corresp[@id]"):
            self._correspondence.setdefault(_attr(node, "id"), node)

    def read(self):
        authors = []
        for contrib in self._contribs:
            surname = contrib.find("name/surname")
            given_names = contrib.find("name/given-names")
            if surname is None and given_names is None:
                # The author may be a group rather than a person.
                given_names = contrib.find(".//collab")
                if given_names is None:
                    continue
                if authors and authors[-1].get("onBehalfOf") is not None:
                    # The group that the previous author wrote on behalf of, already named there.
                    # Its footnotes are about that author's entry, and it ends the list.
                    authors[-1]["customFootnotes"] += [
                        _format_footnote(note, "") for note, _ in self._custom_footnotes(contrib)
                    ]
                    break
            authors.append(self._author(contrib, surname, given_names))
        return authors

    def _author(self, contrib, surname, given_names):
        footnotes = self._custom_footnotes(contrib)
        orcid = contrib.find("contrib-id[@contrib-id-type='orcid']")
        author = {
            "givenNames": _text(given_names),
            "surnames": _text(surname),
            "suffix": _text(contrib.find(".//name/suffix")),
            "onBehalfOf": _text(contrib.find(".//on-behalf-of")),
            "orcid": orcid
            and {
                "value": orcid.text,
                "authenticated": (_attr(orcid, "authenticated") or "").lower() == "true",
            },
            "equalContrib": contrib.find(".//@equal-contrib") is not None,
            "deceased": contrib.find(".//@deceased") is not None,
            "relatedFootnote": any(self._footnote_uses[note_id] > 1 for _, note_id in footnotes),
            "corresponding": self._corresponding(contrib),
            "currentAddresses": self._current_addresses(contrib),
            "affiliations": [
                self._affiliations[rid]
                for rid in _refs(contrib, ".//xref[@ref-type='aff']")
                if rid in self._affiliations
            ],
            "customFootnotes": [
                _format_footnote(note, '<span class="rel-footnote">¶</span>')
                for note, _ in footnotes
            ],
            "roles": [
                {"content": role.text, "type": _attr(role, "content-type")}
                for role in contrib.find_all(".//role")
            ],
        }
        author["fullName"] = full_name(author["givenNames"], author["surnames"], author["suffix"])
        return author

    def _custom_footnotes(self, contrib):
        return [
            (self._footnotes[rid], rid)
            for rid in _refs(contrib, ".//xref[@ref-type='fn']")
            if rid in self._footnotes
        ]

    def _corresponding(self, contrib):
        """The whole statement for the article, even if it names other authors as well."""
        rids = _refs(contrib, "(.//xref[@ref-type='corresp'])[1]")
        node = self._correspondence.get(rids[0]) if rids else None
        return _corresponding_html(node) if node else None

    def _current_addresses(self, contrib):
        refs = _refs(contrib, ".//xref[@ref-type='fn'][sup[contains(text()[1], '¤')]]")
        addresses = [self._addresses[rid] for rid in refs if self._addresses.get(rid)]
        # Only the first keeps its "Current address:" label.
        return addresses[:1] + [
            re.sub(r"Current\s[Aa]ddress:\s*", "", a, flags=re.ASCII) for a in addresses[1:]
        ]


def full_name(given_names, surnames, suffix):
    return " ".join(part for part in (given_names, surnames, suffix) if part)


def _refs(node, query):
    return [n.text for n in node.find_all(f"({query})/@rid")]


def _attr(node, name):
    attribute = node.find("@" + name)
    return attribute.text if attribute else None


def _text(node):
    return node.text if node else None


def _format_footnote(note, marker):
    """Replace the pilcrow that introduces a footnote with ``marker``."""
    note = note.replace("<sup>¶</sup>", marker)
    return re.sub(r"^<p>¶?\s*", lambda _: "<p>" + marker, note, flags=re.ASCII)


def _corresponding_html(node):
    html = node.xml
    for pattern, replacement in _CORRESPONDING_MARKUP:
        html = pattern.sub(replacement, html)
    return html


def _corresponding_author_list(root):
    """Split the statement about corresponding authors into one entry per e-mail address."""
    node = root.find("//corresp")
    if node is None:
        return []
    html = re.sub(r"<span.*?/span>", "", _corresponding_html(node))
    html = re.sub(r".*?[Ee]-mail:", "", html, count=1).replace("\n", "")
    entries = (
        re.sub(r"[,;]|[Ee]-?mail:", "", entry).strip() for entry in re.split(r"(?=<a)", html)
    )
    return [entry for entry in entries if entry]
