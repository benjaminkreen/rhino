"""Errors that are reported to the client, always as a plain-text message."""

import logging

from botocore.exceptions import BotoCoreError, ClientError
from flask import Response
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.exceptions import HTTPException

log = logging.getLogger(__name__)


class RestError(Exception):
    """A request that can't be fulfilled, with the message and status to send back."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


class NotFound(RestError):
    def __init__(self, message):
        super().__init__(message, 404)


def _text(message, status):
    return Response(message.strip() + "\n", status, mimetype="text/plain")


def register(app):
    @app.errorhandler(RestError)
    def rest_error(e):
        return _text(e.message, e.status)

    @app.errorhandler(HTTPException)
    def http_error(e):
        if e.code is None or e.code < 400:
            return e
        response = _text(e.description or e.name, e.code)
        for name, value in e.get_headers():
            if name.lower() != "content-type":
                response.headers[name] = value
        return response

    @app.errorhandler(IntegrityError)
    def conflict(e):
        log.warning("Rejected by a database constraint: %s", e.orig)
        return _text("The change conflicts with existing data", 409)

    @app.errorhandler(OperationalError)
    def database_error(e):
        log.error("Database failure", exc_info=e)
        if "locked" in str(e.orig):
            return _text("The database is busy", 503)
        return _text("Internal server error", 500)

    @app.errorhandler(BotoCoreError)
    @app.errorhandler(ClientError)
    def storage_error(e):
        log.error("Object storage failure", exc_info=e)
        return _text("The object storage service could not complete the request", 502)

    @app.errorhandler(Exception)
    def unexpected(e):
        log.error("Unhandled error", exc_info=e)
        return _text("Internal server error", 500)
