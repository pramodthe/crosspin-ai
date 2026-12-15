"""Company rule lists in reviews: shared by a workspace's projects, with a per-project opt-out."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from agents.report import scope_statement
from agents.review import run_review
from agents.wording import check_wording
from index.models import CompanyDocument, Finding, Project, Rule, RuleList
from rules.compiler import compile_rule
from rules.out import rule_lists_out
from rules.selection import project_rules
from tests import auth_support, g_support
from tests.agent_company_support import ensure_workspace, switch
from tests.auth_support import bearer, signup
from tests.g_support import Builder, mini_set

engine = g_support.engine  # the shared temp-database fixture
auth_on = auth_support.auth_on

# Each company rule: its text, and the line of the checklist it quotes.
CHECKS = (
    "Every sheet shall show the drawing date in the title block.",
    "Every sheet shall show the scale in the title block.",
)


def _document(s: Session, workspace_id: str, project_id: str | None, name: str) -> str:
    lines = ["# Practice checklist", *[f"{n}. {t}" for n, t in enumerate(CHECKS, 1)]]
    doc = CompanyDocument(
        workspace_id=workspace_id,
        project_id=project_id,
        blob_url=f"local://test/{name}",
        file_name=name,
        kind="standard",
        status="ready",
        text_pages=[{"page": 1, "lines": lines}],
        page_count=1,
    )
    s.add(doc)
    s.flush()
    return doc.id


def _rules(
    s: Session, workspace_id: str, project_id: str | None, doc_id: str, confirmed: bool = True
) -> str:
    # The document's rule list, as the company pipeline stores it.
    compiled = [asyncio.run(compile_rule(text)) for text in CHECKS]
    rule_list = RuleList(
        workspace_id=workspace_id,
        project_id=project_id,
        key=f"company-{doc_id}",
        name="Company: checklist",
        agent_id="company-assistant",
        source="company_document",
    )
    s.add(rule_list)
    s.flush()
    for n, (text, c) in enumerate(zip(CHECKS, compiled, strict=True), start=1):
        s.add(
            Rule(
                workspace_id=workspace_id,
                project_id=project_id,
                rule_list_id=rule_list.id,
                key=f"company-{doc_id[:8]}.{n}",
                text=text,
                kind=c.kind,
                plan=c.plan,
                scope=c.scope,
                finding_template=c.finding_template,
                interpretation=c.interpretation,
                confirmed=confirmed,
                source_document_id=doc_id,
                source_page=1,
                source_quote=f"{n}. {text}",
            )
        )
    s.flush()
    return rule_list.id


@pytest.fixture
def practice(engine) -> dict:
    # Workspace w1: the mini set (p1) and an empty project (p2), a company
    # library checklist, and a checklist uploaded to p1 only. Workspace w2:
    # p3 and its own library checklist.
    with Session(engine) as s:
        ids = mini_set(s)
        ensure_workspace(s, "w1")
        ensure_workspace(s, "w2")
        p1 = s.get(Project, ids["project_id"])
        p1.workspace_id = "w1"
        s.add(p1)
        p2 = Builder(s, "Sibling").project
        p2.workspace_id = "w1"
        p3 = Builder(s, "Stranger").project
        p3.workspace_id = "w2"
        s.add_all([p2, p3])
        s.flush()
        library = _document(s, "w1", None, "library-checklist.md")
        own = _document(s, "w1", p1.id, "p1-checklist.md")
        other = _document(s, "w2", None, "w2-checklist.md")
        out = {
            "p1": p1.id,
            "p2": p2.id,
            "p3": p3.id,
            "library": library,
            "own": own,
            "other": other,
            "library_list": _rules(s, "w1", None, library),
            "own_list": _rules(s, "w1", p1.id, own),
            "other_list": _rules(s, "w2", None, other),
        }
        s.commit()
    return out


def _company_lists(session: Session, project_id: str, **options) -> set[str]:
    selected = project_rules(session, project_id, **options)
    return {rl.id for rl in selected.lists if rl.source == "company_document"}


def test_a_project_uses_its_own_lists_and_its_workspaces_company_lists(engine, practice):
    with Session(engine) as s:
        p1 = project_rules(s, practice["p1"])
        assert _company_lists(s, practice["p1"]) == {practice["library_list"], practice["own_list"]}
        assert p1.is_company(s.get(RuleList, practice["library_list"]))
        assert not p1.is_company(s.get(RuleList, practice["own_list"]))
        assert {rl.key for rl in p1.lists} >= {"arch-core"}  # built-in lists stay
        assert {r.source_document_id for r in p1.rules if r.source_document_id} == {
            practice["library"],
            practice["own"],
        }
        assert set(p1.documents) == {practice["library"], practice["own"]}
        # The sibling shares the library list, never p1's own upload.
        assert _company_lists(s, practice["p2"]) == {practice["library_list"]}
        # Another workspace's company list never appears.
        assert _company_lists(s, practice["p3"]) == {practice["other_list"]}
        assert project_rules(s, "missing").rules == []


def test_switching_a_source_off_leaves_its_rules_out_for_that_project_only(engine, practice):
    with Session(engine) as s:
        switch(s, practice["p1"], practice["library"], enabled=False)
        s.commit()
        assert _company_lists(s, practice["p1"]) == {practice["own_list"]}
        assert _company_lists(s, practice["p2"]) == {practice["library_list"]}
        # The checklist still shows it, greyed: labelled company and switched off.
        shown = rule_lists_out(s, practice["p1"])
        library = next(x for x in shown if x["id"] == practice["library_list"])
        own = next(x for x in shown if x["id"] == practice["own_list"])
        assert (library["scope"], library["source_enabled"]) == ("company", False)
        assert library["source_document_id"] == practice["library"]
        assert all(r["scope"] == "company" and not r["source_enabled"] for r in library["rules"])
        assert (own["scope"], own["source_enabled"]) == ("project", True)
        assert [x["source"] for x in shown][:1] == ["built_in"]
        sibling = next(x for x in rule_lists_out(s, practice["p2"]) if x["scope"] == "company")
        assert sibling["source_enabled"] is True
        assert sibling["rules"][0]["source_document_name"] == "library-checklist.md"


def test_a_review_runs_company_rules_labelled_and_drops_them_when_switched_off(engine, practice):
    p1 = practice["p1"]
    with Session(engine) as s:
        # Keep only the library's rules here.
        for rule in s.exec(select(Rule).where(Rule.rule_list_id == practice["own_list"])):
            s.delete(rule)
        s.flush()
        s.delete(s.get(RuleList, practice["own_list"]))
        s.commit()

    outcome = asyncio.run(run_review(p1, ["company-assistant"]))
    report = outcome.report
    company = [r for r in report["rules"] if r["scope"] == "company"]
    assert len(company) == 2 and report["company_rules"] == 2
    assert "2 of them from your company library" in report["scope_statement"]
    assert check_wording(report["scope_statement"]) == []
    # A-501 has no date and A-501, S-101 and S-501 no scale: the library's rules raised them.
    titles = sorted(f["title"] for f in outcome.findings)
    assert titles and all("against library-checklist.md" in t for t in titles)
    with Session(engine) as s:
        found = s.exec(select(Finding).where(Finding.project_id == p1)).all()
        assert {f.source_document_id for f in found} == {practice["library"]}
        assert all(f.source_quote and f.rule_id for f in found)

    with Session(engine) as s:
        switch(s, p1, practice["library"], enabled=False)
        s.commit()
    again = asyncio.run(run_review(p1, ["company-assistant"]))
    assert again.findings == [] and again.report["company_rules"] == 0
    assert all(r["scope"] == "project" for r in again.report["rules"])
    assert "company library" not in again.report["scope_statement"]


def test_the_scope_statement_counts_company_rules_only_when_there_are_some():
    from index.models import Run

    run = Run(project_id="p", kind="review")
    plan = {"rules": {"a": {"scope": "company"}, "b": {"scope": "project"}, "c": {}}}
    agents = [{"name": "Company assistant"}]
    text = scope_statement(run, plan, {}, agents, [], [], 1)
    assert "against 3 rules, 1 of them from your company library (Company assistant)" in text
    plan = {"rules": {"b": {"scope": "project"}}}
    assert "company library" not in scope_statement(run, plan, {}, agents, [], [], 1)


def test_confirming_or_disabling_a_company_rule_applies_to_every_project(engine, practice):
    from main import app

    with Session(engine) as s:
        rule_id = s.exec(
            select(Rule.id).where(Rule.rule_list_id == practice["library_list"])
        ).first()
    with TestClient(app) as api:
        lists = api.get(f"/projects/{practice['p2']}/rule-lists").json()
        company = next(x for x in lists if x["id"] == practice["library_list"])
        assert company["scope"] == "company" and company["rules"][0]["confirmed"] is True

        changed = api.patch(f"/rules/{rule_id}", json={"enabled": False, "confirmed": False})
        assert changed.status_code == 200
        assert (changed.json()["enabled"], changed.json()["scope"]) == (False, "company")
        for project in ("p1", "p2"):
            shown = api.get(f"/projects/{practice[project]}/rule-lists").json()
            rule = next(r for x in shown for r in x["rules"] if r["id"] == rule_id)
            assert (rule["enabled"], rule["confirmed"]) == (False, False)
        # A rule added to a company list belongs to the workspace, with no dry run.
        added = api.post(
            f"/rule-lists/{practice['library_list']}/rules",
            json={"text": "Every sheet shall show the revision in the title block."},
        )
        assert added.status_code == 200 and added.json()["dry_run_count"] is None
        with Session(engine) as s:
            row = s.get(Rule, added.json()["id"])
            assert (row.project_id, row.workspace_id) == (None, "w1")
        # The agents panel counts the company rules a project's review would run.
        agents = api.get("/agents", params={"project_id": practice["p2"]}).json()
        counts = {a["id"]: a["rule_count"] for a in agents}
        assert counts["company-assistant"] == 1  # one of the two left enabled and confirmed


def test_only_members_of_the_workspace_can_change_a_company_rule(engine, auth_on):
    from main import app

    with TestClient(app) as api:
        owner, stranger = signup(api, "owner@example.com"), signup(api, "other@example.com")
        workspace = owner["workspace"]["id"]
        with Session(engine) as s:
            doc = _document(s, workspace, None, "library.md")
            list_id = _rules(s, workspace, None, doc, confirmed=False)
            rule_id = s.exec(select(Rule.id).where(Rule.rule_list_id == list_id)).first()
            s.commit()
        refused = api.patch(
            f"/rules/{rule_id}", json={"confirmed": True}, headers=bearer(stranger["token"])
        )
        assert refused.status_code == 404
        allowed = api.patch(
            f"/rules/{rule_id}", json={"confirmed": True}, headers=bearer(owner["token"])
        )
        assert allowed.status_code == 200 and allowed.json()["confirmed"] is True
