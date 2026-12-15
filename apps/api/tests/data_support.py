"""Choose the database the test suite runs on: SQLite by default, or Postgres.

Every test gets an empty database of its own through `make_test_engine()`:

    - Default: a new SQLite file in the test's temporary folder.
    - With `DATABASE_URL` set to a Postgres address before pytest starts,
      e.g. `postgresql+psycopg://drc:drc@localhost:5433/drc_test`: that
      database, migrated once and emptied before each test. Use a database
      kept for tests only, because every table in it is emptied.

`postgres_server_url()` and `scratch_database()` serve the tests that need a
real Postgres whatever the suite runs on (migrations up and down); they skip
when no server answers.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine, make_url
from sqlmodel import SQLModel, create_engine

import db

# Read once, at import: some fixtures change DATABASE_URL for the code under test.
_URL = os.environ.get("DATABASE_URL", "")
POSTGRES_URL: str | None = _URL if _URL.startswith("postgresql") else None

# Where docker-compose.yml puts Postgres; used when the suite runs on SQLite.
_COMPOSE_URL = "postgresql+psycopg://drc:drc@localhost:5433/drc"

_postgres_engine: Engine | None = None


def on_postgres() -> bool:
    """Return whether this test run uses Postgres instead of SQLite."""
    return POSTGRES_URL is not None


def database_url_for(tmp_path: Path) -> str:
    """Return the address of the database a test should use.

    Args:
        tmp_path: The test's temporary folder, for the SQLite file.

    Returns:
        The Postgres address the run was started with, else a SQLite address
        such as "sqlite:////tmp/.../test.db".
    """
    return POSTGRES_URL or f"sqlite:///{tmp_path / 'test.db'}"


def make_test_engine(tmp_path: Path) -> Engine:
    """Return an engine on an empty database for one test.

    The caller still calls `db.set_engine(engine)` and `db.init_db()`.

    Args:
        tmp_path: The test's temporary folder, for the SQLite file.

    Returns:
        A SQLite engine on a new file, or the shared Postgres engine with
        every table emptied.
    """
    if POSTGRES_URL is None:
        engine = create_engine(
            database_url_for(tmp_path), connect_args={"check_same_thread": False}
        )
        event.listen(engine, "connect", db._sqlite_pragmas)
        return engine
    return _empty_postgres()


def _empty_postgres() -> Engine:
    global _postgres_engine
    import index.models  # noqa: F401  (registers the tables)

    if _postgres_engine is None:
        _postgres_engine = create_engine(
            POSTGRES_URL, pool_pre_ping=True, connect_args=db.postgres_connect_args()
        )
        db.set_engine(_postgres_engine)
        db.init_db()  # migrate once; later calls in the same run are no-ops
    engine = _postgres_engine
    engine.dispose()  # connections a finished test left in the pool
    tables = ", ".join(f'"{t.name}"' for t in SQLModel.metadata.sorted_tables)
    with engine.begin() as connection:
        # Fail fast, instead of hanging, if an earlier test left a transaction open.
        connection.execute(text("SET LOCAL lock_timeout = '10s'"))
        connection.execute(text(f"TRUNCATE {tables} CASCADE"))
    return engine


def postgres_server_url() -> str:
    """Return a Postgres address to run migration tests against, or skip.

    Uses the run's own `DATABASE_URL` when it is Postgres, else
    `TEST_POSTGRES_URL`, else the docker-compose database on port 5433.

    Returns:
        A Postgres address whose server answered.
    """
    url = POSTGRES_URL or os.environ.get("TEST_POSTGRES_URL") or _COMPOSE_URL
    engine = create_engine(url, connect_args={"connect_timeout": 2})
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - any failure to connect means "no Postgres here"
        pytest.skip("Postgres is not reachable; start it with `docker compose up -d`.")
    finally:
        engine.dispose()
    return url


@contextmanager
def scratch_database() -> Iterator[str]:
    """Create an empty Postgres database for one test and drop it afterwards.

    Yields:
        The address of the new database, e.g. ".../drc_scratch_3f2a9c1b".
    """
    server = make_url(postgres_server_url())
    name = f"drc_scratch_{uuid.uuid4().hex[:8]}"
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield server.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
