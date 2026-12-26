"""Alembic environment. The app runs migrations at startup (app/db.py: run_migrations).

To make a new migration on the PC after changing app/models.py:
    alembic revision --autogenerate -m "what changed"
"""

from alembic import context
from sqlalchemy import create_engine

from app import models  # noqa: F401  (registers the tables)
from app.config import settings
from app.db import Base

target_metadata = Base.metadata


def run() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:
        _migrate(connection)
        return
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        _migrate(conn)


def _migrate(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,  # lets SQLite change tables too
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


run()
