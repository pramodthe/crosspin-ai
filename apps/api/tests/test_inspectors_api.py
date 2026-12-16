"""Inspector endpoints: list documents, start a run, poll it, read the issues.

The model is the scripted `FunctionModel` of `test_inspectors`; the run is a
background task in the app's event loop, polled here as the panel does.
"""

from __future__ import annotations

import time

import pymupdf
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from index.models import CompanyDocument, Element, Project
from inspectors import runs
from llm.models import set_model_override
from tests.test_inspectors import CODE_PAGES, DOORWAY, Script
from tests.test_reader_helpers import db_session_fixture, ingest_file  # noqa: F401


def _client():
    from main import app

    return TestClient(app)


def _doc(session: Session, project_id: str, **kw) -> CompanyDocument:
    fields = dict(
        project_id=project_id,
        blob_url="local://x/code.md",
        file_name="code.md",
        kind="standard",
        status="ready",
        text_pages=CODE_PAGES,
    )
    fields.update(kw)
    doc = CompanyDocument(**fields)
    session.add(doc)
    session.commit()
    return doc


def _project_with_sheet(session: Session, tmp_path) -> tuple[Project, str]:
    """A project with one read sheet A-101; returns it and its GENERAL NOTES element's id."""
    pdf = tmp_path / "sheet.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    for y, (label, value) in enumerate(
        [("DWG NO", "A-101"), ("TITLE", "GROUND FLOOR PLAN"), ("REV", "A"), ("SCALE", "1:100")]
    ):
        page.insert_text((600, 500 + y * 15), label, fontsize=8)
        page.insert_text((680, 500 + y * 15), value, fontsize=8)
    page.insert_text((60, 60), "GENERAL NOTES", fontsize=10)
    page.insert_text((60, 78), "1. ALL DIMENSIONS ARE IN MILLIMETRES.", fontsize=8)
    doc.save(pdf)
    project = Project(name="p")
    session.add(project)
    session.commit()
    _, (rev,) = ingest_file(session, project.id, pdf, "architectural")
    note = session.exec(
        select(Element).where(Element.sheet_revision_id == rev.id, Element.type == "note")
    ).first()
    assert note is not None
    return project, note.id


def _wait(client: TestClient, url: str) -> dict:
    for _ in range(200):
        state = client.get(url).json()
        if state["status"] != "running":
            return state
        time.sleep(0.05)
    raise AssertionError("inspector run did not finish")


def test_the_documents_that_give_inspectors_are_listed(db_session, tmp_path):
    project, note_id = _project_with_sheet(db_session, tmp_path)
    doc = _doc(db_session, project.id)
    _doc(db_session, project.id, file_name="empty.md", text_pages=[{"page": 1, "lines": ["x"]}])
    with _client() as client:
        listed = client.get(f"/projects/{project.id}/inspector-documents")
    assert listed.status_code == 200
    (entry,) = listed.json()
    assert entry["document_id"] == doc.id and entry["file_name"] == "code.md"
    assert [i["title"] for i in entry["inspectors"]] == [
        "Part D2 Construction of exits",
        "Part F2 Wet areas",
    ]
    assert entry["inspectors"][0]["passages"] == 5


def test_starting_a_run_and_polling_it_until_the_finding_is_stored(db_session, tmp_path):
    project, note_id = _project_with_sheet(db_session, tmp_path)
    doc = _doc(db_session, project.id)
    runs.clear()
    script = Script(
        [
            (
                "tool",
                "submit_finding",
                {
                    "title": "Doorway height may be under 1980 mm",
                    "body": "The entry doorway is drawn lower than 1980 mm.",
                    "quote": DOORWAY,
                    "element_ids": [note_id],
                    "confidence": 0.7,
                },
            ),
            ("output", {"summary": "Checked doorways on A-101; one possible issue."}),
        ]
    )
    set_model_override(script.model)
    try:
        with _client() as client:
            started = client.post(
                f"/projects/{project.id}/inspectors/run",
                json={"document_id": doc.id, "disciplines": ["architectural"]},
            )
            assert started.status_code == 200, started.text
            state = started.json()
            assert state["status"] == "running" and len(state["id"]) == 32
            assert state["sheets"] == ["A-101"]
            assert [i["status"] for i in state["inspectors"]] == ["waiting", "waiting"]
            assert state["inspectors"][0]["colour"].startswith("#")

            done = _wait(client, f"/projects/{project.id}/inspectors/run?run_id={state['id']}")
            assert done["status"] == "finished" and done["reason"] == ""
            first, second = done["inspectors"]
            assert first["status"] == "done" and first["sheets_done"] == 1
            assert first["findings"] == 1 and first["rejected"] == 0 and first["seconds"] >= 0
            assert second["status"] == "done" and second["findings"] == 0
            (finding,) = done["findings"]
            assert finding["title"] == "Doorway height may be under 1980 mm"
            assert finding["author_id"] == first["key"]
            assert finding["author_name"] == "Part D2 Construction of exits"
            assert finding["colour"] == first["colour"]
            assert finding["company_citations"][0]["quote"] == DOORWAY

            # The latest run is the same run; the issue is in the project's issues.
            latest = client.get(f"/projects/{project.id}/inspectors/run").json()
            assert latest["id"] == state["id"]
            issues = client.get(f"/projects/{project.id}/findings").json()
            stored = [f for f in issues if f["author_id"] == first["key"]]
            assert [f["title"] for f in stored] == ["Doorway height may be under 1980 mm"]
    finally:
        set_model_override(None)
        runs.clear()


def test_a_document_outside_the_project_is_not_found(db_session, tmp_path):
    project, note_id = _project_with_sheet(db_session, tmp_path)
    other = Project(name="other")
    db_session.add(other)
    db_session.commit()
    foreign = _doc(db_session, other.id)
    with _client() as client:
        response = client.post(
            f"/projects/{project.id}/inspectors/run", json={"document_id": foreign.id}
        )
    assert response.status_code == 404


def test_a_document_still_being_read_or_without_passages_is_refused(db_session, tmp_path):
    project, note_id = _project_with_sheet(db_session, tmp_path)
    reading = _doc(db_session, project.id, status="reading")
    empty = _doc(db_session, project.id, text_pages=[{"page": 1, "lines": ["x"]}])
    with _client() as client:
        assert (
            client.post(
                f"/projects/{project.id}/inspectors/run", json={"document_id": reading.id}
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"/projects/{project.id}/inspectors/run", json={"document_id": empty.id}
            ).status_code
            == 409
        )


def test_no_run_yet_is_null_and_an_unknown_run_is_404(db_session, tmp_path):
    project, note_id = _project_with_sheet(db_session, tmp_path)
    runs.clear()
    with _client() as client:
        assert client.get(f"/projects/{project.id}/inspectors/run").json() is None
        assert (
            client.get(f"/projects/{project.id}/inspectors/run?run_id={'0' * 32}").status_code
            == 404
        )
