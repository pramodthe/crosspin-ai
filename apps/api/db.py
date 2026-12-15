"""Database engine, sessions and bringing the schema up to date.

One database holds everything: Postgres (with pgvector) in production,
SQLite for tests and the no-setup quick start. `DATABASE_URL` chooses.

`init_db()` runs at start-up. On Postgres it applies the Alembic migrations
in `migrations/`; on SQLite it creates the tables straight from the models.
Routers get a session through the `get_session` dependency; code outside a
request uses `session_scope()`.

Usage:

    init_db()                          # once, at start-up
    with session_scope() as session:   # outside a request
        session.add(project)
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Connection, Engine
from sqlmodel import Session, SQLModel, create_engine

from config import API_DIR, get_settings

log = logging.getLogger("drc.db")

_engine: Engine | None = None

# Any fixed number: API instances starting together take this Postgres
# advisory lock in turn, so only one of them runs the migrations.
_MIGRATION_LOCK = 4_203_117

# The Postgres-only parts of the schema, for a database that was created
# before migrations existed (see `_adopt`). The first migration holds the
# same statements for a new database.
_POSTGRES_ONLY_INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_knowledgechunk_embedding_hnsw "
    "ON knowledgechunk USING hnsw (embedding vector_cosine_ops)",
    "CREATE INDEX IF NOT EXISTS ix_knowledgechunk_fts "
    "ON knowledgechunk USING gin (to_tsvector('english', title || ' ' || text))",
)


def get_engine() -> Engine:
    """Return the shared engine, creating it on the first call."""
    global _engine
    if _engine is None:
        url = get_settings().database_url
        kwargs: dict = {}
        if url.startswith("sqlite"):
            path = url.removeprefix("sqlite:///")
            if path and path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        else:
            kwargs["pool_pre_ping"] = True
            if url.startswith("postgresql"):
                kwargs["connect_args"] = postgres_connect_args()
        _engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            event.listen(_engine, "connect", _sqlite_pragmas)
    return _engine


def postgres_connect_args() -> dict:
    """Return the connection options every Postgres engine of the app uses.

    Sessions run in UTC, so "the day an issue was raised" means the same day
    whatever time zone the database server is set to.

    Returns:
        Keyword arguments for `create_engine(..., connect_args=...)`.
    """
    return {"options": "-c timezone=utc"}


def set_engine(engine: Engine | None) -> None:
    """Replace the shared engine, e.g. with a temporary one in tests.

    Args:
        engine: The engine to use; None makes the next `get_engine()` call
            build one from the settings again.
    """
    global _engine
    _engine = engine


def _sqlite_pragmas(dbapi_connection, _record) -> None:  # noqa: ANN001
    # WAL lets parallel ingest requests write without "database is locked".
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def init_db() -> None:
    """Bring the database to the schema the code expects.

    On Postgres this applies every migration not applied yet (`alembic
    upgrade head`). On SQLite it creates the missing tables from the models
    and adds nullable columns the models gained since; SQLite has no
    migrations, vector index or full-text index.

    Safe to call again: a database already up to date is left alone.

    Raises:
        RuntimeError: On Postgres, if the database was created before
            migrations existed and its tables do not match the models.
    """
    import index.models  # noqa: F401  (registers the tables)

    engine = get_engine()
    if engine.dialect.name == "postgresql":
        run_migrations(engine)
        return
    SQLModel.metadata.create_all(engine)
    _add_missing_columns(engine)
    _relax_sqlite_not_null(engine)
    with engine.begin() as connection:
        # Indexes of columns added to existing tables (create_all skips those tables).
        for table in SQLModel.metadata.sorted_tables:
            for table_index in table.indexes:
                table_index.create(connection, checkfirst=True)
        for statement in _SQLITE_BACKFILLS:
            connection.execute(text(statement))


def alembic_config():  # noqa: ANN201 - alembic is imported only when needed
    """Return the Alembic configuration for `apps/api/alembic.ini`.

    Returns:
        An `alembic.config.Config` that leaves the application's logging alone.
    """
    from alembic.config import Config

    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    return cfg


def run_migrations(engine: Engine, revision: str = "head") -> None:
    """Apply the Alembic migrations to a Postgres database.

    A database whose tables were made before migrations existed is adopted
    first: its missing tables, columns and search indexes are added and it is
    marked as up to date, so no data is lost.

    Args:
        engine: A Postgres engine.
        revision: The migration to stop at, e.g. "head" (the latest) or "0001".

    Raises:
        RuntimeError: If a database made before migrations cannot be adopted
            because its tables differ from the models.
    """
    from alembic import command

    cfg = alembic_config()
    with engine.connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": _MIGRATION_LOCK})
        connection.commit()
        try:
            if _made_before_migrations(connection):
                _adopt(connection, cfg)
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, revision)
            connection.commit()
        finally:
            # The lock belongs to the connection, not the transaction, and the
            # connection goes back to the pool: always release it.
            connection.rollback()
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _MIGRATION_LOCK})
            connection.commit()


def _made_before_migrations(connection: Connection) -> bool:
    # True for a database that has the application's tables but no record of
    # any migration: `create_all` made it, in a version before Alembic.
    tables = set(inspect(connection).get_table_names())
    return "project" in tables and "alembic_version" not in tables


def _adopt(connection: Connection, cfg) -> None:  # noqa: ANN001
    # Bring a pre-migration database to the models (as start-up used to do),
    # add the Postgres-only indexes, check nothing differs, and record it as
    # being at the latest migration.
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    SQLModel.metadata.create_all(connection)
    _add_missing_columns(connection)
    for statement in _POSTGRES_ONLY_INDEXES:
        connection.execute(text(statement))
    names = {"ix_knowledgechunk_embedding_hnsw", "ix_knowledgechunk_fts"}
    context = MigrationContext.configure(
        connection,
        opts={
            "compare_type": True,
            "include_name": lambda name, type_, _parents: not (type_ == "index" and name in names),
        },
    )
    differences = compare_metadata(context, SQLModel.metadata)
    if differences:
        connection.rollback()
        raise RuntimeError(
            "This database was created before migrations existed and its tables do not match "
            f"the current models ({len(differences)} difference(s), first: {differences[0]!r}). "
            "Back it up with pg_dump, then fix the tables by hand or start from an empty database."
        )
    cfg.attributes["connection"] = connection
    command.stamp(cfg, "head")
    connection.commit()
    log.warning("adopted a database made before migrations; it is now recorded as up to date")


def _server_default_sql(column) -> str | None:  # noqa: ANN001
    # The SQL of a column's server default, e.g. "'other'" or "'{}'"; None if it has none.
    default = column.server_default
    if default is None:
        return None
    arg = getattr(default, "arg", None)
    if isinstance(arg, str):
        return "'" + arg.replace("'", "''") + "'"
    return str(getattr(arg, "text", arg))


def _add_missing_columns(bind: Engine | Connection) -> None:
    # SQLite has no migrations: when a table already exists, add any column
    # the models gained since it was created that can be added in place: a
    # nullable one, or a NOT NULL one with a server default.
    def add(connection: Connection) -> None:
        inspector = inspect(connection)
        for table in SQLModel.metadata.sorted_tables:
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                default = _server_default_sql(column)
                if not column.nullable and default is None:
                    continue
                column_type = column.type.compile(dialect=connection.dialect)
                extra = "" if column.nullable else f" NOT NULL DEFAULT {default}"
                if column.nullable and default is not None:
                    extra = f" DEFAULT {default}"
                connection.execute(
                    text(
                        f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" '
                        f"{column_type}{extra}"
                    )
                )

    if isinstance(bind, Connection):
        add(bind)
    else:
        with bind.begin() as connection:
            add(connection)


# SQLite only, after the columns above exist: fill in what the Postgres
# migration 0003 fills in (company documents and rule lists learnt their
# workspace). Each statement changes nothing the second time.
_SQLITE_BACKFILLS = (
    "UPDATE companydocument SET workspace_id = (SELECT p.workspace_id FROM project p "
    "WHERE p.id = companydocument.project_id) "
    "WHERE workspace_id IS NULL AND project_id IS NOT NULL",
    "UPDATE rulelist SET workspace_id = (SELECT p.workspace_id FROM project p "
    "WHERE p.id = rulelist.project_id) WHERE workspace_id IS NULL AND project_id IS NOT NULL",
    'UPDATE "rule" SET workspace_id = (SELECT p.workspace_id FROM project p '
    'WHERE p.id = "rule".project_id) WHERE workspace_id IS NULL AND project_id IS NOT NULL',
    # Documents read before the knowledge base were checklists, read in one go.
    "UPDATE companydocument SET kind = 'standard', processed_at = created_at, "
    "page_count = json_array_length(text_pages) "
    "WHERE status = 'ready' AND processed_at IS NULL AND kind = 'other'",
)


def _relax_sqlite_not_null(engine: Engine) -> None:
    # SQLite cannot drop NOT NULL from a column in place. When a model now
    # allows null where an older table does not (e.g. `rulelist.project_id`
    # for company lists), rebuild that table with Alembic's batch mode,
    # which copies the rows. Foreign keys are off while tables are swapped.
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with engine.connect() as connection:
        inspector = inspect(connection)
        todo: list[tuple[str, list]] = []
        for table in SQLModel.metadata.sorted_tables:
            stored = {c["name"]: c for c in inspector.get_columns(table.name)}
            relax = [
                column
                for column in table.columns
                if column.nullable
                and not column.primary_key
                and column.name in stored
                and not stored[column.name]["nullable"]
            ]
            if relax:
                todo.append((table.name, relax))
        if not todo:
            return
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            operations = Operations(MigrationContext.configure(connection))
            for name, columns in todo:
                with operations.batch_alter_table(name, recreate="always") as batch:
                    for column in columns:
                        batch.alter_column(column.name, existing_type=column.type, nullable=True)
            connection.commit()
        finally:
            connection.rollback()
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        log.info("sqlite tables rebuilt to allow null tables=%s", [name for name, _ in todo])


def get_session() -> Iterator[Session]:
    """Yield a session for one request (FastAPI dependency)."""
    with Session(get_engine()) as session:
        yield session


@contextmanager
def session_scope() -> Iterator[Session]:
    """Open a session outside a request; commits on success, rolls back on error."""
    with Session(get_engine()) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
