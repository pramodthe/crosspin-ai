"""Dashboard numbers against a fixture built by hand, so every expected value is known.

The fixture: workspace w1 holds projects p1 ("House") and p2 ("Shed");
workspace w2 holds p3, whose rows must never be counted for w1. Times are
relative to a fixed "now" (mid-month, 12:00 UTC).
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session

import routers.dashboard as dashboard
from index.models import (
    CheckResult,
    CompanyDocument,
    Document,
    Element,
    Finding,
    KnowledgeChunk,
    Lesson,
    Link,
    LlmCall,
    Notice,
    Project,
    Rule,
    RuleList,
    Run,
    Sheet,
    SheetRevision,
    Workspace,
)
from tests import g_support

engine = g_support.engine  # the shared temp-database fixture

NOW = datetime(2025, 12, 14, 12, 0, tzinfo=UTC)


def at(day: int, hour: int = 9, minute: int = 0, second: int = 0) -> datetime:
    """Return a time `day` days from today (negative: before), e.g. at(-3, 10)."""
    base = datetime(NOW.year, NOW.month, NOW.day, tzinfo=UTC) + timedelta(days=day)
    return base + timedelta(hours=hour, minutes=minute, seconds=second)


def _revision(s, project, sheet, doc, revision, read_at, rev_id):
    s.add(
        SheetRevision(
            id=rev_id,
            project_id=project,
            sheet_id=sheet,
            document_id=doc,
            page_index=0,
            discipline="architectural",
            revision=revision,
            status="ready",
            ingested_at=read_at,
        )
    )


def _finding(s, fid, project, number, status, rule_key, created, revs, **more):
    more.setdefault("author_id", "architecture")
    s.add(
        Finding(
            id=fid,
            project_id=project,
            number=number,
            status=status,
            rule_key=rule_key,
            title=f"Title {number}",
            evidence=[{"sheet_revision_id": r, "bbox_pt": [0, 0, 1, 1]} for r in revs],
            created_at=created,
            updated_at=more.get("status_at") or created,
            **more,
        )
    )


@pytest.fixture
def data(engine):
    with Session(engine) as s:
        s.add_all([Workspace(id="w1", name="Practice"), Workspace(id="w2", name="Elsewhere")])
        s.flush()
        s.add_all(
            [
                Project(id="p1", workspace_id="w1", name="House", created_at=at(-20)),
                Project(id="p2", workspace_id="w1", name="Shed", created_at=at(-20)),
                Project(id="p3", workspace_id="w2", name="Other", created_at=at(-20)),
            ]
        )
        s.flush()

        # --- sheets: p1 has A-101 (rev A and B), A-501, S-501; p2 has A-101; p3 has X-1
        docs = {"dA": "p1", "dS": "p1", "dB": "p1", "d2": "p2", "d3": "p3"}
        for doc_id, project in docs.items():
            s.add(
                Document(
                    id=doc_id,
                    project_id=project,
                    blob_url="local://x/a.pdf",
                    file_name="a.pdf",
                    discipline="architectural",
                )
            )
        sheets = {
            "s101": ("p1", "A-101"),
            "s501": ("p1", "A-501"),
            "sS": ("p1", "S-501"),
            "s2": ("p2", "A-101"),
            "s3": ("p3", "X-1"),
        }
        for sheet_id, (project, number) in sheets.items():
            s.add(Sheet(id=sheet_id, project_id=project, discipline="x", sheet_number=number))
        s.flush()
        _revision(s, "p1", "s101", "dA", "A", at(-10), "a101-A")
        _revision(s, "p1", "s501", "dA", "A", at(-10, 9, 1), "a501-A")
        _revision(s, "p1", "sS", "dS", "A", at(-10, 9, 2), "s501-A")
        _revision(s, "p1", "s101", "dB", "B", at(-1, 8), "a101-B")
        _revision(s, "p2", "s2", "d2", "A", at(-5), "shed-A")
        _revision(s, "p3", "s3", "d3", "A", at(-1), "other-A")
        s.flush()
        for i in range(5):
            s.add(Element(id=f"e{i}", project_id="p1", sheet_revision_id="a101-B", type="tag"))
        s.add(Element(id="e-shed", project_id="p2", sheet_revision_id="shed-A", type="tag"))
        s.add(Element(id="e-other", project_id="p3", sheet_revision_id="other-A", type="tag"))
        for i in range(2):
            s.add(
                Link(
                    project_id="p1",
                    from_element_id="e0",
                    to_element_id=f"e{i + 1}",
                    kind="scheduled_by",
                    basis="same_mark",
                )
            )

        # --- rules (each project has its own copy of a rule)
        for project in ("p1", "p2"):
            s.add(RuleList(id=f"rl-{project}", project_id=project, key="arch-core", name="Core",
                           agent_id="architecture"))  # fmt: skip
            s.flush()
            s.add(Rule(project_id=project, rule_list_id=f"rl-{project}",
                       key="arch-core.tag-has-schedule-row",
                       text="Every tag has a schedule row."))  # fmt: skip
        s.add(Rule(project_id="p1", rule_list_id="rl-p1", key="arch-core.reference-resolves",
                   text="Every reference resolves."))  # fmt: skip

        # --- issues
        tag, ref = "arch-core.tag-has-schedule-row", "arch-core.reference-resolves"
        _finding(s, "f1", "p1", 1, "open", tag, at(-3), ["a101-B"], feedback="up", run_id="r1")
        _finding(s, "f2", "p1", 2, "resolved", tag, at(-3), ["a101-A"], feedback="up",
                 status_at=at(-2), status_by="Sam", run_id="r1")  # fmt: skip
        _finding(s, "f3", "p1", 3, "dismissed", tag, at(-3), ["a501-A"], feedback="down",
                 status_at=at(-1), status_by="Sam", run_id="r1")  # fmt: skip
        _finding(s, "f4", "p1", 4, "open", ref, at(0, 11), ["a101-B", "a501-A"])
        _finding(s, "f5", "p1", 5, "resolved", "cross-discipline.mismatch", at(-1, 8, 30),
                 ["a101-B", "a501-A", "s501-A"], author_id="cross-discipline", kind="mismatch",
                 status_at=at(0, 10), status_by="Kim", run_id="r2")  # fmt: skip
        _finding(s, "f6", "p1", 6, "open", None, at(-40), ["s501-A"], author_kind="user",
                 author_id="Sam", kind="manual")  # fmt: skip
        _finding(s, "f7", "p1", 7, "resolved", ref, at(-45), ["a501-A"],
                 status_at=at(-40), status_by="Sam")  # fmt: skip
        _finding(s, "g1", "p2", 1, "open", tag, at(-3), ["shed-A"], feedback="down", run_id="r3")
        _finding(s, "h1", "p3", 1, "open", tag, at(-3), ["other-A"], feedback="down", run_id="r9")

        # --- runs, checks and model requests
        s.add(Run(id="r1", project_id="p1", kind="review", agent_ids=["architecture"],
                  status="finished", started_at=at(-3, 10), finished_at=at(-3, 10, 0, 42),
                  report={"agents": [{"id": "architecture", "findings": 3}]}))  # fmt: skip
        s.add(Run(id="r2", project_id="p1", kind="cross_discipline", agent_ids=["cross-discipline"],
                  status="finished", started_at=at(-1, 8, 30), finished_at=at(-1, 8, 30, 2),
                  report={"agents": [{"id": "cross-discipline", "findings": 1}]}))  # fmt: skip
        s.add(Run(id="r3", project_id="p2", kind="review", agent_ids=["architecture"],
                  status="running", started_at=at(0, 11, 30)))  # fmt: skip
        s.add(Run(id="r9", project_id="p3", kind="review", agent_ids=["architecture"],
                  status="finished", started_at=at(-1), finished_at=at(-1, 9, 1)))  # fmt: skip
        s.flush()
        for i in range(10):
            status = "not_completed" if i < 2 else "passed"
            s.add(CheckResult(run_id="r1", agent_id="architecture", status=status))
        s.add(CheckResult(run_id="r2", agent_id="cross-discipline", status="flagged"))
        s.add(CheckResult(run_id="r9", agent_id="architecture", status="passed"))
        for _ in range(2):
            s.add(LlmCall(run_id="r1", purpose="judge", model_served="model-a",
                          input_tokens=100, output_tokens=10))  # fmt: skip
        s.add(LlmCall(run_id="r1", purpose="judge", model_served="model-a", status="failed"))
        s.add(LlmCall(run_id="r1", purpose="judge", model_served=None, status="failed"))
        s.add(LlmCall(run_id=None, purpose="chat", model_served="model-a", input_tokens=999))
        s.add(LlmCall(run_id="r9", purpose="judge", model_served="model-z", input_tokens=7))

        # --- notices, company documents, lessons, knowledge
        for notice_id, status, project in (
            ("n1", "approved", "p1"),
            ("n2", "draft", "p1"),
            ("n3", "discarded", "p1"),
            ("n9", "approved", "p3"),
        ):
            s.add(Notice(id=notice_id, project_id=project, to_discipline="structural",
                         subject="s", body="b", status=status, created_at=at(-1, 9),
                         updated_at=at(-1, 10)))  # fmt: skip
        s.add(CompanyDocument(id="c1", project_id="p1", blob_url="local://x/c.md",
                              file_name="practice-qa-checklist.md",
                              created_at=at(-2, 15)))  # fmt: skip
        s.add(CompanyDocument(id="c9", project_id="p3", blob_url="local://x/c.md",
                              file_name="other.md", created_at=at(-2, 15)))  # fmt: skip
        s.add(Lesson(id="l1", workspace_id="w1", project_id="p1", title="Check door tags",
                     body="b", status="accepted", updated_at=at(-1, 11)))  # fmt: skip
        s.add(Lesson(id="l2", workspace_id="w1", title="New one", body="b", status="new"))
        s.add(Lesson(id="l3", workspace_id="w1", title="Old one", body="b", status="archived"))
        s.add(Lesson(id="l9", workspace_id="w2", project_id="p3", title="Theirs", body="b",
                     status="accepted", updated_at=at(-1, 11)))  # fmt: skip
        for chunk_id, workspace, project in (
            ("k1", "w1", "p1"),
            ("k2", None, "p2"),  # indexed before the project had a workspace
            ("k3", "w1", None),  # belongs to the workspace itself
            ("k9", "w2", "p3"),
        ):
            s.add(KnowledgeChunk(id=chunk_id, workspace_id=workspace, project_id=project,
                                 source_kind="lesson", source_id=chunk_id, text="t"))  # fmt: skip
        s.commit()
    return engine


@pytest.fixture
def client(data, monkeypatch):
    from main import app

    monkeypatch.setattr(dashboard, "utcnow", lambda: NOW)
    with TestClient(app) as c:
        yield c


def test_workspace_dashboard_has_the_contract_shape(client):
    d = client.get("/workspaces/w1/dashboard").json()
    assert set(d) == {
        "scope",
        "generated_at",
        "days",
        "totals",
        "issues_by_agent",
        "issues_by_sheet",
        "issues_by_rule",
        "issues_over_time",
        "reviews",
        "model_usage",
        "activity",
    }
    assert (d["scope"], d["days"]) == ("workspace", 30)
    assert datetime.fromisoformat(d["generated_at"]) == NOW
    assert set(d["issues_by_agent"][0]) == {
        "agent_id", "agent_name", "colour", "open", "resolved", "dismissed"
    }  # fmt: skip
    assert set(d["issues_by_sheet"][0]) == {
        "sheet_number", "project_id", "open", "resolved", "dismissed"
    }  # fmt: skip
    assert set(d["issues_by_rule"][0]) == {
        "rule_key", "rule_text", "agent_id", "raised", "resolved", "dismissed",
        "thumbs_up", "thumbs_down",
    }  # fmt: skip
    assert set(d["issues_over_time"][0]) == {"date", "raised", "resolved"}
    assert set(d["reviews"][0]) == {
        "run_id", "project_id", "project_name", "kind", "started_at", "duration_s",
        "checks", "issues", "not_completed", "agent_ids",
    }  # fmt: skip
    assert set(d["model_usage"][0]) == {
        "model", "requests", "input_tokens", "output_tokens", "failed"
    }  # fmt: skip
    assert set(d["activity"][0]) == {"at", "kind", "project_id", "project_name", "text", "actor"}


def test_workspace_totals_add_up_its_projects_only(client):
    totals = client.get("/workspaces/w1/dashboard").json()["totals"]
    assert totals == {
        "projects": 2,
        "sheets": 4,
        "sheet_revisions": 5,
        "elements": 6,
        "links": 2,
        "issues_open": 4,  # f1, f4, f6, g1
        "issues_resolved": 3,  # f2, f5, f7
        "issues_dismissed": 1,  # f3
        "reviews": 3,  # r1, r2, r3
        "knowledge_chunks": 3,  # k1, k2 (through its project), k3 (the workspace's own)
        "lessons": 2,  # the archived one is left out
        "company_documents": 1,
        "notices_drafted": 3,
        "notices_approved": 1,
    }
    other = client.get("/workspaces/w2/dashboard").json()["totals"]
    assert (other["projects"], other["issues_open"], other["reviews"]) == (1, 1, 1)
    assert (other["knowledge_chunks"], other["lessons"], other["notices_approved"]) == (1, 1, 1)


def test_issues_by_agent_sheet_and_rule(client):
    d = client.get("/workspaces/w1/dashboard").json()

    assert d["issues_by_agent"] == [
        {"agent_id": "architecture", "agent_name": "Architecture agent", "colour": "#0891b2",
         "open": 3, "resolved": 2, "dismissed": 1},
        {"agent_id": "cross-discipline", "agent_name": "Cross-discipline check",
         "colour": "#db2777", "open": 0, "resolved": 1, "dismissed": 0},
        {"agent_id": "people", "agent_name": "People", "colour": "#f59e0b",
         "open": 1, "resolved": 0, "dismissed": 0},
    ]  # fmt: skip

    # An issue pinned on several sheets counts on each; two revisions of
    # A-101 are one sheet; p2's A-101 is a different sheet from p1's.
    assert d["issues_by_sheet"] == [
        {"sheet_number": "A-101", "project_id": "p1", "open": 2, "resolved": 2, "dismissed": 0},
        {"sheet_number": "A-501", "project_id": "p1", "open": 1, "resolved": 2, "dismissed": 1},
        {"sheet_number": "S-501", "project_id": "p1", "open": 1, "resolved": 1, "dismissed": 0},
        {"sheet_number": "A-101", "project_id": "p2", "open": 1, "resolved": 0, "dismissed": 0},
    ]

    # Rule quality: the tag rule is noisy (two thumbs down, one dismissed).
    assert d["issues_by_rule"] == [
        {"rule_key": "arch-core.tag-has-schedule-row",
         "rule_text": "Every tag has a schedule row.", "agent_id": "architecture",
         "raised": 4, "resolved": 1, "dismissed": 1, "thumbs_up": 2, "thumbs_down": 2},
        {"rule_key": "arch-core.reference-resolves", "rule_text": "Every reference resolves.",
         "agent_id": "architecture",
         "raised": 2, "resolved": 1, "dismissed": 0, "thumbs_up": 0, "thumbs_down": 0},
        {"rule_key": "cross-discipline.mismatch", "rule_text": None,
         "agent_id": "cross-discipline",
         "raised": 1, "resolved": 1, "dismissed": 0, "thumbs_up": 0, "thumbs_down": 0},
    ]  # fmt: skip


def test_issues_over_time_has_one_entry_per_day_and_days_bounds_it(client):
    series = client.get("/workspaces/w1/dashboard").json()["issues_over_time"]
    assert len(series) == 30
    assert series[0]["date"] == "2025-11-15" and series[-1]["date"] == "2025-12-14"
    busy = {e["date"]: (e["raised"], e["resolved"]) for e in series if e["raised"] or e["resolved"]}
    assert busy == {
        "2025-12-11": (4, 0),  # f1, f2, f3, g1 raised
        "2025-12-12": (0, 1),  # f2 resolved
        "2025-12-13": (1, 0),  # f5 raised (f3 was dismissed that day, which is not "resolved")
        "2025-12-14": (1, 1),  # f4 raised, f5 resolved
    }

    week = client.get("/workspaces/w1/dashboard?days=2").json()
    assert week["days"] == 2
    assert week["issues_over_time"] == [
        {"date": "2025-12-13", "raised": 1, "resolved": 0},
        {"date": "2025-12-14", "raised": 1, "resolved": 1},
    ]
    assert week["totals"]["issues_open"] == 4  # totals are not bounded by `days`

    assert len(client.get("/workspaces/w1/dashboard?days=60").json()["issues_over_time"]) == 60
    assert client.get("/workspaces/w1/dashboard?days=0").status_code == 422
    assert client.get("/workspaces/w1/dashboard?days=500").status_code == 422


def test_reviews_and_model_usage(client):
    d = client.get("/workspaces/w1/dashboard").json()

    assert [r["run_id"] for r in d["reviews"]] == ["r3", "r2", "r1"]  # latest first
    r3, r2, r1 = d["reviews"]
    assert r1 == {
        "run_id": "r1",
        "project_id": "p1",
        "project_name": "House",
        "kind": "review",
        "started_at": at(-3, 10).isoformat(),
        "duration_s": 42.0,
        "checks": 10,
        "issues": 3,  # from the report stored when the run ended
        "not_completed": 2,
        "agent_ids": ["architecture"],
    }
    assert (r2["kind"], r2["checks"], r2["issues"], r2["duration_s"]) == (
        "cross_discipline", 1, 1, 2.0
    )  # fmt: skip
    # Still running: no duration yet; its issues are counted from the issues themselves.
    assert (r3["project_name"], r3["duration_s"], r3["checks"], r3["issues"]) == (
        "Shed", None, 0, 1
    )  # fmt: skip

    # Requests made inside this workspace's runs only: not the chat request
    # with no run, not the other workspace's.
    assert d["model_usage"] == [
        {"model": "model-a", "requests": 3, "input_tokens": 200, "output_tokens": 20, "failed": 1},
        {"model": "unknown", "requests": 1, "input_tokens": 0, "output_tokens": 0, "failed": 1},
    ]


def test_activity_is_newest_first_and_bounded_by_days(client):
    activity = client.get("/workspaces/w1/dashboard").json()["activity"]
    lines = [(a["kind"], a["text"], a["actor"], a["project_name"]) for a in activity]
    assert lines == [
        ("issue_resolved", "Issue 5 resolved: Title 5", "Kim", "House"),
        ("lesson", "Lesson accepted: Check door tags", None, "House"),
        ("notice", "Notice to the structural engineer approved", None, "House"),
        ("issue_dismissed", "Issue 3 dismissed: Title 3", "Sam", "House"),
        ("review", "Cross-discipline check finished: 1 issue", "Cross-discipline check", "House"),
        ("upload", "Revision B of A-101 uploaded", None, "House"),
        ("document", "Company document added: practice-qa-checklist.md", None, "House"),
        ("issue_resolved", "Issue 2 resolved: Title 2", "Sam", "House"),
        ("review", "Review finished: 10 checks, 3 issues", "Architecture agent", "House"),
        ("upload", "Revision A of A-101 uploaded", None, "Shed"),
        ("upload", "Revision A of S-501 uploaded", None, "House"),
        ("upload", "Revision A of A-101 and A-501 uploaded", None, "House"),
    ]
    times = [datetime.fromisoformat(a["at"]) for a in activity]
    assert times == sorted(times, reverse=True)
    assert all(a["project_id"] in ("p1", "p2") for a in activity)

    recent = client.get("/workspaces/w1/dashboard?days=2").json()["activity"]
    assert [a["text"] for a in recent] == [line[1] for line in lines[:6]]  # recent window


def test_project_dashboard_covers_one_project(client):
    d = client.get("/projects/p1/dashboard").json()
    assert d["scope"] == "project"
    assert d["totals"] == {
        "projects": 1,
        "sheets": 3,
        "sheet_revisions": 4,
        "elements": 5,
        "links": 2,
        "issues_open": 3,
        "issues_resolved": 3,
        "issues_dismissed": 1,
        "reviews": 2,
        "knowledge_chunks": 1,
        "lessons": 1,  # only the lesson first seen in this project
        "company_documents": 1,
        "notices_drafted": 3,
        "notices_approved": 1,
    }
    assert [r["run_id"] for r in d["reviews"]] == ["r2", "r1"]
    assert {s["project_id"] for s in d["issues_by_sheet"]} == {"p1"}
    assert d["issues_by_rule"][0]["raised"] == 3  # g1 belongs to p2

    shed = client.get("/projects/p2/dashboard").json()
    assert (shed["totals"]["issues_open"], shed["totals"]["knowledge_chunks"]) == (1, 1)
    assert shed["model_usage"] == [] and [a["kind"] for a in shed["activity"]] == ["upload"]


def test_empty_scopes_return_zeros_and_unknown_ids_are_404(client, data):
    with Session(data) as s:
        s.add(Workspace(id="w-empty", name="New"))
        s.add(Project(id="p-empty", name="New project"))
        s.commit()
    for path in ("/workspaces/w-empty/dashboard", "/projects/p-empty/dashboard"):
        d = client.get(path).json()
        counted = {k: v for k, v in d["totals"].items() if v}
        assert counted == ({"projects": 1} if "projects/" in path else {})
        for name in ("issues_by_agent", "issues_by_sheet", "issues_by_rule", "reviews",
                     "model_usage", "activity"):  # fmt: skip
            assert d[name] == []
        assert len(d["issues_over_time"]) == 30
        assert not any(e["raised"] or e["resolved"] for e in d["issues_over_time"])
    assert client.get("/workspaces/nope/dashboard").status_code == 404
    assert client.get("/projects/nope/dashboard").status_code == 404


def test_the_number_of_queries_does_not_grow_with_the_data(client, data):
    def count_queries(path: str) -> int:
        seen = []

        def record(_conn, _cursor, statement, *_rest):
            seen.append(statement)

        event.listen(data, "before_cursor_execute", record)
        try:
            assert client.get(path).status_code == 200
        finally:
            event.remove(data, "before_cursor_execute", record)
        return sum(1 for s in seen if s.lstrip().upper().startswith("SELECT"))

    before = count_queries("/workspaces/w1/dashboard")
    with Session(data) as s:  # ten more projects, each with a run and an issue
        for i in range(10):
            s.add(Project(id=f"x{i}", workspace_id="w1", name=f"Extra {i}"))
            s.flush()
            s.add(Run(id=f"xr{i}", project_id=f"x{i}", status="finished", finished_at=at(0, 1)))
            s.add(Finding(project_id=f"x{i}", author_id="architecture", title="t", run_id=f"xr{i}"))
        s.commit()
    after = count_queries("/workspaces/w1/dashboard")
    assert after == before  # no query per project, per run or per issue
    assert after <= 25
