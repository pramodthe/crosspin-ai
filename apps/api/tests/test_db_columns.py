from sqlalchemy import create_engine, inspect, text
from sqlmodel import SQLModel

import index.models  # noqa: F401  (registers the tables)
from db import _add_missing_columns

NEW = {"number", "recommendation", "assignee", "feedback"}


def test_new_nullable_columns_are_added_to_an_existing_table(tmp_path):
    # A database created before issues had numbers, next steps, assignees and feedback.
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP INDEX IF EXISTS ix_finding_number"))
        for column in sorted(NEW):
            connection.execute(text(f'ALTER TABLE finding DROP COLUMN "{column}"'))
    assert not NEW & {c["name"] for c in inspect(engine).get_columns("finding")}

    _add_missing_columns(engine)
    assert NEW <= {c["name"] for c in inspect(engine).get_columns("finding")}
    _add_missing_columns(engine)  # safe to run again
