import tempfile
import zipfile

from flask import Blueprint, Response, request, send_file

from .. import rhino, views
from ..doi import Doi
from ..errors import NotFound, RestError
from ..http import cacheable, date_param, has_param, json_response, not_modified, param
from ..models import ArticleIngestion, utcnow
from ..services import articles, lists, taxonomy
from ..services.ingestion import ingest
from ..xml.article import parse_manuscript
from ..xml.authors import parse_authors
from ..xml.manifest import FILE_TYPES
from .lists import render_lists

blueprint = Blueprint("articles", __name__)

_INGESTION = "/articles/<doi:doi>/ingestions/<int:number>"


@blueprint.post("/articles")
def post_article():
    upload = request.files.get("archive")
    if upload is None:
        raise RestError("Required file 'archive' is not present")
    r = rhino()
    ingestion = ingest(r.db.session, r.storage, r.config, upload.stream, param("bucket"))
    return json_response(_ingestion_view(ingestion), 201)


@blueprint.get("/articles")
def find_articles():
    if has_param("published"):
        column = ArticleIngestion.publication_date
    elif has_param("revised"):
        column = ArticleIngestion.revision_date
    else:
        raise RestError("Either the 'published' or the 'revised' parameter is required")
    revisions = articles.find_revisions_dated(
        rhino().db.session,
        column,
        date_param("fromDate"),
        date_param("toDate"),
        param("bucketName"),
    )
    return json_response([views.revision(r) for r in revisions])


@blueprint.get("/articles/page/<int(signed=True):page>")
def list_articles(page):
    order = param("orderBy", str.lower, "newest")
    if order not in ("newest", "oldest"):
        raise RestError("orderBy must be 'newest' or 'oldest'")
    dois = articles.list_dois(
        rhino().db.session,
        page,
        param("pageSize", int, 100),
        oldest_first=order == "oldest",
        since=articles.parse_since(param("since"), utcnow()),
    )
    return json_response(dois)


@blueprint.get("/articles/<doi:doi>")
def get_article(doi):
    session = rhino().db.session
    if has_param("lists"):
        article = articles.read_article(session, doi)
        return render_lists(lists.find_lists(session, article=article))
    # An unknown article is described as one with no ingestions, rather than not found.
    article = articles.get_article(session, doi)
    return json_response(views.overview(doi, article.ingestions if article else []))


# Ingestions


def _ingestion_view(ingestion):
    r = rhino()
    manuscript = parse_manuscript(
        articles.read_manuscript(r.storage, ingestion),
        r.config.revision_date_meta_name,
        r.config.publication_stage_meta_name,
    )
    return views.ingestion(ingestion, manuscript, articles.manuscript_file(ingestion).bucket_name)


@blueprint.get(_INGESTION)
def get_ingestion(doi, number):
    ingestion = articles.read_ingestion(rhino().db.session, doi, number)
    return cacheable(ingestion.last_modified, lambda: _ingestion_view(ingestion))


@blueprint.post(_INGESTION)
def set_preprint_doi(doi, number):
    session = rhino().db.write_session
    ingestion = articles.read_ingestion(session, doi, number)
    ingestion.preprint_doi = Doi(param("preprintDoi", required=True)).name
    session.commit()
    return json_response(_ingestion_view(ingestion))


@blueprint.delete(_INGESTION)
def clear_preprint_doi(doi, number):
    session = rhino().db.write_session
    articles.read_ingestion(session, doi, number).preprint_doi = None
    session.commit()
    return Response(status=200)


@blueprint.get(_INGESTION + "/items")
def get_items(doi, number):
    ingestion = articles.read_ingestion(rhino().db.session, doi, number)
    return cacheable(ingestion.last_modified, lambda: views.items(ingestion))


@blueprint.get(_INGESTION + "/authors")
def get_authors(doi, number):
    r = rhino()
    ingestion = articles.read_ingestion(r.db.session, doi, number)
    return cacheable(
        ingestion.last_modified,
        lambda: parse_authors(articles.read_manuscript(r.storage, ingestion)),
    )


@blueprint.get(_INGESTION + "/ingestible")
def get_ingestible(doi, number):
    """Rebuild the zip archive that the ingestion was made from."""
    r = rhino()
    ingestion = articles.read_ingestion(r.db.session, doi, number)
    buffer = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024)
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        for file in ingestion.files:
            stored = r.storage.get(articles.file_ref(file))
            with archive.open(file.ingested_file_name, "w", force_zip64=True) as entry:
                for chunk in stored.chunks():
                    entry.write(chunk)
    buffer.seek(0)
    name = doi.name.rstrip("/").rsplit("/", 1)[-1] + ".zip"
    return send_file(buffer, "application/zip", as_attachment=True, download_name=name)


