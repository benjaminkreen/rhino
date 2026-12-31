"""The HTTP interface. In every path, a DOI is written with ``/`` as ``++`` and ``+`` as ``+-``."""

from . import articles, comments, lists, publishing, system


def register(app):
    for module in (articles, comments, lists, publishing, system):
        app.register_blueprint(module.blueprint)
