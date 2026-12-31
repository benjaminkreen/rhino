"""The ``manifest.xml`` of an ingestible archive."""

from dataclasses import dataclass

from .engine import XmlContentError, on_saxon_thread

# Asset types, and the file types that each may have.
_THUMBNAILED = ("original", "small", "inline", "medium", "large")
FILE_TYPES_BY_ASSET_TYPE = {
    "article": ("manuscript", "printable"),
    "figure": _THUMBNAILED,
    "table": _THUMBNAILED,
    "graphic": ("original", "thumbnail"),
    "reviewLetter": ("letter",),
    "supplementaryMaterial": ("supplementary",),
    "standaloneStrikingImage": _THUMBNAILED,
}
FILE_TYPES = frozenset(t for types in FILE_TYPES_BY_ASSET_TYPE.values() for t in types)


class ManifestError(XmlContentError):
    pass


@dataclass(frozen=True)
class ManifestFile:
    entry: str
    key: str
    mimetype: str


@dataclass(frozen=True)
class Asset:
    is_article: bool
    type: str
    uri: str
    is_striking_image: bool
    files: dict[str, ManifestFile]


@dataclass(frozen=True)
class Manifest:
    article: Asset
    objects: tuple[Asset, ...]
    ancillary_files: tuple[ManifestFile, ...]

    @property
    def assets(self):
        return (self.article, *self.objects)

    @property
    def entry_names(self):
        return {f.entry for asset in self.assets for f in asset.files.values()} | {
            f.entry for f in self.ancillary_files
        }


@on_saxon_thread
def parse_manifest(parse, data):
    root = parse(data)
    article_node = root.find("/manifest/articleBundle/article")
    if article_node is None:
        raise ManifestError("Manifest does not have <article> element")
    article = _asset(article_node, is_article=True)
    objects = tuple(
        _asset(node, is_article=False) for node in root.find_all("/manifest/articleBundle/object")
    )

    seen = set()
    for asset in (article, *objects):
        if asset.uri in seen:
            raise ManifestError(f"Manifest has assets with duplicate uri: {asset.uri}")
        seen.add(asset.uri)

    ancillary = tuple(_file(node) for node in root.find_all("/manifest/ancillary/file"))
    return Manifest(article, objects, ancillary)


def _asset(node, is_article):
    asset_type = node.read("@type")
    uri = _require(node, "uri")
    if is_article:
        if asset_type is not None:
            raise ManifestError("<article> element should not have 'type' attribute")
        asset_type = "article"
    elif asset_type is None:
        raise ManifestError(f"'{node.name}' node must have 'type' attribute")
    elif asset_type not in FILE_TYPES_BY_ASSET_TYPE:
        raise ManifestError(f"Unrecognized asset type: {asset_type}")

    files = {}
    for representation in node.find_all("representation"):
        file, file_type = _file(representation), _require(representation, "type")
        if file_type in files:
            raise ManifestError(
                f'<{node.name} uri="{uri}"> has representations with duplicate type: {file_type}'
            )
        files[file_type] = file
    is_striking_image = (node.read("@strkImage") or "").lower() == "true"
    return Asset(is_article, asset_type, uri, is_striking_image, files)


def _file(node):
    return ManifestFile(*(_require(node, name) for name in ("entry", "key", "mimetype")))


def _require(node, attribute):
    value = node.read("@" + attribute)
    if value is None:
        raise ManifestError(f"'{node.name}' node must have '{attribute}' attribute")
    return value
