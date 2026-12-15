"""Workspace endpoints, `workspace_id` on projects and the demo, and scoping."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from index.models import (
    Document,
    Finding,
    KnowledgeChunk,
    Project,
    Run,
    Sheet,
    SheetRevision,
    Workspace,
)
from tests import g_support

engine = g_support.engine  # the shared temp-database fixture

T0 = datetime(2025, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def client(engine):
    from main import app

    with TestClient(app) as c:
        yield c


def _sheet(s: Session, project_id: str, number: str, revisions: int, read_at: datetime) -> None:
    doc = Document(
        project_id=project_id, blob_url="local://x/a.pdf", file_name="a.pdf", discipline="x"
    )
    sheet = Sheet(project_id=project_id, discipline="architectural", sheet_number=number)
    s.add(doc)
    s.add(sheet)
    s.flush()
    for i in range(revisions):
        s.add(
            SheetRevision(
                project_id=project_id,
                sheet_id=sheet.id,
                document_id=doc.id,
                page_index=i,
                discipline="architectural",
                status="ready",
                ingested_at=read_at,
            )
        )


def test_create_and_open_a_workspace(client):
    made = client.post("/workspaces", json={"name": "  Demo   Drafter's workspace "})
    assert made.status_code == 200
    ws = made.json()
    assert set(ws) == {"id", "name", "created_at", "vision_reading"}
    assert ws["vision_reading"] is True  # on by default; the owner can turn it off
    assert ws["name"] == "Demo Drafter's workspace" and len(ws["id"]) == 32
    assert datetime.fromisoformat(ws["created_at"]).utcoffset() == timedelta(0)

    detail = client.get(f"/workspaces/{ws['id']}").json()
    assert detail == {"workspace": ws, "projects": []}

    assert client.post("/workspaces", json={"name": "   "}).status_code == 400
    assert client.get("/workspaces/" + "0" * 32).status_code == 404


def test_projects_join_a_workspace_and_old_callers_still_work(client):
    ws = client.post("/workspaces", json={"name": "Practice"}).json()

    inside = client.post("/projects", json={"name": "House", "workspace_id": ws["id"]}).json()
    assert inside["workspace_id"] == ws["id"]
    assert client.get(f"/projects/{inside['id']}").json()["project"]["workspace_id"] == ws["id"]

    alone = client.post("/projects", json={"name": "No workspace"}).json()  # the old body
    assert alone["workspace_id"] is None
    explicit_null = client.post("/projects", json={"name": "Null", "workspace_id": None}).json()
    assert explicit_null["workspace_id"] is None

    missing = client.post("/projects", json={"name": "X", "workspace_id": "f" * 32})
    assert missing.status_code == 404 and "Workspace" in missing.json()["detail"]

    listed = [p["id"] for p in client.get(f"/workspaces/{ws['id']}").json()["projects"]]
    assert listed == [inside["id"]]  # the projects with no workspace are not here


def test_project_summaries_count_and_sort_by_newest_activity(client, engine):
    with Session(engine) as s:
        s.add(Workspace(id="w1", name="One"))
        s.add(Workspace(id="w2", name="Two"))
        s.flush()
        s.add(Project(id="quiet", workspace_id="w1", name="Quiet", created_at=T0))
        s.add(Project(id="busy", workspace_id="w1", name="Busy", created_at=T0))
        s.add(Project(id="copy", workspace_id="w1", name="Copy", created_at=T0, copied_from_id="x"))
        s.add(Project(id="other", workspace_id="w2", name="Other", created_at=T0))
        s.add(Project(id="loose", name="Loose", created_at=T0))
        s.flush()
        _sheet(s, "busy", "A-101", revisions=2, read_at=T0 + timedelta(hours=1))
        _sheet(s, "busy", "A-501", revisions=1, read_at=T0 + timedelta(hours=1))
        _sheet(s, "other", "S-101", revisions=1, read_at=T0 + timedelta(days=9))
        for status, changed in (("open", 2), ("open", 3), ("resolved", 30), ("dismissed", 4)):
            s.add(
                Finding(
                    project_id="busy",
                    author_id="architecture",
                    title="t",
                    status=status,
                    created_at=T0 + timedelta(hours=2),
                    updated_at=T0 + timedelta(hours=changed),
                )
            )
        s.add(Finding(project_id="other", author_id="architecture", title="t"))
        s.add(
            Run(
                project_id="busy",
                status="finished",
                started_at=T0 + timedelta(hours=5),
                finished_at=T0 + timedelta(hours=5, minutes=1),
            )
        )
        s.add(Run(project_id="busy", status="running", started_at=T0 + timedelta(hours=6)))
        s.add(Project(id="later", workspace_id="w1", name="Later", created_at=T0 + timedelta(1)))
        s.commit()

    detail = client.get("/workspaces/w1").json()
    by_id = {p["id"]: p for p in detail["projects"]}

    # Only this workspace's projects: not w2's, not the one with no workspace.
    assert set(by_id) == {"quiet", "busy", "copy", "later"}
    busy = by_id["busy"]
    assert set(busy) == {
        "id",
        "name",
        "created_at",
        "is_demo",
        "sheet_count",
        "revision_count",
        "open_issues",
        "resolved_issues",
        "last_review_at",
        "last_activity_at",
    }
    assert (busy["sheet_count"], busy["revision_count"]) == (2, 3)
    assert (busy["open_issues"], busy["resolved_issues"]) == (2, 1)
    # The running review has no end yet, so it counts from its start.
    assert datetime.fromisoformat(busy["last_review_at"]) == T0 + timedelta(hours=6)
    # The resolved issue changed last (30 hours in): later than the reviews.
    assert datetime.fromisoformat(busy["last_activity_at"]) == T0 + timedelta(hours=30)
    assert busy["is_demo"] is False and by_id["copy"]["is_demo"] is True

    quiet = by_id["quiet"]
    assert (quiet["sheet_count"], quiet["revision_count"], quiet["open_issues"]) == (0, 0, 0)
    assert quiet["last_review_at"] is None
    assert datetime.fromisoformat(quiet["last_activity_at"]) == T0  # only its creation

    # Newest activity first: busy (T0+30h), later (T0+24h), then the two made at T0.
    assert [p["id"] for p in detail["projects"]][:2] == ["busy", "later"]

    assert [p["id"] for p in client.get("/workspaces/w2").json()["projects"]] == ["other"]


def test_demo_copy_joins_the_workspace_and_no_body_still_works(client, engine, monkeypatch):
    import routers.demo as demo

    with Session(engine) as s:
        ids = g_support.mini_set(s)  # stands in for the demo template (no PDF reading)
        s.add(Workspace(id="w1", name="One"))
        # A chunk indexed for the template, as the knowledge indexer would leave it.
        s.add(
            KnowledgeChunk(
                project_id=ids["project_id"], source_kind="element", source_id="e", text="W3"
            )
        )
        s.commit()
    monkeypatch.setattr(demo, "ensure_demo_template", lambda: ids["project_id"])

    def copy_with_a_chunk(session, source_id, name=None):
        project = real_copy(session, source_id, name)
        session.add(
            KnowledgeChunk(
                project_id=project.id, source_kind="element", source_id="e2", text="W3 copy"
            )
        )
        session.flush()
        return project

    real_copy = demo.copy_project
    monkeypatch.setattr(demo, "copy_project", copy_with_a_chunk)

    no_body = client.post("/projects/demo")  # how the first version called it
    assert no_body.status_code == 200 and no_body.json()["workspace_id"] is None

    joined = client.post("/projects/demo", json={"workspace_id": "w1"})
    assert joined.status_code == 200
    project = joined.json()
    assert project["workspace_id"] == "w1" and project["is_demo"] is True
    assert [p["id"] for p in client.get("/workspaces/w1").json()["projects"]] == [project["id"]]

    with Session(engine) as s:
        chunks = {c.project_id: c.workspace_id for c in s.exec(_all_chunks())}
    assert chunks[project["id"]] == "w1"  # the copy's chunk joined the workspace
    assert chunks[ids["project_id"]] is None  # the template's did not
    assert chunks[no_body.json()["id"]] is None

    assert client.post("/projects/demo", json={"workspace_id": None}).status_code == 200
    assert client.post("/projects/demo", json={}).status_code == 200
    assert client.post("/projects/demo", json={"workspace_id": "e" * 32}).status_code == 404


def _all_chunks():
    from sqlmodel import select

    return select(KnowledgeChunk)
