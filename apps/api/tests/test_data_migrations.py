"""Migrations on a real Postgres, and the SQLite start-up path.

The Postgres tests make a scratch database, so they run whatever database the
rest of the suite uses; they skip when no Postgres server answers.
"""

from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import func, inspect, text
from sqlmodel import Session, SQLModel, create_engine, select

import db
import index.models  # noqa: F401  (registers the tables)
from index.models import EMBEDDING_DIM, Finding, KnowledgeChunk, Project
from tests import g_support
from tests.data_support import on_postgres, scratch_database

engine = g_support.engine  # the shared temp-database fixture

MODEL_TABLES = {t.name for t in SQLModel.metadata.sorted_tables}
SEARCH_INDEXES = {"ix_knowledgechunk_embedding_hnsw", "ix_knowledgechunk_fts"}


@pytest.fixture
def scratch():
    """A Postgres engine on an empty database, and the Alembic config that points at it."""
    with scratch_database() as url:
        eng = create_engine(url, connect_args=db.postgres_connect_args())
        cfg = db.alembic_config()
        cfg.set_main_option("sqlalchemy.url", url)
        try:
            yield eng, cfg
        finally:
            eng.dispose()


def _tables(eng) -> set[str]:
    return set(inspect(eng).get_table_names())


def test_migrations_build_every_table_and_the_search_indexes(scratch):
    eng, cfg = scratch
    db.run_migrations(eng)

    assert _tables(eng) == MODEL_TABLES | {"alembic_version"}
    assert SEARCH_INDEXES <= {i["name"] for i in inspect(eng).get_indexes("knowledgechunk")}
    with eng.connect() as c:
        column_type = c.execute(
            text(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = 'knowledgechunk'::regclass AND attname = 'embedding'"
            )
        ).scalar()
        using = dict(
            c.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'knowledgechunk'"
                )
            ).all()
        )
    assert column_type == f"vector({EMBEDDING_DIM})"
    assert "USING hnsw" in using["ix_knowledgechunk_embedding_hnsw"]
    assert "vector_cosine_ops" in using["ix_knowledgechunk_embedding_hnsw"]
    assert "USING gin" in using["ix_knowledgechunk_fts"]
    command.check(cfg)  # raises if the models and the migrations differ

    db.run_migrations(eng)  # running again changes nothing
    assert _tables(eng) == MODEL_TABLES | {"alembic_version"}


def test_migrations_go_down_to_nothing_and_up_again(scratch):
    eng, cfg = scratch
    db.run_migrations(eng)
    command.downgrade(cfg, "base")
    assert _tables(eng) == {"alembic_version"}
    command.upgrade(cfg, "head")
    assert _tables(eng) == MODEL_TABLES | {"alembic_version"}
    command.check(cfg)


def test_check_fails_when_database_and_models_differ(scratch):
    eng, cfg = scratch
    db.run_migrations(eng)
    with eng.begin() as c:
        c.execute(text("ALTER TABLE project ADD COLUMN archived boolean"))
    with pytest.raises(CommandError, match="New upgrade operations detected"):
        command.check(cfg)


def test_vectors_are_stored_and_searched_by_cosine_distance(scratch):
    eng, _ = scratch
    db.run_migrations(eng)
    near = [1.0] + [0.0] * (EMBEDDING_DIM - 1)
    far = [0.0, 1.0] + [0.0] * (EMBEDDING_DIM - 2)
    with Session(eng) as s:
        s.add(
            KnowledgeChunk(id="near", source_kind="lesson", source_id="a", text="a", embedding=near)
        )
        s.add(
            KnowledgeChunk(id="far", source_kind="lesson", source_id="b", text="b", embedding=far)
        )
        s.commit()
        assert s.get(KnowledgeChunk, "near").embedding == near  # a plain list of floats
        order = s.exec(
            select(KnowledgeChunk.id).order_by(
                KnowledgeChunk.__table__.c.embedding.op("<=>")(text("CAST(:q AS vector)"))
            ),
            params={"q": str([0.9, 0.1] + [0.0] * (EMBEDDING_DIM - 2))},
        ).all()
    assert order == ["near", "far"]


def test_a_database_made_before_migrations_is_adopted_with_its_data(scratch):
    eng, cfg = scratch
    # What start-up did before migrations: tables straight from the models.
    with eng.begin() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    SQLModel.metadata.create_all(eng)
    with eng.begin() as c:
        c.execute(text("ALTER TABLE finding DROP COLUMN feedback"))  # older than that column
    with Session(eng) as s:
        s.add(Project(id="kept", name="Made before migrations"))
        s.commit()

    db.run_migrations(eng)

    with Session(eng) as s:
        assert s.get(Project, "kept").name == "Made before migrations"
    assert "feedback" in {c["name"] for c in inspect(eng).get_columns("finding")}
    assert SEARCH_INDEXES <= {i["name"] for i in inspect(eng).get_indexes("knowledgechunk")}
    with eng.connect() as c:
        head = ScriptDirectory.from_config(cfg).get_current_head()  # the latest migration
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == head
    command.check(cfg)


def test_a_pre_migration_database_that_does_not_match_is_refused(scratch):
    eng, _ = scratch
    with eng.begin() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    SQLModel.metadata.create_all(eng)
    with eng.begin() as c:
        c.execute(text("ALTER TABLE project DROP COLUMN name"))  # required: cannot be re-added

    with pytest.raises(RuntimeError, match="created before migrations"):
        db.run_migrations(eng)
    assert "alembic_version" not in _tables(eng)  # not recorded as up to date

    with eng.connect() as c:  # the migration lock was released despite the error
        lock_is_free = c.execute(
            text("SELECT pg_try_advisory_lock(:k)"), {"k": db._MIGRATION_LOCK}
        ).scalar()
    assert lock_is_free


def test_migrations_refuse_sqlite_with_a_clear_message(tmp_path):
    cfg = db.alembic_config()
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 'x.db'}")
    with pytest.raises(SystemExit, match="Migrations are for Postgres"):
        command.upgrade(cfg, "head")


def test_sqlite_start_up_creates_tables_without_migrations(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'quick.db'}")
    db.set_engine(eng)
    try:
        db.init_db()
        db.init_db()  # safe to call again
        assert _tables(eng) == MODEL_TABLES  # no alembic_version: SQLite has no migrations
    finally:
        db.set_engine(None)
        eng.dispose()


def test_times_are_utc_and_days_are_utc_days_on_this_database(engine):
    # Runs on SQLite by default and on Postgres when the suite does: the
    # dashboard's "issues per day" relies on both giving the same answers.
    late = datetime(2025, 6, 10, 23, 30, tzinfo=UTC)
    with Session(engine) as s:
        s.add(Project(id="p", name="P"))
        s.flush()
        s.add(Finding(project_id="p", author_id="architecture", title="t", created_at=late))
        s.commit()
        stored = s.exec(select(Finding.created_at)).one()
        latest = s.exec(select(func.max(Finding.created_at))).one()
        day = s.exec(select(func.date(Finding.created_at))).one()
    assert stored == late and stored.utcoffset().total_seconds() == 0
    assert latest == late
    assert str(day)[:10] == "2025-06-10"
    if on_postgres():
        with engine.connect() as c:
            assert c.execute(text("SHOW timezone")).scalar().upper() == "UTC"
