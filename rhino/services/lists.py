"""Named, ordered lists of articles, each identified by a type, a journal and a key."""

import json
import re

from sqlalchemy import select

from ..doi import Doi
from ..errors import NotFound, RestError
from ..models import ArticleList, ArticleListEntry, Journal
from . import articles
from .publishing import get_journal

_IDENTITY_PART = re.compile(r"[^\s/]+")


def find_lists(session, list_type=None, journal_key=None, article=None):
    query = select(ArticleList).join(ArticleList.journal).order_by(ArticleList.id)
    if list_type is not None:
        query = query.where(ArticleList.list_type == list_type)
    if journal_key is not None:
        query = query.where(Journal.journal_key == journal_key)
    if article is not None:
        query = query.where(ArticleList.entries.any(ArticleListEntry.article_id == article.id))
    return session.scalars(query).all()


def _get(session, list_type, journal_key, key):
    return session.scalar(
        select(ArticleList)
        .join(ArticleList.journal)
        .where(
            ArticleList.list_type == list_type,
            Journal.journal_key == journal_key,
            ArticleList.list_key == key,
        )
    )


def read_list(session, list_type, journal_key, key):
    found = _get(session, list_type, journal_key, key)
    if found is None:
        raise NotFound(f"List does not exist: {list_type}/{journal_key}/{key}")
    return found


def create_list(session, list_type, journal_key, key, title, article_dois):
    if not (list_type and journal_key and key):
        raise RestError("type, journal, and key are required")
    for part in (list_type, journal_key, key):
        if not _IDENTITY_PART.fullmatch(part):
            raise RestError(f"type, journal, and key must not contain spaces or slashes: '{part}'")
    if title is None:
        raise RestError("title required")
    if article_dois is None:
        raise RestError("articleDois required")
    if _get(session, list_type, journal_key, key) is not None:
        raise RestError(f"List already exists: {list_type}/{journal_key}/{key}")
    journal = get_journal(session, journal_key)
    if journal is None:
        raise RestError(f"Journal not found: {journal_key}")
    found = _read_articles(session, article_dois)
    created = ArticleList(list_type=list_type, journal=journal, list_key=key, display_name=title)
    session.add(created)
    _set_articles(created, found)
    return created


def update_list(session, article_list, title=None, article_dois=None):
    if article_dois is not None:
        _set_articles(article_list, _read_articles(session, article_dois))
    if title is not None:
        article_list.display_name = title


def _read_articles(session, dois):
    found, missing = articles.read_articles(session, [Doi(d) for d in dois])
    if missing:
        raise NotFound(f"Articles not found with DOIs: {json.dumps(missing)}")
    return found


def _set_articles(article_list, found):
    # Keep the entries of articles that stay, since their primary keys would clash.
    current = {e.article_id: e for e in article_list.entries}
    article_list.entries = [
        current.get(a.id) or ArticleListEntry(article=a, sort_order=0) for a in found
    ]
    for position, entry in enumerate(article_list.entries):
        entry.sort_order = position
