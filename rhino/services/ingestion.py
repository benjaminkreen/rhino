"""Ingesting an article from a zip archive that holds its files and a manifest."""

import re
import zipfile

from sqlalchemy import select

from ..db import begin_write
from ..doi import Doi
from ..errors import RestError
from ..models import Article, ArticleFile, ArticleIngestion, ArticleItem, Journal
from ..xml.article import parse_manuscript
from ..xml.engine import XmlContentError
from ..xml.manifest import FILE_TYPES, FILE_TYPES_BY_ASSET_TYPE, ManifestError, parse_manifest
from .articles import get_article, last_ingestion_number

MANIFEST = "manifest.xml"

_ASSET_TYPE_BY_ELEMENT = {
    "fig": "figure",
    "table-wrap": "table",
    "graphic": "graphic",
    "disp-formula": "graphic",
    "inline-formula": "graphic",
    "supplementary-material": "supplementaryMaterial",
    "sub-article": "reviewLetter",
}


def ingest(session, storage, config, archive_file, bucket=None):
    """Store an article package and return its new ingestion.

    Everything is validated before the first file is stored. The files are stored before the
    database is written to, so that no transaction stays open while they upload.
    """
    bucket = _resolve_bucket(config, bucket)
    try:
        with zipfile.ZipFile(archive_file) as archive:
            return _ingest(session, storage, config, archive, bucket)
    except zipfile.BadZipFile as e:
        raise RestError(f"Invalid zip archive: {e}") from e
    except ManifestError as e:
        raise RestError(f"Invalid manifest: {e}") from e
    except XmlContentError as e:
        raise RestError(f"Invalid article XML: {e}") from e


def _ingest(session, storage, config, archive, bucket):
    manifest = _read_manifest(archive)
    manuscript = parse_manuscript(
        archive.read(_manuscript_entry(manifest)),
        config.revision_date_meta_name,
        config.publication_stage_meta_name,
    )
    if Doi(manifest.article.uri) != manuscript.doi:
        raise RestError(
            f'Article DOI is inconsistent. From manifest: "{manifest.article.uri}" '
            f'From manuscript: "{manuscript.doi}"'
        )
    items = _plan_items(manifest, manuscript)
    if manuscript.fields["title"] is None:
        raise RestError("Article title not found in manuscript")
    _check_items_are_unclaimed(session, manuscript.doi, [doi for doi, _, _ in items])
    journal = _find_journal(session, config, manuscript.fields, bucket)

    stored = []
    try:

        def store(file, download_name):
            with archive.open(file.entry) as content:
                ref = storage.put(bucket, file.key, content, file.mimetype, download_name)
            stored.append(ref)
            return ArticleFile(
                bucket_name=ref.bucket,
                crepo_key=ref.key,
                crepo_uuid=ref.uuid,
                file_size=archive.getinfo(file.entry).file_size,
                ingested_file_name=file.entry,
            )

        new_items, new_files = [], []
        for doi, item_type, files in items:
            item = ArticleItem(doi=doi.name, item_type=item_type)
            for file_type, file in files.items():
                row = store(file, _download_name(doi.name, file.entry))
                row.file_type = file_type
                row.item = item
                new_files.append(row)
            new_items.append(item)
        for file in manifest.ancillary_files:
            new_files.append(store(file, file.entry))

        begin_write(session)
        # Another ingestion may have claimed one of the DOIs during the upload.
        _check_items_are_unclaimed(session, manuscript.doi, [doi for doi, _, _ in items])
        ingestion = _save(session, manifest, manuscript, journal, new_items, new_files)
        session.commit()
        return ingestion
    except BaseException:
        session.rollback()
        storage.discard(stored)
        raise


def _save(session, manifest, manuscript, journal, items, files):
    article = get_article(session, manuscript.doi)
    if article is None:
        article = Article(doi=manuscript.doi.name)
        session.add(article)
        session.flush()
    fields = manuscript.fields
    ingestion = ArticleIngestion(
        article=article,
        journal=journal,
        ingestion_number=last_ingestion_number(session, article) + 1,
        title=fields["title"],
        publication_date=fields["publicationDate"],
        revision_date=manuscript.revision_date,
        publication_stage=manuscript.publication_stage,
        article_type=fields["articleType"],
        items=items,
        files=files,
    )
    striking = next((a for a in manifest.assets if a.is_striking_image), None)
    if striking is not None:
        ingestion.striking_image = next(i for i in items if Doi(i.doi) == Doi(striking.uri))
    session.add(ingestion)
    return ingestion


