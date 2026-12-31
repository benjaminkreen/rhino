"""Database engine and session handling."""

from flask import g
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from .models import Base

_IMMEDIATE = "sqlite_begin_immediate"


def begin_write(session):
    """Start a new transaction that holds SQLite's single write lock from the outset.

    Nothing that is read in it can then be changed by another request before it commits. Other
    writers have to wait, so call this after any slow work, such as uploads.
    """
    session.rollback()
    session.connection(execution_options={_IMMEDIATE: True})


class Database:
    def __init__(self, url):
        in_memory = url in ("sqlite://", "sqlite:///:memory:")
        options = (
            {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}}
            if in_memory
            else {"connect_args": {"timeout": 30}}
        )
        self.engine = create_engine(url, **options)

        @event.listens_for(self.engine, "connect")
        def configure(connection, _record):
            # Begin transactions below, because the driver would only do so at the first write.
            connection.isolation_level = None
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON")  # SQLite ignores foreign keys by default
            cursor.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer
            cursor.close()

        @event.listens_for(self.engine, "begin")
        def begin(connection):
            immediate = connection.get_execution_options().get(_IMMEDIATE)
            connection.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")

    def create_schema(self):
        Base.metadata.create_all(self.engine)

    @property
    def session(self) -> Session:
        """The session of the current request. It is discarded unless explicitly committed."""
        if "db_session" not in g:
            g.db_session = Session(self.engine)
        return g.db_session

    @property
    def write_session(self) -> Session:
        """The session of the current request, ready for changes that depend on what it reads."""
        begin_write(self.session)
        return self.session

    def close_session(self):
        session = g.pop("db_session", None)
        if session is not None:
            session.close()
