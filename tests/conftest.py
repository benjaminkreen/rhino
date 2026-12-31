import boto3
import pytest
from helpers import Api
from moto import mock_aws

from rhino import create_app
from rhino.models import Journal

CONFIG = {
    "contentRepo": {
        "corpus": {"bucket": "corpus", "secondaryBuckets": ["preprints"]},
        "editorial": {"bucket": "editorial"},
    },
    "manuscriptCustomMeta": {
        "revisionDate": "Publication Update",
        "publicationStage": "PLOS Publication Stage",
    },
    "taxonomy": {
        "server": "http://taxonomy.test/",
        "thesaurus": "plosthes",
        "categoryBlacklist": ["/Earth sciences/Geography"],
    },
}


@pytest.fixture
def s3(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        yield boto3.client("s3", region_name="us-east-1")


@pytest.fixture
def app(s3, tmp_path, monkeypatch):
    monkeypatch.delenv("RHINO_DATABASE_URL", raising=False)
    app = create_app({**CONFIG, "databaseUrl": f"sqlite:///{tmp_path}/rhino.db"})
    app.testing = True
    with app.app_context():
        rhino = app.extensions["rhino"]
        rhino.db.create_schema()
        rhino.storage.create_buckets()
        rhino.db.session.add_all(
            [
                Journal(journal_key="PLoSONE", title="PLOS ONE", eissn="1932-6203"),
                Journal(journal_key="PLoSBiology", title="PLOS Biology", eissn="1545-7885"),
                Journal(journal_key="ApertaRxiv", title="Aperta Rxiv", eissn="1111-1111"),
            ]
        )
        rhino.db.session.commit()
    yield app
    rhino.db.engine.dispose()


@pytest.fixture
def api(app):
    return Api(app.test_client())


@pytest.fixture
def query(app):
    """Run a function on a database session, for checking or arranging stored state."""

    def run(function):
        with app.app_context():
            session = app.extensions["rhino"].db.session
            result = function(session)
            session.commit()
            return result

    return run
