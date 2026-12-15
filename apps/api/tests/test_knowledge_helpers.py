"""Shared fixtures for the knowledge workstream's tests (no tests in this module).

`api` is a TestClient on the whole app with an empty database (SQLite, or
Postgres when the run was started with one), its own file store and no
model key. The helpers upload sample PDFs the way the browser does, talk to
the Coordinator through the AG-UI stream endpoint, and read stored chunks.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import config
import db
from index.models import KnowledgeChunk, Rule
from llm.client import set_llm_client
from tests import g_support
from tests.data_support import database_url_for

SET_A = Path(__file__).resolve().parents[3] / "samples" / "set-a"
REV_A = (
    ("set-a-rev-a-architectural.pdf", "architectural"),
    ("set-a-rev-a-structural.pdf", "structural"),
)
REV_B = ("set-a-rev-b-architectural.pdf", "architectural")
CHECKLIST = "practice-qa-checklist.md"


@pytest.fixture(name="api")
def api_fixture(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("DATABASE_URL", database_url_for(tmp_path))
    config.get_settings.cache_clear()
    engine = g_support.make_db(tmp_path)  # empty database, offline model client
    from main import app

    with TestClient(app) as client:
        client.engine = engine  # for tests that look at the stored rows
        yield client
    set_llm_client(None)
    db.set_engine(None)
    monkeypatch.undo()
    config.get_settings.cache_clear()


def new_project(client: TestClient, name: str = "Knowledge test", workspace: str | None = None):
    """Create a project (in a workspace when one is named) and return its id."""
    body = {"name": name}
    if workspace:
        body["workspace_id"] = workspace
    made = client.post("/projects", json=body)
    assert made.status_code == 200, made.text
    return made.json()["id"]


def new_workspace(client: TestClient, name: str = "Sample practice") -> str:
    made = client.post("/workspaces", json={"name": name})
    assert made.status_code == 200, made.text
    return made.json()["id"]


def add_document(client: TestClient, project_id: str, name: str, discipline: str) -> dict:
    """Upload a sample PDF, read every page and finalize it, as the browser does."""
    data = (SET_A / name).read_bytes()
    up = client.post("/uploads", files={"file": (name, data, "application/pdf")})
    assert up.status_code == 200, up.text
    made = client.post(
        f"/projects/{project_id}/documents",
        json={"blob_url": up.json()["blob_url"], "file_name": name, "discipline": discipline},
    )
    assert made.status_code == 200, made.text
    body = made.json()
    for rev in body["sheet_revisions"]:
        read = client.post(f"/sheet-revisions/{rev['id']}/ingest")
        assert read.status_code == 200 and read.json()["status"] == "ready", read.text
    done = client.post(f"/documents/{body['document']['id']}/finalize", json={"visitor_id": "v1"})
    assert done.status_code == 200, done.text
    return {**body, "finalize": done.json()}


def load_set_a(client: TestClient, workspace: str | None = None, rev_b: bool = False) -> str:
    """Create a project holding sample set A (revision A; B too when asked) and return its id."""
    project_id = new_project(client, "Set A", workspace)
    for name, discipline in REV_A:
        add_document(client, project_id, name, discipline)
    if rev_b:
        add_document(client, project_id, *REV_B)
    return project_id


def add_checklist(client: TestClient, project_id: str, confirm: bool = True) -> dict:
    """Add the sample practice checklist as a company document; confirm its rules."""
    made = client.post(f"/projects/{project_id}/demo/checklist")
    assert made.status_code == 200, made.text
    if confirm:
        with Session(client.engine) as s:
            for rule in s.exec(select(Rule).where(Rule.project_id == project_id)):
                if rule.source_document_id:
                    rule.confirmed = True
                    s.add(rule)
            s.commit()
    return made.json()


def chat(client: TestClient, project_id: str, text: str, canvas: dict | None = None) -> list[dict]:
    """Send one message to the Coordinator and return the AG-UI events it streamed."""
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "m1", "role": "user", "content": text}],
        "tools": [],
        "context": [{"description": "canvas_state", "value": json.dumps(canvas or {})}],
        "forwardedProps": {
            "projectId": project_id,
            "visitorId": "v1",
            "displayName": "Sam",
            "includedAgentIds": [],
        },
    }
    events = []
    with client.stream("POST", "/agents/coordinator/run", json=body) as resp:
        assert resp.status_code == 200
        buffer = ""
        for piece in resp.iter_text():
            buffer += piece
            while "\n\n" in buffer:
                block, buffer = buffer.split("\n\n", 1)
                if block.startswith("data: "):
                    events.append(json.loads(block[len("data: ") :]))
    return events


def reply(events: list[dict]) -> str:
    """Return the text the Coordinator wrote in a turn."""
    return "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")


def custom(events: list[dict], name: str) -> list:
    """Return the values of the CUSTOM events with a name, in order."""
    return [e["value"] for e in events if e["type"] == "CUSTOM" and e["name"] == name]


def tool_calls(events: list[dict]) -> list[str]:
    """Return the names of the tools called in a turn, in order."""
    return [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]


def stored_chunks(engine, project_id: str | None = None, kind: str | None = None) -> list:
    """Return stored knowledge chunks, optionally of one project and one source kind."""
    query = select(KnowledgeChunk)
    if project_id:
        query = query.where(KnowledgeChunk.project_id == project_id)
    if kind:
        query = query.where(KnowledgeChunk.source_kind == kind)
    with Session(engine) as s:
        return list(s.exec(query.order_by(KnowledgeChunk.title)))


def search_hits(client: TestClient, project_id: str, query: str, **body) -> list[dict]:
    """Search a project's knowledge through the API and return the hits."""
    found = client.post(f"/projects/{project_id}/knowledge/search", json={"query": query, **body})
    assert found.status_code == 200, found.text
    return found.json()["hits"]