def _resolve_bucket(config, bucket):
    if bucket is None:
        return config.corpus.bucket
    allowed = config.corpus.all_buckets
    if bucket not in allowed:
        raise RestError(
            f"Invalid bucket name: {bucket}. Allowed values are: [{', '.join(allowed)}]. "
            "(Allowed values are specified by rhino.yaml.)"
        )
    return bucket


def _read_manifest(archive):
    entries = {info.filename for info in archive.infolist() if not info.is_dir()}
    if MANIFEST not in entries:
        raise RestError("Archive has no manifest file")
    manifest = parse_manifest(archive.read(MANIFEST))

    described = manifest.entry_names
    missing, extra = sorted(described - entries), sorted(entries - described)
    if missing or extra:
        message = "Manifest is not consistent with files in archive."
        if missing:
            message += f" Files in manifest not included in archive: [{', '.join(missing)}]"
        if extra:
            message += f" Files in archive not described in manifest: [{', '.join(extra)}]"
        raise RestError(message)
    return manifest


def _manuscript_entry(manifest):
    file = manifest.article.files.get("manuscript")
    if file is None:
        raise RestError("Manuscript entry not found in manifest")
    return file.entry


def _plan_items(manifest, manuscript):
    """Match the manifest with the manuscript: ``(doi, item type, {file type: file})``."""
    items = []
    for asset in manifest.assets:
        doi = Doi(asset.uri)
        if any(doi == other for other, _, _ in items):
            raise RestError(f"Manifest has more than one asset with DOI: {doi}")
        item_type = "article" if asset.is_article else _asset_type(asset, doi, manuscript)
        for file_type in asset.files:
            if file_type not in FILE_TYPES:
                raise RestError(f"File type not recognized: {file_type}")
            if file_type not in FILE_TYPES_BY_ASSET_TYPE[item_type]:
                raise RestError(f"File type is not valid for {item_type}: {file_type}")
        # Use the manuscript's spelling of the article's own DOI.
        items.append((manuscript.doi if doi == manuscript.doi else doi, item_type, asset.files))

    missing = manuscript.asset_elements.keys() - {doi for doi, _, _ in items}
    if missing:
        names = ", ".join(sorted(doi.name for doi in missing))
        raise RestError(
            f"Asset DOIs mentioned in manuscript are not included in package: [{names}]"
        )
    return items


def _asset_type(asset, doi, manuscript):
    elements = manuscript.asset_elements.get(doi)
    if elements is None:
        if asset.is_striking_image:
            return "standaloneStrikingImage"
        raise RestError(f"Asset not mentioned in manuscript: {asset.uri}")
    types = set()
    for element in elements:
        if element not in _ASSET_TYPE_BY_ELEMENT:
            raise RestError(f"XML node name could not be matched to asset type: {element}")
        types.add(_ASSET_TYPE_BY_ELEMENT[element])
    if len(types) > 1:
        raise RestError(f"Ambiguous nodes: {', '.join(sorted(types))}")
    return types.pop()


def _check_items_are_unclaimed(session, article_doi, item_dois):
    for doi in item_dois:
        owners = session.scalars(
            select(Article.doi)
            .join(Article.ingestions)
            .join(ArticleItem, ArticleItem.ingestion_id == ArticleIngestion.id)
            .where(ArticleItem.doi == doi.name)
            .distinct()
        )
        for owner in owners:
            if Doi(owner) != article_doi:
                raise RestError(
                    f"Incoming article ingestion (doi:{article_doi}) has a duplicate article "
                    f"asset. Duplicate asset belongs to article doi: {owner}."
                )


def _find_journal(session, config, fields, bucket):
    if bucket in config.corpus.secondary_buckets:
        key = fields["journalName"]
        journal = session.scalar(select(Journal).where(Journal.journal_key == key))
        if journal is None:
            raise RestError(f"Journal key from XML was not matched to a journal: {key}")
        return journal
    eissn = fields["eIssn"]
    if eissn is None:
        raise RestError(f"eIssn not set for article: {fields['doi']}")
    journal = session.scalar(select(Journal).where(Journal.eissn == eissn))
    if journal is None:
        raise RestError(f"XML contained eIssn that was not matched to a journal: {eissn}")
    return journal


def _download_name(doi_name, entry):
    """Name a file after its DOI, so that ``foo.PNG_M`` is downloaded as ``<doi>.PNG``."""
    extension = entry.rsplit(".", 1)[-1]
    extension = re.sub(r"^(png)_\w+$", r"\1", extension, flags=re.IGNORECASE)
    return f"{doi_name.rsplit('/', 1)[-1]}.{extension}"
