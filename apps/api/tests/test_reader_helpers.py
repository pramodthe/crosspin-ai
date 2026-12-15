"""Shared fixtures for the reader workstream's tests (no tests in this module).

`db_session` gives each test its own empty database and storage folder.
`ingest_file` uploads a sample PDF and reads every page, as the browser would.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlmodel import Session, select

import config
import db
import storage
from index.documents import register_document
from index.models import Document, Project, Sheet, SheetRevision
from reader.pipeline import ingest_sheet_revision
from tests.data_support import database_url_for, make_test_engine

SAMPLES = Path(__file__).resolve().parents[3] / "samples"
SET_A = SAMPLES / "set-a"
SET_B = SAMPLES / "set-b"


@pytest.fixture(name="db_session")
def db_session_fixture(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("DATABASE_URL", database_url_for(tmp_path))
    config.get_settings.cache_clear()
    engine = make_test_engine(tmp_path)  # SQLite, or Postgres: see tests/data_support.py
    db.set_engine(engine)
    db.init_db()
    with Session(engine) as session:
        yield session
    db.set_engine(None)
    config.get_settings.cache_clear()


def ingest_file(session: Session, project_id: str, path: Path, discipline: str):
    url = storage.save_bytes(path.read_bytes(), path.name)
    document, revisions = register_document(session, project_id, url, path.name, discipline)
    session.commit()
    return document, [ingest_sheet_revision(session, r.id) for r in revisions]


def revision(
    session: Session, project_id: str, sheet_number: str, rev: str | None
) -> SheetRevision:
    sheet = session.exec(
        select(Sheet).where(Sheet.project_id == project_id, Sheet.sheet_number == sheet_number)
    ).one()
    return next(
        r
        for r in session.exec(select(SheetRevision).where(SheetRevision.sheet_id == sheet.id))
        if r.revision == rev
    )


def load_set_a(session: Session, with_rev_b: bool = True) -> tuple[Project, list[Document]]:
    project = Project(name="Set A test")
    session.add(project)
    session.commit()
    docs = [
        ingest_file(session, project.id, SET_A / "set-a-rev-a-architectural.pdf", "architectural")[
            0
        ],
        ingest_file(session, project.id, SET_A / "set-a-rev-a-structural.pdf", "structural")[0],
    ]
    if with_rev_b:
        docs.append(
            ingest_file(
                session, project.id, SET_A / "set-a-rev-b-architectural.pdf", "architectural"
            )[0]
        )
    return project, docs
