"""The JSON representation of each kind of resource. Null fields are dropped on output."""

import datetime as dt

from .services import articles, publishing


def journal(j):
    return {"journalKey": j.journal_key, "title": j.title, "eIssn": j.eissn}


def volume(v):
    return {"doi": v.doi, "displayName": v.display_name, "journalKey": v.journal.journal_key}


def issue(session, i):
    view = {"doi": i.doi, "displayName": i.display_name, "parentVolume": volume(i.volume)}
    if i.image_article is not None:
        view["imageArticle"] = {
            "doi": i.image_article.doi,
            "figureImageDoi": publishing.image_figure_doi(session, i),
        }
    return view


def revision(r):
    ingestion = r.ingestion
    return {
        "doi": ingestion.article.doi,
        "revisionNumber": r.revision_number,
        "ingestion": {
            "journal": journal(ingestion.journal),
            "ingestionNumber": ingestion.ingestion_number,
            "title": ingestion.title,
            "publicationDate": ingestion.publication_date,
            "revisionDate": ingestion.revision_date,
            "publicationStage": ingestion.publication_stage,
            "articleType": ingestion.article_type,
        },
    }


def latest_revision(session, article):
    """The latest revision, or just the DOI of an article that has none."""
    latest = articles.get_latest_revision(session, article)
    return revision(latest) if latest else {"doi": article.doi}


def overview(doi, ingestions):
    revisions = sorted(
        (r.revision_number, i.ingestion_number) for i in ingestions for r in i.revisions
    )
    return {
        "doi": doi.name,
        "ingestions": {
            i.ingestion_number: [r.revision_number for r in i.revisions] for i in ingestions
        },
        "revisions": dict(revisions),
    }


def ingestion(i, manuscript, bucket):
    view = {
        "doi": i.article.doi,
        "ingestionNumber": i.ingestion_number,
        "journal": journal(i.journal),
        "bucketName": bucket,
        "preprintDoi": i.preprint_doi or None,
        "strikingImage": item(i.striking_image) if i.striking_image else None,
    }
    metadata = {
        **manuscript.fields,
        "relatedArticles": [
            {"type": r.type, "specificUse": r.specific_use, "articleId": {"doi": r.doi.name}}
            for r in manuscript.related_articles
        ],
        "editors": manuscript.editors,
        "revisionDate": manuscript.revision_date,
        "publicationStage": manuscript.publication_stage,
    }
    return {
        **metadata,
        **view,
        "assetsLinkedFromManuscript": [
            {"doi": a.doi, "title": a.title, "description": a.description}
            for a in manuscript.assets
        ],
    }


def _file(f):
    return {
        "bucketName": f.bucket_name,
        "crepoKey": f.crepo_key,
        "crepoUuid": f.crepo_uuid,
        "size": f.file_size,
    }


def item(i):
    return {
        "doi": i.doi,
        "itemType": i.item_type,
        "files": {f.file_type: _file(f) for f in i.files},
    }


def items(ingestion):
    return {
        "items": {i.doi: item(i) for i in ingestion.items},
        "ancillary": [_file(f) for f in ingestion.files if f.item_id is None],
    }


def relationship(session, article, relationship_type, specific_use):
    view = {"doi": article.doi, "type": relationship_type, "specificUse": specific_use}
    latest = articles.get_latest_revision(session, article)
    if latest is not None:
        view |= {
            "title": latest.ingestion.title,
            "journal": journal(latest.ingestion.journal),
            "revisionNumber": latest.revision_number,
            "publicationDate": latest.ingestion.publication_date,
        }
    return view


def article_list(session, article_list, with_articles=True):
    view = {
        "type": article_list.list_type,
        "journalKey": article_list.journal.journal_key,
        "key": article_list.list_key,
        "title": article_list.display_name,
    }
    if with_articles:
        view["articles"] = [latest_revision(session, a) for a in article_list.articles]
    return view


def category_assignment(assignment):
    return {"path": assignment.category.path, "weight": assignment.weight}


def _article_entity(article):
    return {"articleId": article.id, "doi": article.doi, "created": article.created}


def category_flag(flag):
    category = flag.category
    return {
        "flagId": flag.id,
        "category": {
            "categoryId": category.id,
            "path": category.path,
            "created": category.created,
            "lastModified": category.last_modified,
        },
        "article": _article_entity(flag.article),
        "userProfileId": flag.user_profile_id,
        "created": flag.created,
    }


# Comments


def _creator(user_id):
    return None if user_id is None else {"userId": str(user_id)}


def _competing_interests(comment, policy_start):
    body = comment.competing_interest_body or None
    prompted = body is not None or comment.created > dt.datetime.combine(policy_start, dt.time())
    return {
        "creatorWasPrompted": prompted,
        "hasCompetingInterests": body is not None,
        "body": body,
    }


def comment(c, policy_start):
    """A comment on its own, without its replies."""
    return {
        "commentId": c.id,
        "article": _article_entity(c.article),
        "parent": comment(c.parent, policy_start) if c.parent else None,
        "commentUri": c.uri,
        "title": c.title or "",
        "body": c.body or "",
        "highlightedText": c.highlighted_text or "",
        "created": c.created,
        "lastModified": c.last_modified,
        "isRemoved": c.is_removed,
        "authorEmailAddress": c.author_email_address or "",
        "authorName": c.author_name or "",
        "creator": _creator(c.user_profile_id),
        "competingInterestStatement": _competing_interests(c, policy_start),
    }


def comment_tree(root, all_comments, policy_start):
    """A comment with its replies. ``all_comments`` are those on its article."""
    children = {}
    for c in all_comments:
        children.setdefault(c.parent_id, []).append(c)

    def build(c):
        replies = [
            build(reply)
            for reply in sorted(children.get(c.id, ()), key=lambda r: (r.created, r.id))
        ]
        return {
            **comment(c, policy_start),
            "parentArticle": {"doi": c.article.doi},
            "replyTreeSize": len(replies) + sum(r["replyTreeSize"] for r in replies),
            "mostRecentActivity": max(
                (r["mostRecentActivity"] for r in replies), default=c.created
            ),
            "replies": replies,
        }

    return build(root)


def comment_flag(flag, reason_name, policy_start):
    return {
        "commentFlagId": flag.id,
        "body": flag.body,
        "reason": reason_name,
        "created": flag.created,
        "lastModified": flag.last_modified,
        "creator": _creator(flag.user_profile_id),
        "flaggedComment": comment(flag.comment, policy_start),
    }
