"""REST endpoints of the agents workstream, and the demo copy."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, func, select

from agents.review import run_review
from checks.notices import save_notice
from index.copy import copy_project
from index.models import Element, Finding, Link, Project, Rule, SheetRevision
from tests import g_support
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture


@pytest.fixture
def client(engine):
    from main import app

    with TestClient(app) as c:
        yield c


def _reviewed(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    asyncio.run(run_review(ids["project_id"], ["architecture"]))
    return ids


def test_findings_list_patch_comments_csv(client, engine):
    ids = _reviewed(engine)
    pid = ids["project_id"]
    findings = client.get(f"/projects/{pid}/findings").json()
    assert len(findings) == 7
    f = next(x for x in findings if x["title"] == "D4 has no schedule row")
    assert f["author_name"] == "Architecture agent" and f["rule_text"].startswith(
        "Every window and door tag"
    )
    assert f["low_confidence"] is False and f["comment_count"] == 0

    patched = client.patch(
        f"/findings/{f['id']}",
        json={"status": "dismissed", "status_by": "Sam", "disable_rule": True},
    ).json()
    assert (
        patched["status"] == "dismissed" and patched["status_by"] == "Sam" and patched["status_at"]
    )
    with Session(engine) as s:
        assert s.exec(select(Rule).where(Rule.id == f["rule_id"])).one().enabled is False
    assert len(client.get(f"/projects/{pid}/findings?status=open").json()) == 6

    c = client.post(
        f"/findings/{f['id']}/comments",
        json={"author_name": "Sam", "body": "Door removed in rev B."},
    ).json()
    assert c["author_name"] == "Sam"
    assert [x["body"] for x in client.get(f"/findings/{f['id']}/comments").json()] == [
        "Door removed in rev B."
    ]

    manual = client.post(
        f"/projects/{pid}/findings",
        json={
            "title": "Check kerb",
            "body": "",
            "author_name": "Sam",
            "evidence": [{"sheet_revision_id": ids["a101"], "bbox_pt": [1, 2, 3, 4]}],
        },
    )
    assert (
        manual.status_code == 200
        and manual.json()["author_kind"] == "user"
        and manual.json()["colour"] == "#f59e0b"
    )
    bad = client.post(
        f"/projects/{pid}/findings",
        json={
            "title": "x",
            "author_name": "Sam",
            "evidence": [{"sheet_revision_id": "nope", "bbox_pt": [1, 2, 3, 4]}],
        },
    )
    assert bad.status_code == 400

    csv = client.get(f"/projects/{pid}/findings.csv")
    assert csv.headers["content-type"].startswith("text/csv")
    lines = csv.text.strip().splitlines()
    assert lines[0] == "issue,sheet,location,author,status,assigned to,title,explanation"
    assert len(lines) == 9

    # Triage: assign and rate without touching the status; a status needs a name.
    triaged = client.patch(
        f"/findings/{manual.json()['id']}", json={"assignee": "Structural engineer"}
    ).json()
    assert triaged["assignee"] == "Structural engineer" and triaged["status"] == "open"
    rated = client.patch(f"/findings/{manual.json()['id']}", json={"feedback": "up"}).json()
    assert rated["feedback"] == "up" and rated["assignee"] == "Structural engineer"
    cleared = client.patch(
        f"/findings/{manual.json()['id']}", json={"feedback": "", "assignee": ""}
    ).json()
    assert cleared["feedback"] is None and cleared["assignee"] is None
    assert (
        client.patch(f"/findings/{manual.json()['id']}", json={"status": "resolved"}).status_code
        == 400
    )
    # Issues are numbered in the order they were raised, people's pins included.
    numbers = sorted(x["number"] for x in client.get(f"/projects/{pid}/findings").json())
    assert numbers == list(range(1, len(numbers) + 1))
    assert manual.json()["number"] == max(numbers)
    assert client.get("/projects/nope/findings").status_code == 404


def test_low_confidence_hidden_by_default(client, engine):
    ids = _reviewed(engine)
    with Session(engine) as s:
        f = s.exec(select(Finding)).first()
        f.confidence = 0.3
        s.add(f)
        s.commit()
    pid = ids["project_id"]
    assert len(client.get(f"/projects/{pid}/findings").json()) == 6
    everything = client.get(f"/projects/{pid}/findings?include_low_confidence=true").json()
    assert len(everything) == 7 and sum(x["low_confidence"] for x in everything) == 1


def test_rules_endpoints(client, engine):
    with Session(engine) as s:
        ids = mini_set(s)
    pid = ids["project_id"]
    lists = client.get(f"/projects/{pid}/rule-lists").json()
    assert [rl["key"] for rl in lists] == ["arch-core"]
    core = lists[0]
    assert len(core["rules"]) == 10 and {r["kind"] for r in core["rules"]} == {"lookup", "judged"}
    new = client.post(
        f"/rule-lists/{core['id']}/rules", json={"text": "Every sheet shall show the date."}
    ).json()
    assert new["confirmed"] is False and new["kind"] == "lookup" and new["dry_run_count"] == 1
    assert new["interpretation"] == "Checks that every sheet's title block has a date."
    confirmed = client.patch(f"/rules/{new['id']}", json={"confirmed": True}).json()
    assert confirmed["confirmed"] is True
    edited = client.patch(
        f"/rules/{new['id']}", json={"text": "Revision clouds shall be shown."}
    ).json()
    assert (
        edited["kind"] == "judged"
        and edited["confirmed"] is False
        and edited["dry_run_count"] is None
    )
    builtin = core["rules"][0]
    assert client.delete(f"/rules/{builtin['id']}").status_code == 400
    assert (
        client.patch(f"/rules/{builtin['id']}", json={"enabled": False}).json()["enabled"] is False
    )
    assert client.delete(f"/rules/{new['id']}").status_code == 204


def test_agents_list_and_rule_counts(client, engine):
    with Session(engine) as s:
        ids = mini_set(s)
    agents = client.get(f"/agents?project_id={ids['project_id']}").json()
    assert [a["id"] for a in agents] == [
        "coordinator",
        "architecture",
        "company-assistant",
        "cross-discipline",
    ]
    counts = {a["id"]: a["rule_count"] for a in agents}
    assert counts == {
        "coordinator": 0,
        "architecture": 10,
        "company-assistant": 0,
        "cross-discipline": 0,
    }
    assert agents[0]["kind"] == "chat" and agents[1]["colour"] == "#0891b2"


def test_runs_latest_and_report(client, engine):
    with Session(engine) as s:
        ids = mini_set(s)
    pid = ids["project_id"]
    assert client.get(f"/projects/{pid}/runs/latest").json() is None
    asyncio.run(run_review(pid, ["architecture"]))
    latest = client.get(f"/projects/{pid}/runs/latest").json()
    assert latest["status"] == "finished" and latest["kind"] == "review"
    same = client.get(f"/runs/{latest['run_id']}").json()
    assert same["scope_statement"] == latest["scope_statement"]
    assert set(same) >= {
        "run_id",
        "agents",
        "models",
        "not_completed",
        "not_run",
        "scope_statement",
        "duration_s",
    }
    assert client.get("/runs/nope").status_code == 404


def test_notice_approval_is_recorded_on_findings(client, engine):
    ids = _reviewed(engine)
    pid = ids["project_id"]
    with Session(engine) as s:
        fids = [f.id for f in s.exec(select(Finding)).all()[:2]]
        notice, _ = save_notice(
            s,
            project_id=pid,
            run_id=None,
            to_discipline="structural",
            subject="S",
            body="B",
            finding_ids=fids,
        )
        s.commit()
        nid = notice.id
    assert [n["id"] for n in client.get(f"/projects/{pid}/notices").json()] == [nid]
    out = client.patch(f"/notices/{nid}", json={"body": "Edited", "status": "approved"}).json()
    assert out["status"] == "approved" and out["body"] == "Edited"
    with Session(engine) as s:
        assert {s.get(Finding, i).notice_status for i in fids} == {"approved"}
    client.patch(f"/notices/{nid}", json={"status": "discarded"})
    with Session(engine) as s:
        assert {s.get(Finding, i).notice_status for i in fids} == {"discarded"}


def test_copy_project_copies_index_and_rules_without_findings(engine):
    ids = _reviewed(engine)
    with Session(engine) as s:
        copy = copy_project(s, ids["project_id"], "Copy")
        s.commit()
        cid = copy.id

        def count(model, pid):
            return s.exec(
                select(func.count()).select_from(model).where(model.project_id == pid)
            ).one()

        for model in (SheetRevision, Element, Link, Rule):
            assert count(model, cid) == count(model, ids["project_id"]) > 0
        assert count(Finding, cid) == 0
        assert s.get(Project, cid).copied_from_id == ids["project_id"]
        new_elements = {e.id for e in s.exec(select(Element).where(Element.project_id == cid))}
        for li in s.exec(select(Link).where(Link.project_id == cid)):
            assert li.from_element_id in new_elements and li.to_element_id in new_elements
        old_revs = {
            r.id
            for r in s.exec(
                select(SheetRevision).where(SheetRevision.project_id == ids["project_id"])
            )
        }
        for e in s.exec(select(Element).where(Element.project_id == cid)):
            assert e.sheet_revision_id not in old_revs
    # The copy reviews like the original.
    outcome = asyncio.run(run_review(cid, ["architecture"]))
    assert outcome.new_count == 7
