"""Reader comments on articles, and flags raised against them."""

import datetime as dt
import re
import uuid

from sqlalchemy import func, select

from ..doi import Doi
from ..errors import NotFound, RestError
from ..models import Article, ArticleIngestion, Comment, CommentFlag, Journal

# Reason codes as submitted and stored, with the names that the API reports them under.
FLAG_REASONS = {
    "spam": "SPAM",
    "offensive": "OFFENSIVE",
    "inappropriate": "INAPPROPRIATE",
    "Create Correction": "CORRECTION",
    "other": "OTHER",
}
_DOI_PREFIX = re.compile(r"\d+\.\d+/")


def get_comment(session, doi):
    return session.scalar(select(Comment).where(Comment.uri == doi.name))


def read_comment(session, doi, article=None):
    comment = get_comment(session, doi)
    if comment is None or (article is not None and comment.article_id != article.id):
        raise NotFound(f"comment not found with URI: {doi}")
    return comment


def comments_on(session, article):
    return session.scalars(
        select(Comment)
        .where(Comment.article_id == article.id)
        .order_by(Comment.created, Comment.id)
    ).all()


def count_comments(session, article):
    def count(*conditions):
        return session.scalar(
            select(func.count())
            .select_from(Comment)
            .where(Comment.article_id == article.id, *conditions)
        )

    return {
        "all": count(~Comment.is_removed),
        "root": count(~Comment.is_removed, Comment.parent_id.is_(None)),
        "removed": count(Comment.is_removed),
    }


def comments_created_on(session, date):
    start = dt.datetime.combine(date, dt.time())
    return session.scalars(
        select(Comment)
        .where(Comment.created >= start, Comment.created < start + dt.timedelta(days=1))
        .order_by(Comment.created, Comment.id)
    ).all()


def recent_comments(session, journal, limit=None):
    query = (
        select(Comment)
        .where(_published_in(journal))
        .order_by(Comment.created.desc(), Comment.id.desc())
    )
    return session.scalars(query if limit is None else query.limit(limit)).all()


def flagged_comments(session):
    return session.scalars(
        select(Comment).where(Comment.id.in_(select(CommentFlag.comment_id))).order_by(Comment.id)
    ).all()


def _published_in(journal):
    return Comment.article_id.in_(
        select(Article.id)
        .join(Article.ingestions)
        .join(ArticleIngestion.journal)
        .where(Journal.id == journal.id)
    )


def create_comment(session, article, fields, parent_uri=None):
    parent = None
    if parent_uri is not None:
        parent = get_comment(session, Doi(parent_uri))
        if parent is None:
            raise RestError(f"Parent comment not found: {parent_uri}")
        if parent.article_id != article.id:
            raise RestError(
                f"Parent comment ({parent.uri}) not from declared article ({article.doi})."
            )
    prefix = _DOI_PREFIX.match(article.doi)
    if prefix is None:
        raise RestError(f"DOI does not have an expected prefix: {article.doi}")
    comment = Comment(
        article=article,
        parent=parent,
        uri=f"{prefix[0]}annotation/{uuid.uuid4()}",
        **{"title": "", "body": "", "is_removed": False, **fields},
    )
    session.add(comment)
    return comment


def delete_comment(session, comment):
    has_replies = session.scalar(
        select(func.count()).select_from(Comment).where(Comment.parent_id == comment.id)
    )
    if has_replies:
        raise RestError("Comment has replies and cannot be deleted until they have been deleted.")
    for flag in flags_on(session, comment):
        session.delete(flag)
    session.flush()
    session.delete(comment)


def flags_on(session, comment):
    return session.scalars(
        select(CommentFlag).where(CommentFlag.comment_id == comment.id).order_by(CommentFlag.id)
    ).all()


def list_flags(session, journal=None):
    query = select(CommentFlag).order_by(CommentFlag.id)
    if journal is not None:
        query = query.join(CommentFlag.comment).where(_published_in(journal))
    return session.scalars(query).all()


def read_flag(session, comment, flag_id):
    flag = session.get(CommentFlag, flag_id)
    if flag is None or flag.comment_id != comment.id:
        raise NotFound(f"Comment flag not found at the provided ID: {flag_id}")
    return flag


def create_flag(session, comment, user_id, reason_code, body):
    flag = CommentFlag(
        comment=comment,
        user_profile_id=user_id,
        reason=reason_code if reason_code in FLAG_REASONS else "other",
        body=body,
    )
    session.add(flag)
    return flag
