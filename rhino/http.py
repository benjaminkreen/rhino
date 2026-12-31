"""Helpers shared by the HTTP handlers."""

import datetime as dt
import json

from flask import Response, request
from werkzeug.exceptions import BadRequest
from werkzeug.http import http_date
from werkzeug.routing import BaseConverter

from . import rhino
from .doi import InvalidEscapedDoi, escape, unescape
from .errors import RestError


class DoiConverter(BaseConverter):
    """A path segment holding an escaped DOI, such as ``10.1371++journal.pone.0000000``."""

    def to_python(self, value):
        try:
            return unescape(value)
        except InvalidEscapedDoi as e:
            raise BadRequest(str(e)) from e

    def to_url(self, value):
        return escape(str(value))


def to_json(value):
    """Prepare a value for JSON: drop null fields, and format dates and times."""
    if isinstance(value, dict):
        return {str(k): to_json(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(dt.UTC).replace(tzinfo=None)
        return value.isoformat(timespec="milliseconds") + "Z"
    if isinstance(value, dt.date):
        return value.isoformat()
    return value


def json_response(value, status=200):
    text = json.dumps(
        to_json(value),
        ensure_ascii=False,
        indent=2 if rhino().config.pretty_print_json else None,
    )
    return Response(text, status, content_type="application/json;charset=UTF-8")


def cacheable(last_modified, build):
    """Serve JSON with a Last-Modified header, or 304 if the client's copy is current.

    ``build`` is only called if the body is needed.
    """
    if not_modified(last_modified):
        return Response(status=304)
    response = json_response(build())
    response.headers["Last-Modified"] = http_date(last_modified)
    return response


def not_modified(last_modified):
    if last_modified.tzinfo is None:
        last_modified = last_modified.replace(tzinfo=dt.UTC)
    since = request.if_modified_since
    return since is not None and since >= last_modified.replace(microsecond=0)


def read_json_object():
    data = request.get_data()
    if not data.strip():
        raise RestError("Request body must contain JSON")
    try:
        body = json.loads(data)
    except ValueError:
        raise RestError("Request body contains invalid JSON") from None
    if not isinstance(body, dict):
        raise RestError("Request body must be a JSON object")
    return body


def text_field(body, name):
    """A string field of a JSON body. Numbers and booleans are accepted in their text form."""
    value = body.get(name)
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    raise RestError(f"'{name}' must be a string")


def text_list_field(body, name):
    value = body.get(name)
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise RestError(f"'{name}' must be a list of strings")
    return value


def param(name, convert=str, default=None, required=False):
    """A query-string or form parameter."""
    raw = request.values.get(name)
    if raw is None or raw == "":
        if required:
            raise RestError(f"Required parameter '{name}' is not present")
        return default
    try:
        return convert(raw)
    except ValueError:
        raise RestError(f"Invalid value for parameter '{name}': {raw}") from None


def has_param(name):
    return name in request.values


def date_param(name):
    return param(name, dt.date.fromisoformat, required=True)
