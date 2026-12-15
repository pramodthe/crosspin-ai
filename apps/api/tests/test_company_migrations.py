"""Migration 0003 (company knowledge base) on Postgres, and the same change on SQLite start-up."""

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlmodel import create_engine

import db
from tests.data_support import scratch_database

NEW_TABLES = {"projectsourcesetting", "companyentity", "companyrelation", "entitymention"}

LEGACY_ROWS = """
INSERT INTO workspace (id, name, created_at) VALUES ('w1', 'W', CURRENT_TIMESTAMP);
INSERT INTO project (id, workspace_id, name, created_at, is_demo_template)
    VALUES ('p1', 'w1', 'In a workspace', CURRENT_TIMESTAMP, false),
           ('p2', NULL, 'In none', CURRENT_TIMESTAMP, false);
INSERT INTO companydocument (id, project_id, blob_url, file_name, text_pages, created_at)
    VALUES ('d1', 'p1', 'local://x/qa.md', 'qa.md',
            '[{"page": 1, "lines": ["1. Every sheet shall be dated."]}]', CURRENT_TIMESTAMP);
INSERT INTO rulelist (id, project_id, key, name, agent_id, source)
    VALUES ('l1', 'p1', 'company-d1', 'Company: qa.md', 'company-assistant', 'company_document'),
           ('l2', 'p2', 'arch-core', 'Core', 'architecture', 'built_in');
INSERT INTO "rule" (id, project_id, rule_list_id, key, text, kind, plan, scope, finding_template,
                    interpretation, enabled, confirmed, created_at)
    VALUES ('r1', 'p1', 'l1', 'company-d1.1', 'Every sheet is dated', 'lookup', '{}', '{}', '{}',
            '', true, false, CURRENT_TIMESTAMP);
"""


def _run(connection, script: str) -> None:
    for statement in script.split(";"):
        if statement.strip():
            connection.execute(text(statement))


@pytest.fixture
def scratch():
    with scratch_database() as url:
        eng = create_engine(url, connect_args=db.postgres_connect_args())
        cfg = db.alembic_config()
        cfg.set_main_option("sqlalchemy.url", url)
        try:
            yield eng, cfg
        finally:
            eng.dispose()


def test_0003_backfills_older_rows_and_goes_down_and_up_again(scratch):
    eng, cfg = scratch
    command.upgrade(cfg, "0002")
    with eng.begin() as c:
        _run(c, LEGACY_ROWS)
    command.upgrade(cfg, "0003")
    with eng.connect() as c:
        doc = c.execute(
            text("SELECT workspace_id, project_id, kind, status, page_count, processed_at, "
                 "progress, extraction, tables FROM companydocument")
        ).one()  # fmt: skip
        lists = dict(c.execute(text("SELECT id, workspace_id FROM rulelist")).all())
        rule = c.execute(text('SELECT workspace_id FROM "rule"')).scalar()
    assert doc[:5] == ("w1", "p1", "standard", "ready", 1)
    assert doc[5] is not None and doc[6:] == ({}, {}, [])
    assert lists == {"l1": "w1", "l2": None} and rule == "w1"
    assert NEW_TABLES <= set(inspect(eng).get_table_names())

    with eng.begin() as c:  # what only the new schema can hold
        _run(
            c,
            """
            INSERT INTO companydocument (id, workspace_id, project_id, blob_url, file_name,
                text_pages, created_at) VALUES ('d2', 'w1', NULL, 'local://x/b.md', 'b.md', '[]',
                CURRENT_TIMESTAMP);
            INSERT INTO rulelist (id, workspace_id, project_id, key, name, agent_id, source)
                VALUES ('l3', 'w1', NULL, 'company-d2', 'Company: b.md', 'company-assistant',
                        'company_document');
            INSERT INTO "rule" (id, workspace_id, project_id, rule_list_id, key, text, kind, plan,
                scope, finding_template, interpretation, enabled, confirmed, created_at)
                VALUES ('r2', 'w1', NULL, 'l3', 'company-d2.1', 'x', 'judged', '{}', '{}', '{}',
                        '', true, true, CURRENT_TIMESTAMP);
            INSERT INTO companyentity (id, workspace_id, type, name, key, aliases, description,
                attributes, status, origin, confidence, mention_count, created_at, updated_at)
                VALUES ('e1', 'w1', 'standard', 'AS 1288', 'as 1288', '[]', '', '{}', 'proposed',
                        'ai', 0.5, 1, now(), now());
            """,
        )
    duplicate = (
        "INSERT INTO companyentity (id, workspace_id, type, name, key, aliases, description, "
        "attributes, status, origin, confidence, mention_count, created_at, updated_at) VALUES "
        "('e2', 'w1', 'standard', 'AS1288', 'as 1288', '[]', '', '{}', 'proposed', 'ai', 0.5, "
        "0, now(), now())"
    )
    with pytest.raises(Exception, match="uq_companyentity_workspace_type_key"):
        with eng.begin() as c:
            c.execute(text(duplicate))
    with eng.begin() as c:  # a merged entity steps aside: the same key is allowed again
        c.execute(text("UPDATE companyentity SET merged_into = 'x' WHERE id = 'e1'"))
        c.execute(text(duplicate))

    command.downgrade(cfg, "0002")
    tables = set(inspect(eng).get_table_names())
    assert not NEW_TABLES & tables
    with eng.connect() as c:
        assert c.execute(text("SELECT id FROM companydocument")).scalars().all() == ["d1"]
        assert sorted(c.execute(text("SELECT id FROM rulelist")).scalars().all()) == ["l1", "l2"]
        assert c.execute(text('SELECT id FROM "rule"')).scalars().all() == ["r1"]
    columns = {c["name"] for c in inspect(eng).get_columns("companydocument")}
    assert "workspace_id" not in columns and "kind" not in columns
    command.upgrade(cfg, "head")
    command.check(cfg)


