"Rhino" is the nickname for the back-end service component in the Ambra stack.
(The Ambra stack's "Rhino" has no connection with the [JavaScript engine of the
same name](https://developer.mozilla.org/en-US/docs/Mozilla/Projects/Rhino).)

Rhino is a loosely RESTful service that exposes a JSON-based API. Articles are
ingested into it by HTTP requests. Then, it serves both the article content and
metadata to other services such as [Wombat](https://github.com/PLOS/wombat).

It is a Flask application. Metadata is in SQLite, by way of SQLAlchemy. Article
files are in any S3-compatible object storage. XML is read with Saxon
([saxonche](https://pypi.org/project/saxonche/)).

## Running

You need Python 3.12 or later, and an S3-compatible server or an AWS account.

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -e '.[server,test]'
```

```bash
cp rhino.example.yaml rhino.yaml
```

Edit `rhino.yaml`, which documents each setting. Give the storage credentials in
the usual AWS ways, such as `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. Then
create the tables and buckets, and add a journal for articles to belong to:

```bash
.venv/bin/flask --app rhino init-db
```

```bash
.venv/bin/flask --app rhino init-storage
```

```bash
.venv/bin/flask --app rhino add-journal PLoSONE "PLOS ONE" 1932-6203
```

```bash
.venv/bin/gunicorn --workers 2 --threads 4 --timeout 120 'rhino:create_app()'
```

**The API has no authentication**, so keep it on a private network. SQLite allows
one write at a time and needs a local disk, so run it on one machine only.

## Using the API

`GET /` lists every route. In a path, write a DOI with `/` as `++`, and `+` as `+-`.

Ingest an article package, publish the ingestion as a revision, and read it back:

```bash
curl -F archive=@article.zip http://localhost:8000/articles
```

```bash
curl -X POST 'http://localhost:8000/articles/10.1371++journal.pone.0170224/revisions?ingestion=1'
```

```bash
curl http://localhost:8000/articles/10.1371++journal.pone.0170224/ingestions/1
```

A package is a zip archive with a `manifest.xml` that describes its other files,
in the format that `docs/manifest.dtd` defines. There is an example in
`tests/fixtures/packages`.

## Code

| Path | Contents |
| --- | --- |
| `rhino/api` | Routes |
| `rhino/services` | Operations on articles, journals, lists, comments and subjects |
| `rhino/xml` | Parsing of manuscripts and manifests |
| `rhino/views.py` | JSON output |
| `rhino/models.py` | Database tables |
| `rhino/storage.py` | Object storage |

Saxon crashes the process if several threads use it, so all of its work is done
on one thread. Code that touches XML nodes must be in an `@on_saxon_thread` function.

## Testing

The tests need no outside services. They use a temporary SQLite database, and
[moto](https://docs.getmoto.org) in place of S3.

```bash
.venv/bin/pytest
```
