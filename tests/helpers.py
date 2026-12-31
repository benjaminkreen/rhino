"""Building article packages, and calling the API with them."""

import io
import re
import zipfile
from pathlib import Path

from rhino.doi import escape

FIXTURES = Path(__file__).parent / "fixtures"
ARTICLES = FIXTURES / "articles"
MANIFESTS = FIXTURES / "manifests"
PACKAGES = FIXTURES / "packages"

ONE_EISSN = "1932-6203"
BIOLOGY_EISSN = "1545-7885"


class Api:
    """The test client, with bodies checked against the expected status."""

    def __init__(self, client):
        self.client = client

    def call(self, method, path, status=200, **kwargs):
        response = self.client.open(path, method=method, **kwargs)
        assert response.status_code == status, response.text
        return response

    def get(self, path, status=200, **kwargs):
        return self.call("GET", path, status, **kwargs)

    def get_json(self, path):
        response = self.get(path)
        assert response.headers["Content-Type"] == "application/json;charset=UTF-8"
        return response.get_json()

    def post(self, path, status=201, **kwargs):
        return self.call("POST", path, status, **kwargs)

    def patch(self, path, body, status=200):
        return self.call("PATCH", path, status, json=body)

    def delete(self, path, status=200):
        return self.call("DELETE", path, status)

    def error(self, method, path, status, **kwargs):
        """Make a call that should fail, and return the message."""
        response = self.call(method, path, status, **kwargs)
        assert response.mimetype == "text/plain"
        return response.text.strip()

    def ingest(self, archive, status=201, bucket=None):
        data = {"archive": (io.BytesIO(archive), "article.zip")}
        if bucket:
            data["bucket"] = bucket
        response = self.post("/articles", status, data=data)
        return response.get_json() if status == 201 else response.text.strip()

    def publish(self, doi, **options):
        """Ingest a synthetic article and make a revision of it."""
        ingestion = self.ingest(article_zip(doi, **options))
        self.post(f"{article_path(doi)}/revisions?ingestion={ingestion['ingestionNumber']}")
        return ingestion


def article_path(doi):
    return f"/articles/{escape(doi)}"


def pack(entries):
    """Make a zip archive from a mapping of names to bytes or text."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def unpack(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def package_entries(directory):
    """The entries of a package fixture. Only its XML is real; its other files are stand-ins."""
    manifest = (directory / "manifest.xml").read_text("utf-8")
    names = re.findall(r'entry="([^"]+)"', manifest)
    return {
        name: (directory / name).read_bytes()
        if (directory / name).exists()
        else f"content of {name}".encode()
        for name in names
    }


def article_xml(
    doi,
    title="A title",
    eissn=ONE_EISSN,
    article_type="Research Article",
    date=(2020, 1, 31),
    related=(),
    figures=(),
    body="",
    custom_meta=(),
):
    links = "".join(
        f'<related-article related-article-type="{t}" xlink:href="info:doi/{d}"/>'
        for t, d in related
    )
    figure_nodes = "".join(
        f'<fig><object-id pub-id-type="doi">{d}</object-id><label>Figure</label>'
        f'<graphic xlink:href="info:doi/{d}"/></fig>'
        for d in figures
    )
    meta = "".join(
        f"<custom-meta><meta-name>{n}</meta-name><meta-value>{v}</meta-value></custom-meta>"
        for n, v in custom_meta
    )
    year, month, day = date
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE article PUBLIC "-//NLM//DTD Journal Publishing DTD v3.0 20080202//EN"
  "http://dtd.nlm.nih.gov/publishing/3.0/journalpublishing3.dtd">
<article xmlns:xlink="http://www.w3.org/1999/xlink" article-type="research-article">
  <front>
    <journal-meta>
      <journal-title-group><journal-title>Journal</journal-title></journal-title-group>
      <issn pub-type="epub">{eissn}</issn>
    </journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">{doi}</article-id>
      <article-categories>
        <subj-group subj-group-type="heading"><subject>{article_type}</subject></subj-group>
      </article-categories>
      <title-group><article-title>{title}</article-title></title-group>
      <pub-date pub-type="epub"><day>{day}</day><month>{month}</month><year>{year}</year></pub-date>
      {links}
      <permissions><license><license-p>Free to use.</license-p></license></permissions>
      <custom-meta-group>{meta}</custom-meta-group>
    </article-meta>
  </front>
  <body>{body}{figure_nodes}</body>
</article>"""


def article_entries(doi, manifest_objects="", **options):
    stub = doi.rsplit("/", 1)[-1]
    entries = {
        f"{stub}.xml": article_xml(doi, **options),
        f"{stub}.pdf": "PDF",
    }
    objects = manifest_objects
    for figure in options.get("figures", ()):
        name = figure.rsplit("/", 1)[-1] + ".PNG_M"
        entries[name] = "PNG"
        objects += (
            f'<object type="figure" uri="info:doi/{figure}">'
            f'<representation entry="{name}" key="{figure}.PNG_M" mimetype="image/png"'
            ' type="medium"/></object>'
        )
    entries["manifest.xml"] = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE manifest SYSTEM "manifest.dtd">
<manifest>
  <articleBundle>
    <article uri="info:doi/{doi}">
      <representation entry="{stub}.xml" key="{doi}.XML" mimetype="application/xml"
                      type="manuscript"/>
      <representation entry="{stub}.pdf" key="{doi}.PDF" mimetype="application/pdf"
                      type="printable"/>
    </article>{objects}
  </articleBundle>
  <ancillary>
    <file entry="manifest.xml" key="{doi}.manifest.xml" mimetype="application/xml"/>
  </ancillary>
</manifest>"""
    return entries


def article_zip(doi, **options):
    return pack(article_entries(doi, **options))