OLD_SQLITE_TABLES = """
DROP TABLE "rule";
DROP TABLE rulelist;
DROP TABLE companydocument;
CREATE TABLE companydocument (
    id VARCHAR NOT NULL PRIMARY KEY, project_id VARCHAR NOT NULL REFERENCES project (id),
    blob_url VARCHAR NOT NULL, file_name VARCHAR NOT NULL, text_pages JSON NOT NULL,
    created_at DATETIME NOT NULL);
CREATE INDEX ix_companydocument_project_id ON companydocument (project_id);
CREATE TABLE rulelist (
    id VARCHAR NOT NULL PRIMARY KEY, project_id VARCHAR NOT NULL REFERENCES project (id),
    key VARCHAR NOT NULL, name VARCHAR NOT NULL, agent_id VARCHAR NOT NULL,
    source VARCHAR NOT NULL);
CREATE TABLE "rule" (
    id VARCHAR NOT NULL PRIMARY KEY, project_id VARCHAR NOT NULL REFERENCES project (id),
    rule_list_id VARCHAR NOT NULL REFERENCES rulelist (id), key VARCHAR NOT NULL,
    text VARCHAR NOT NULL, kind VARCHAR NOT NULL, plan JSON NOT NULL, scope JSON NOT NULL,
    finding_template JSON NOT NULL, interpretation VARCHAR NOT NULL, enabled BOOLEAN NOT NULL,
    confirmed BOOLEAN NOT NULL, dry_run_count INTEGER, source_document_id VARCHAR,
    source_page INTEGER, source_quote TEXT, created_at DATETIME NOT NULL)
"""


def test_sqlite_start_up_brings_an_older_database_up_to_date(tmp_path):
    from sqlmodel import SQLModel

    import index.models  # noqa: F401  (registers the tables)

    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    SQLModel.metadata.create_all(eng)
    with eng.begin() as c:
        c.exec_driver_sql("PRAGMA foreign_keys=OFF")
        _run(c, OLD_SQLITE_TABLES)
        _run(c, LEGACY_ROWS.replace("false", "0").replace("true", "1"))
    db.set_engine(eng)
    try:
        db.init_db()
        db.init_db()  # safe to run again
        inspector = inspect(eng)
        for table in ("companydocument", "rulelist", "rule"):
            columns = {c["name"]: c for c in inspector.get_columns(table)}
            assert columns["project_id"]["nullable"] and "workspace_id" in columns
        assert "ix_companydocument_workspace_id" in {
            i["name"] for i in inspector.get_indexes("companydocument")
        }
        with eng.begin() as c:
            doc = c.execute(
                text("SELECT workspace_id, kind, status, page_count, progress, tables "
                     "FROM companydocument")
            ).one()  # fmt: skip
            assert doc == ("w1", "standard", "ready", 1, "{}", "[]")
            assert dict(c.execute(text("SELECT id, workspace_id FROM rulelist")).all()) == {
                "l1": "w1",
                "l2": None,
            }
            # A company-wide document and list (no project) can now be stored.
            c.execute(
                text("INSERT INTO rulelist (id, workspace_id, project_id, key, name, agent_id, "
                     "source) VALUES ('l3', 'w1', NULL, 'k', 'n', 'a', 's')")
            )  # fmt: skip
            assert c.execute(text('SELECT count(*) FROM "rule"')).scalar() == 1
    finally:
        db.set_engine(None)
        eng.dispose()


