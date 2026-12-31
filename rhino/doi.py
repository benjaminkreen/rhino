"""DOI names, their URI forms, and the escaping used to put them in a URL path segment."""

import re

# The order matters only for readability: no prefix is a prefix of another.
URI_PREFIXES = {
    "info_doi": "info:doi/",
    "doi": "doi:",
    "https_resolver": "https://doi.org/",
    "http_resolver": "http://doi.org/",
    "https_dx_resolver": "https://dx.doi.org/",
    "http_dx_resolver": "http://dx.doi.org/",
}


class InvalidEscapedDoi(ValueError):
    pass


class Doi:
    """A DOI. Compared without regard to case, but remembers the case it was written in."""

    __slots__ = ("name",)

    def __init__(self, value):
        for prefix in URI_PREFIXES.values():
            if value.startswith(prefix):
                value = value[len(prefix) :]
                break
        self.name = value

    def as_uri(self, style="https_resolver"):
        return URI_PREFIXES[style] + self.name

    def __eq__(self, other):
        return isinstance(other, Doi) and self.name.lower() == other.name.lower()

    def __hash__(self):
        return hash(self.name.lower())

    def __str__(self):
        return self.name

    def __repr__(self):
        return f"Doi({self.name!r})"


def escape(doi_name):
    """Escape a DOI for a URL path: ``/`` becomes ``++`` and ``+`` becomes ``+-``."""
    return doi_name.replace("+", "+-").replace("/", "++")


def unescape(escaped):
    """Invert :func:`escape`, rejecting anything it could not have produced."""

    def replace(match):
        try:
            return {"++": "/", "+-": "+"}[match[0]]
        except KeyError:
            raise InvalidEscapedDoi(
                f"Invalid escaped DOI: {escaped!r}. In a URL, write '/' as '++' and '+' as '+-'."
            ) from None

    return Doi(re.sub(r"\+.?|/", replace, escaped, flags=re.DOTALL))