@blueprint.get(_INGESTION + "/items/<doi:item_doi>/files/<file_type>")
def get_file(doi, number, item_doi, file_type):
    if file_type not in FILE_TYPES:
        raise NotFound(f"Unrecognized type: {file_type}")
    if not has_param("download"):
        raise NotFound("File metadata not supported (URL reserved)")
    r = rhino()
    file = articles.read_item_file(r.db.session, doi, number, item_doi, file_type)
    return serve_object(r.storage.get(articles.file_ref(file)))


def serve_object(stored):
    if not_modified(stored.last_modified):
        stored.close()
        return Response(status=304)
    if request.method == "HEAD":
        stored.close()
        response = Response()
    else:
        response = Response(stored.chunks(), direct_passthrough=True)
    response.content_length = stored.size
    response.last_modified = stored.last_modified
    response.headers["Content-Type"] = stored.content_type
    if stored.content_disposition:
        response.headers["Content-Disposition"] = stored.content_disposition
    # The content is whatever was in the archive, so don't let a browser guess at its type.
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# Revisions


@blueprint.get("/articles/<doi:doi>/revisions")
def get_revisions(doi):
    session = rhino().db.session
    articles.read_article(session, doi)
    return json_response([views.revision(r) for r in articles.list_revisions(session, doi)])


@blueprint.post("/articles/<doi:doi>/revisions")
def post_revision(doi):
    r = rhino()
    session = r.db.write_session
    ingestion_number = param("ingestion", int, required=True)
    number = param("revision", int)
    if number is None:
        revision = articles.create_revision(session, r.storage, doi, ingestion_number)
    else:
        revision = articles.write_revision(session, r.storage, doi, number, ingestion_number)
    session.commit()
    return json_response(views.revision(revision), 201)


@blueprint.get("/articles/<doi:doi>/revisions/<int:number>")
def get_revision(doi, number):
    revision = articles.read_revision(rhino().db.session, doi, number)
    return cacheable(revision.created, lambda: views.revision(revision))


@blueprint.delete("/articles/<doi:doi>/revisions/<int:number>")
def delete_revision(doi, number):
    r = rhino()
    session = r.db.write_session
    articles.delete_revision(session, r.storage, doi, number)
    session.commit()
    return Response(status=200)


# Relationships and categories


@blueprint.get("/articles/<doi:doi>/relationships")
def get_relationships(doi):
    session = rhino().db.session
    article = articles.read_article(session, doi)
    return json_response(
        [views.relationship(session, *r) for r in articles.list_relationships(session, article)]
    )


@blueprint.get("/articles/<doi:doi>/categories")
def get_categories(doi):
    r = rhino()
    article = articles.read_article(r.db.session, doi)
    if has_param("raw"):
        _, terms = taxonomy.raw_terms(r.db.session, r.storage, r.config, article)
        return json_response(taxonomy.clean_terms(terms))
    if has_param("rawCategoriesAndText"):
        text, terms = taxonomy.raw_terms(r.db.session, r.storage, r.config, article)
        return Response(taxonomy.terms_and_text_html(text, terms), mimetype="text/html")
    assignments = taxonomy.assignments_of(r.db.session, article)
    return json_response([views.category_assignment(a) for a in assignments])


@blueprint.post("/articles/<doi:doi>/categories")
def post_categories(doi):
    r = rhino()
    session = r.db.session if not has_param("flag") else r.db.write_session
    article = articles.read_article(session, doi)
    if not has_param("flag"):
        taxonomy.populate_categories(session, r.storage, r.config, article)
        session.commit()
        assignments = taxonomy.assignments_of(session, article)
        return json_response([views.category_assignment(a) for a in assignments])

    change = {"add": taxonomy.add_flag, "remove": taxonomy.remove_flag}.get(param("flag"))
    if change is None:
        raise RestError("action must be 'add' or 'remove'")
    user_id = param("userId", int)
    term = param("categoryTerm", required=True)
    for category in taxonomy.categories_with_term(session, article, term):
        change(session, article, category, user_id)
    session.commit()
    return json_response({})


@blueprint.get("/categoryFlags")
def get_category_flags():
    flags = taxonomy.flags_created_between(
        rhino().db.session, date_param("fromDate"), date_param("toDate")
    )
    return json_response([views.category_flag(f) for f in flags])
