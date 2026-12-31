"""Rhino: a journal-article repository exposed as a JSON API.

Relational data is held in SQLite (through SQLAlchemy) and article files in any
S3-compatible object store.
"""

import datetime as dt
import socket

__version__ = "3.0.0"


def create_app(config=None):
    """Build the Flask application.

    ``config`` may be a :class:`rhino.config.Config`, a mapping with the same shape as
    ``rhino.yaml``, or ``None`` to load the file named by ``$RHINO_CONFIG``.
    """
    from flask import Flask

    from . import api, cli, errors
    from .config import Config
    from .db import Database
    from .http import DoiConverter
    from .storage import ObjectStorage

    if not isinstance(config, Config):
        config = Config.from_mapping(config) if config is not None else Config.load()

    app = Flask("rhino")
    app.config["MAX_CONTENT_LENGTH"] = config.max_upload_bytes
    app.url_map.strict_slashes = False
    app.url_map.converters["doi"] = DoiConverter

    app.extensions["rhino"] = Rhino(config, Database(config.database_url), ObjectStorage(config))
    app.teardown_appcontext(lambda _exc: rhino().db.close_session())

    errors.register(app)
    api.register(app)
    cli.register(app)
    return app


class Rhino:
    """The collaborators shared by every request."""

    def __init__(self, config, db, storage):
        self.config = config
        self.db = db
        self.storage = storage
        self.host = socket.gethostname()
        self.started = dt.datetime.now(dt.UTC)


def rhino() -> Rhino:
    """Return the collaborators of the current application."""
    from flask import current_app

    return current_app.extensions["rhino"]