PAST_REVIEW_TABLES = {"reviewpattern", "reviewcomment"}


def test_0004_adds_past_reviews_and_goes_down_and_up_again(scratch):
    eng, cfg = scratch
    command.upgrade(cfg, "0003")
    with eng.begin() as c:
        _run(c, LEGACY_ROWS)
    command.upgrade(cfg, "0004")
    assert PAST_REVIEW_TABLES <= set(inspect(eng).get_table_names())
    # The models and the migrations are compared at head, at the end: a later
    # migration (0005) changes the models, so 0004 alone no longer matches them.
    with eng.begin() as c:
        _run(
            c,
            """
            INSERT INTO companydocument (id, workspace_id, project_id, blob_url, file_name, kind,
                text_pages, created_at) VALUES
                ('d2', 'w1', NULL, 'local://x/r.pdf', 'r.pdf', 'past_review', '[]', now()),
                ('d3', 'w1', NULL, 'local://x/q.pdf', 'q.pdf', 'requirements', '[]', now());
            INSERT INTO reviewpattern (id, workspace_id, key, title, description, category,
                comment_count, project_count, reviewer_roles, rule_id, check_kind, origin,
                created_at, updated_at) VALUES ('pt1', 'w1', 'title_block.scale', 'Scale missing',
                '', 'title_block', 1, 1, '["certifier"]', 'r9', 'lookup', 'grouped', now(), now());
            INSERT INTO reviewcomment (id, workspace_id, document_id, position, page, rect,
                markup_kind, reviewer, reviewer_role, text, pattern_id, created_at) VALUES
                ('c1', 'w1', 'd2', 0, 1, '[1, 2, 3, 4]', 'cloud', 'Certifier', 'certifier',
                 'Scale missing from title block.', 'pt1', now());
            INSERT INTO rulelist (id, workspace_id, project_id, key, name, agent_id, source)
                VALUES ('l9', 'w1', NULL, 'review-patterns', 'Past review checks',
                        'company-assistant', 'review_patterns');
            INSERT INTO "rule" (id, workspace_id, project_id, rule_list_id, key, text, kind, plan,
                scope, finding_template, interpretation, enabled, confirmed, created_at)
                VALUES ('r9', 'w1', NULL, 'l9', 'review-patterns.title-scale', 'x', 'lookup', '{}',
                        '{}', '{}', '', true, true, now());
            INSERT INTO knowledgechunk (id, workspace_id, source_kind, source_id, title, text, meta,
                embedding_model, content_hash, created_at) VALUES
                ('k1', 'w1', 'review_comment', 'c1', 't', 'Scale missing', '{}', '', '', now());
            """,
        )
    command.downgrade(cfg, "0003")
    assert not PAST_REVIEW_TABLES & set(inspect(eng).get_table_names())
    with eng.connect() as c:
        kinds = dict(c.execute(text("SELECT id, kind FROM companydocument")).all())
        assert kinds == {"d1": "other", "d2": "past_project", "d3": "standard"}
        assert c.execute(text("SELECT count(*) FROM knowledgechunk")).scalar() == 0
        assert c.execute(text("SELECT id FROM rulelist ORDER BY id")).scalars().all() == [
            "l1",
            "l2",
        ]
        assert c.execute(text('SELECT id FROM "rule"')).scalars().all() == ["r1"]
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_sqlite_start_up_adds_the_past_review_tables_to_an_older_database(tmp_path):
    from sqlmodel import SQLModel

    import index.models  # noqa: F401  (registers the tables)

    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    SQLModel.metadata.create_all(eng)
    with eng.begin() as c:
        c.exec_driver_sql("DROP TABLE reviewcomment")
        c.exec_driver_sql("DROP TABLE reviewpattern")
    db.set_engine(eng)
    try:
        db.init_db()
        db.init_db()  # safe to run again
        inspector = inspect(eng)
        assert PAST_REVIEW_TABLES <= set(inspector.get_table_names())
        assert "ix_reviewcomment_document_id" in {
            i["name"] for i in inspector.get_indexes("reviewcomment")
        }
    finally:
        db.set_engine(None)
        eng.dispose()
