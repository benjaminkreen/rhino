"""Administrative commands, run as ``flask --app rhino <command>``."""

import click
from sqlalchemy.exc import IntegrityError

from . import rhino
from .models import Journal


def register(app):
    @app.cli.command("init-db")
    def init_db():
        """Create any database tables that don't exist."""
        rhino().db.create_schema()
        click.echo("Database is ready.")

    @app.cli.command("init-storage")
    def init_storage():
        """Create any configured buckets that don't exist."""
        for bucket in rhino().storage.create_buckets():
            click.echo(f"Created bucket {bucket}")
        click.echo("Object storage is ready.")

    @app.cli.command("add-journal")
    @click.argument("key")
    @click.argument("title")
    @click.argument("eissn")
    def add_journal(key, title, eissn):
        """Add a journal. Articles are matched to journals by their electronic ISSN."""
        session = rhino().db.session
        session.add(Journal(journal_key=key, title=title, eissn=eissn))
        try:
            session.commit()
        except IntegrityError:
            raise click.ClickException("A journal with that key or eISSN already exists.") from None
        click.echo(f"Added journal {key}.")
