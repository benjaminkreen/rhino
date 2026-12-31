"""A small XPath-oriented wrapper around ``saxonche``.

SaxonC aborts the whole process if processors are created on several threads, so one
dedicated thread owns the only processor. Functions that touch XML are decorated with
:func:`on_saxon_thread`; they take and return plain Python values, and nodes must not
outlive them.
"""

import codecs
import functools
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from saxonche import PySaxonApiError, PySaxonProcessor

XLINK = "http://www.w3.org/1999/xlink"

_PARSER_FEATURES = {
    # Never follow a reference out of the document (articles all name a DTD at nlm.nih.gov).
    "http://apache.org/xml/features/nonvalidating/load-external-dtd": "false",
    "http://xml.org/sax/features/external-general-entities": "false",
    "http://xml.org/sax/features/external-parameter-entities": "false",
    # Limit entity expansion and nesting depth.
    "http://javax.xml.XMLConstants/feature/secure-processing": "true",
}

# Serialize a node with only the namespace declarations that it uses.
_SERIALIZE_QUERY = """
declare copy-namespaces no-preserve, no-inherit;
declare context item external;
serialize((<x>{.}</x>)/node(), map {'method': 'xml', 'omit-xml-declaration': true()})
"""


class XmlContentError(Exception):
    """The document isn't well-formed, or doesn't contain what it is required to."""


class _Engine:
    def __init__(self):
        self._processor = PySaxonProcessor(license=False)
        for feature, value in _PARSER_FEATURES.items():
            self._processor.set_configuration_property(
                "http://saxon.sf.net/feature/parserFeature?uri=" + feature.replace(":", "%3A"),
                value,
            )
        self._builder = self._processor.new_document_builder()
        self._xpath = self._processor.new_xpath_processor()
        self._xpath.declare_namespace("xlink", XLINK)
        self._xpath.set_caching(True)
        self._serializer = self._processor.new_xquery_processor()
        self._serializer.set_query_content(_SERIALIZE_QUERY)

    def parse(self, data):
        try:
            document = self._builder.parse_xml(xml_text=_decode(data), encoding="UTF-8")
        except PySaxonApiError as e:
            raise XmlContentError(f"Invalid XML: {e}") from e
        return Node(self, document)

    def evaluate(self, query, node):
        self._xpath.set_context(xdm_item=node)
        return self._xpath.evaluate(query)

    def serialize(self, node):
        self._serializer.set_context(xdm_item=node)
        text = str(self._serializer.run_query_to_value())
        # Saxon writes characters such as the no-break space as references. Undo that, because
        # the result is always embedded in a Unicode string. A literal "&#xa0;" can't be
        # mistaken for one, since its ampersand would have been escaped.
        return re.sub(
            r"&#x([0-9a-fA-F]{2,6});",
            lambda m: chr(int(m[1], 16)) if int(m[1], 16) >= 0x80 else m[0],
            text,
        )


class Node:
    __slots__ = ("_engine", "_item")

    def __init__(self, engine, item):
        self._engine = engine
        self._item = item

    def find_all(self, query):
        result = self._engine.evaluate(query, self._item)
        if result is None:
            return []
        return [Node(self._engine, result.item_at(i)) for i in range(result.size)]

    def find(self, query):
        return next(iter(self.find_all(query)), None)

    @property
    def name(self):
        return self._item.local_name

    @property
    def text(self):
        return self._item.string_value

    @property
    def xml(self):
        """The node's markup, including its own tags."""
        return self._engine.serialize(self._item)

    def read(self, query):
        """Whitespace-normalized text of the first match, or None if absent or blank."""
        node = self.find(query)
        return (normalize_space(node.text) or None) if node else None


# Unicode whitespace other than the non-breaking kinds, which are significant.
_SPACE = "\t\n\x0b\x0c\r \x85\u1680\u2000-\u2006\u2008-\u200a\u2028\u2029\u205f\u3000"
_SPACES = re.compile(f"[{_SPACE}]+")


def normalize_space(text):
    return _SPACES.sub(" ", text).strip(" ")


_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
_ENCODING_DECLARATION = re.compile(rb"""^<\?xml[^>]*?\sencoding\s*=\s*["']([A-Za-z0-9._-]+)["']""")


def _decode(data):
    encoding = next((name for bom, name in _BOMS if data.startswith(bom)), None)
    if encoding is None:
        declared = _ENCODING_DECLARATION.match(data)
        encoding = declared[1].decode("ascii") if declared else "utf-8"
    try:
        return data.decode(encoding)
    except (LookupError, UnicodeDecodeError) as e:
        raise XmlContentError(f"Invalid XML: can't decode as {encoding}") from e


class _Worker:
    def __init__(self):
        self._local = threading.local()
        self._executor = ThreadPoolExecutor(1, thread_name_prefix="saxon")

    def run(self, function, args, kwargs):
        if getattr(self._local, "engine", None) is not None:
            return function(self._local.engine, *args, **kwargs)
        return self._executor.submit(self._call, function, args, kwargs).result()

    def _call(self, function, args, kwargs):
        if getattr(self._local, "engine", None) is None:
            self._local.engine = _Engine()
        return function(self._local.engine, *args, **kwargs)


_worker = _Worker()


def _reset_after_fork():
    global _worker
    _worker = _Worker()


os.register_at_fork(after_in_child=_reset_after_fork)


def on_saxon_thread(function):
    """Run ``function`` on the Saxon thread, passing it a ``parse(bytes) -> Node`` first."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        return _worker.run(lambda engine, *a, **k: function(engine.parse, *a, **k), args, kwargs)

    return wrapper
