"""Services about the system itself: configuration, DOI lookup, and editorial files."""

import os

from flask import Blueprint, current_app
from sqlalchemy import select

from .. import __version__, rhino, views
from ..doi import Doi
from ..errors import NotFound, RestError
from ..http import json_response, param
from ..models import ArticleItem
from ..services import comments, publishing
from ..storage import ObjectNotFound
from .articles import serve_object

blueprint = Blueprint("system", __name__)


@blueprint.get("/")
def index():
    """List the available routes."""
    routes = {}
    for rule in current_app.url_map.iter_rules():
        if rule.endpoint != "static":
            routes.setdefault(rule.rule, set()).update(rule.methods - {"HEAD", "OPTIONS"})
    return json_response(
        {
            "service": "rhino",
            "version": __version__,
            "routes": {path: sorted(methods) for path, methods in sorted(routes.items())},
        }
    )


@blueprint.get("/config")
def get_config():
    readers = {"build": _build_config, "repo": _repo_config, "run": _run_config}
    reader = readers.get(param("type", str.lower))
    if reader is None:
        raise RestError(
            f"Invalid configuration type parameter. Options are: [{', '.join(readers)}]"
        )
    return json_response(reader())


def _build_config():
    # The build may stamp these in the environment; there is no other source for them.
    return {
        "version": __version__,
        "buildDate": os.environ.get("RHINO_BUILD_DATE", ""),
        "buildUser": os.environ.get("RHINO_BUILD_USER", ""),
        "gitCommitIdAbbrev": os.environ.get("RHINO_GIT_COMMIT", "")[:7],
    }


def _repo_config():
    config = rhino().config

    def describe(bucket):
        return {"address": bucket.address, "bucket": bucket.bucket}

    return {
        "editorial": describe(config.editorial) if config.editorial else None,
        "corpus": {
            **describe(config.corpus),
            "secondaryBuckets": list(config.corpus.secondary_buckets),
        },
    }


def _run_config():
    return {"host": rhino().host, "started": rhino().started}


@blueprint.get("/dois/<doi:doi>")
def resolve_doi(doi):
    """Say what kind of thing a DOI belongs to."""
    session = rhino().db.session
    items = session.scalars(select(ArticleItem).where(ArticleItem.doi == doi.name)).all()
    if items:
        article = items[0].ingestion.article
        kind = "article" if article.doi == doi.name else "asset"
        ingestions = sorted({i.ingestion for i in items}, key=lambda i: i.ingestion_number)
        found = {"type": kind, "article": views.overview(Doi(article.doi), ingestions)}
    elif comment := comments.get_comment(session, doi):
        article = comment.article
        found = {"type": "comment", "article": views.overview(Doi(article.doi), article.ingestions)}
    elif issue := publishing.get_issue(session, doi):
        found = {"type": "issue", "journal": views.journal(issue.volume.journal)}
    elif volume := publishing.get_volume(session, doi):
        found = {"type": "volume", "journal": views.journal(volume.journal)}
    else:
        raise NotFound(f"DOI not found: {doi}")
    return json_response({"doi": doi.name, **found})


@blueprint.get("/repo/<key>/<version>")
def get_editorial_object(key, version):
    """Serve ``<key>/<version>`` from the editorial bucket."""
    r = rhino()
    if r.config.editorial is None:
        raise NotFound("contentRepo.editorial is not configured")
    try:
        return serve_object(r.storage.get_object(r.config.editorial.bucket, f"{key}/{version}"))
    except ObjectNotFound:
        raise NotFound(f"Object not found: {key}, version {version}") from None
