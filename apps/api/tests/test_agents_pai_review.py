"""Reviewers as Pydantic AI agents: tools, guards, limits and reports (scripted model)."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from agents.events import EventSink, event_dict
from agents.review import run_review
from agents.wording import check_wording
from company.rules_from_docs import ingest_company_document
from index.models import Element, Finding, LlmCall, Rule
from tests import g_support, pai_support
from tests.g_support import mini_set
from tests.test_checks_cross_discipline import build, fake_compare  # noqa: F401 - fixture
from tests.test_company_rules import CHECKLIST
from tests.test_routers_agents_stream import _custom, _run, assert_valid_order

engine = g_support.engine  # the shared temp-database fixture
scripted = pai_support.scripted

# Issues the lookup rules raise on the mini set (see tests/g_support.mini_set).
LOOKUP_ISSUES = 7


@pytest.fixture
def client(engine):
    from main import app

    with TestClient(app) as c:
        yield c


def _element(engine, project_id: str, **where) -> str:
    with Session(engine) as s:
        query = select(Element).where(Element.project_id == project_id)
        for key, value in where.items():
            query = query.where(getattr(Element, key) == value)
        return s.exec(query).first().id


def _steps(events: list[dict], agent_id: str) -> list[dict]:
    return [s for s in _custom(events, "agent.step") if s["agentId"] == agent_id]


def _final_status(steps: list[dict]) -> dict[str, str]:
    last: dict[str, str] = {}
    for s in steps:
        last[s["step"]] = s["status"]
    return last


async def _company_rules(project_id: str) -> list[Rule]:
    await ingest_company_document(project_id, "local://x/qa.md", "qa.md", CHECKLIST)
    from db import session_scope

    with session_scope() as session:
        rules = list(session.exec(select(Rule).where(Rule.source_document_id.is_not(None))))
        for rule in rules:
            rule.confirmed = True
            session.add(rule)
        session.flush()
        return [(r.key, r.kind, r.text) for r in rules]


def test_a_review_delegates_to_reviewers_that_use_their_tools(client, engine, scripted):
    import asyncio

    with Session(engine) as s:
        ids = mini_set(s)
    pid = ids["project_id"]
    company = asyncio.run(_company_rules(pid))
    date_rule = next(key for key, kind, _ in company if kind == "lookup")
    w1_row = ids["row_w1"]
    reference = _element(engine, pid, type="reference", text="1/A-201")
    model = scripted(
        {
            "coordinator": [
                {"tools": [("start_review", {"agent_ids": ["architecture", "company-assistant"]})]},
                {"text": "The reviewers raised their issues; issue 1 is the first."},
            ],
            "architecture": [
                {"tools": [("run_rule_checks", {})]},
                {
                    "tools": [
                        (
                            "raise_issue",
                            {
                                "title": "W1 schedule row gives no frame material",
                                "explanation": "The W1 row on A-501 has a width and height but "
                                "no frame material.",
                                "evidence_element_ids": [w1_row],
                                "next_step": "Add the frame material to the W1 row.",
                            },
                        )
                    ]
                },
                {
                    "report": {
                        "summary": "Ran my rules; one observation of my own.",
                        "issues_raised": [8],
                    }
                },
            ],
            "company-assistant": [
                {"tools": [("run_rule_checks", {})]},
                {
                    "tools": [
                        (
                            "raise_issue",
                            {
                                "title": "Reference 1/A-201 to check against the checklist",
                                "explanation": "Reference 1/A-201 on A-101 has no date beside it.",
                                "evidence_element_ids": [reference],
                                "next_step": "Check the reference against the checklist line.",
                                "rule_key": date_rule,
                            },
                        )
                    ]
                },
                {"report": {"summary": "Checked the practice checklist rules."}},
            ],
        }
    )
    events = _run(client, pid, "Check this set before I issue it")
    assert_valid_order(events)
    assert [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"] == ["start_review"]

    # Each reviewer ran as its own agent run, with its own tools.
    for agent_id in ("architecture", "company-assistant"):
        assert model.seen[agent_id], agent_id
        _messages, info = model.seen[agent_id][0]
        names = [t.name for t in info.function_tools]
        assert "run_rule_checks" in names and "raise_issue" in names and "start_review" not in names
    arch_returns = dict(model.returns["architecture"])
    summary = arch_returns["run_rule_checks"]
    assert len(summary["rules"]) == 9 and summary["issues_total"] == LOOKUP_ISSUES
    assert summary["judged_rules"][0]["rule_key"] == "arch-core.wet-areas-waterproofing"
    assert arch_returns["raise_issue"]["created"] is True

    # Every tool call is a step on the agent's work card, and every step ends.
    arch = _steps(events, "architecture")
    labels = [s["label"] for s in arch if s["status"] == "done"]
    assert labels[0] == "Read the element index"
    assert f"Ran 9 lookup rules: {LOOKUP_ISSUES} issues" in labels
    number = arch_returns["raise_issue"]["issue"]
    assert f"Raised issue {number}: W1 schedule row gives no frame material" in labels
    assert labels[-1].startswith("Report:")
    for agent_id in ("architecture", "company-assistant"):
        assert set(_final_status(_steps(events, agent_id)).values()) == {"done"}, agent_id

    # Issues stream as they are stored; the agent's own one is an observation.
    created = {f["title"]: f for f in _custom(events, "finding.created")}
    observation = created["W1 schedule row gives no frame material"]
    assert observation["kind"] == "observation" and observation["confidence"] == 0.6
    assert (
        observation["rule_key"] == "architecture.observation" and not observation["low_confidence"]
    )
    assert "own observation" in observation["body"] and observation["recommendation"]
    tied = next(
        f
        for f in created.values()
        if f["author_id"] == "company-assistant"
        and f["kind"] == "rule"
        and f["rule_key"] == date_rule
        and "Reference" in f["title"]
    )
    assert tied["source_quote"] and "Check A-101 against qa.md" in tied["title"]
    assert all(check_wording(f["body"]) == [] for f in created.values())

    # The report counts what ran and keeps each reviewer's own report.
    report = _custom(events, "run.report")[0]
    assert report["status"] == "finished"
    by_agent = {a["id"]: a for a in report["agents"]}
    assert by_agent["architecture"]["checks_done"] == by_agent["architecture"]["checks_total"]
    reasons = {(n["rule_key"], n["reason"]) for n in report["not_completed"]}
    assert (
        "arch-core.wet-areas-waterproofing",
        "not judged: the agent finished without judging it",
    ) in reasons
    agent_reports = report["agent_reports"]
    assert agent_reports["architecture"]["status"] == "finished"
    assert agent_reports["architecture"]["issues_raised"] == [observation["number"]]
    assert agent_reports["architecture"]["model_requests"] == 3
    assert agent_reports["company-assistant"]["issues_raised"] == [tied["number"]]
    # The coordinator heard what each reviewer said.
    result = json.loads(next(e["content"] for e in events if e["type"] == "TOOL_CALL_RESULT"))
    assert {r["agent_id"] for r in result["reviewer_reports"]} == {
        "architecture",
        "company-assistant",
    }

    # Every reviewer response is a model request of this run.
    with Session(engine) as s:
        rows = s.exec(select(LlmCall).where(LlmCall.run_id == report["run_id"])).all()
    purposes = sorted(r.purpose for r in rows)
    assert purposes == ["agent:architecture"] * 3 + ["agent:company-assistant"] * 3
    assert all(r.model_served == pai_support.MODEL_NAME and r.output_tokens > 0 for r in rows)
    assert report["models"] == [{"model": pai_support.MODEL_NAME, "count": 6}]


async def test_raise_issue_refuses_unknown_evidence_compliance_wording_and_too_many(
    engine, scripted
):
    with Session(engine) as s:
        ids = mini_set(s)
        builder = ids["builder"]
        old = builder.sheet("A-101", "architectural", revision="0", current=False, minutes=-5)
        stale = builder.el(old, "tag", [10, 10, 20, 20], tag="W9", tag_kind="window").id
        s.commit()
    pid = ids["project_id"]
    gridline = _element(engine, pid, type="gridline", tag="1")
    living = _element(engine, pid, type="note", text="LIVING")
    north = _element(engine, pid, type="note", text="NORTH ELEVATION")
    ok = {"explanation": "Seen on the sheet.", "next_step": "Check it."}
    raises = [
        {"title": "Unknown", "evidence_element_ids": ["not-an-element"], **ok},
        {"title": "Old revision", "evidence_element_ids": [stale], **ok},
        {"title": "A-101 is compliant", "evidence_element_ids": [gridline], **ok},
        {"title": "D4 again", "evidence_element_ids": [ids["d4"]], **ok},
        {"title": "Not my rule", "evidence_element_ids": [gridline], "rule_key": "x.y", **ok},
        {"title": "Grid 1 has no bubble", "evidence_element_ids": [gridline], **ok},
        {"title": "Room label LIVING has no area", "evidence_element_ids": [living], **ok},
        {"title": "North elevation has no level", "evidence_element_ids": [north], **ok},
        {"title": "One too many", "evidence_element_ids": [ids["w2"]], **ok},
    ]
    model = scripted(
        {
            "architecture": [{"tools": [("run_rule_checks", {})]}]
            + [{"tools": [("raise_issue", args)]} for args in raises]
        }
    )
    sink = EventSink(record=True)
    outcome = await run_review(pid, ["architecture"], None, sink)
    answers = [r for name, r in model.returns["architecture"] if name == "raise_issue"]
    errors = [a.get("error", "") for a in answers]
    assert "not elements of a current sheet" in errors[0] and "not-an-element" in errors[0]
    assert "not elements of a current sheet" in errors[1]  # an earlier revision does not count
    assert "claims" in errors[2] and "compliant" in errors[2]
    assert "already pinned on these elements" in errors[3]  # the lookup rule raised D4
    assert "not one of your rules" in errors[4]
    assert [a.get("created") for a in answers[5:8]] == [True, True, True]
    assert "at most 3 issues" in errors[8]
    with Session(engine) as s:
        observations = s.exec(select(Finding).where(Finding.kind == "observation")).all()
    assert len(observations) == 3
    assert {f.rule_key for f in observations} == {"architecture.observation"}
    assert all(f.confidence <= 0.7 and f.run_id == outcome.run_id for f in observations)
    assert len(outcome.findings) == LOOKUP_ISSUES + 3
    refused = [
        event_dict(e)["value"]
        for e in sink.history
        if event_dict(e).get("name") == "agent.step" and event_dict(e)["value"]["status"] == "done"
    ]
    assert sum(s["label"] == "Raising an issue: not done" for s in refused) == 6


async def test_a_looping_reviewer_is_stopped_and_its_issues_stay(engine, scripted):
    with Session(engine) as s:
        ids = mini_set(s)
    loop = [{"tools": [("get_schedule", {"kind": "window"})]} for _ in range(40)]
    scripted({"architecture": [{"tools": [("run_rule_checks", {})]}, *loop]})
    sink = EventSink(record=True)
    outcome = await run_review(ids["project_id"], ["architecture"], None, sink)
    report = outcome.report
    assert report["status"] == "finished" and len(outcome.findings) == LOOKUP_ISSUES
    mine = report["agent_reports"]["architecture"]
    assert mine["status"] == "stopped" and mine["model_requests"] == 25
    assert "limit of 25 model requests" in mine["summary"]
    assert mine["checks_not_completed"]  # the judged rule, on each sheet it applies to
    reasons = {n["reason"] for n in report["not_completed"]}
    assert reasons == {"not judged: the agent stopped at its limit of 25 model requests"}
    agent = report["agents"][0]
    assert agent["checks_done"] == agent["checks_total"] and agent["findings"] == LOOKUP_ISSUES


async def test_lookup_rules_the_agent_never_ran_are_run_by_the_engine(engine, scripted):
    with Session(engine) as s:
        ids = mini_set(s)
    loop = [{"tools": [("get_sheet_text", {"sheet_number": "A-101"})]} for _ in range(40)]
    scripted({"architecture": loop})
    sink = EventSink(record=True)
    outcome = await run_review(ids["project_id"], ["architecture"], None, sink)
    assert len(outcome.findings) == LOOKUP_ISSUES  # the code checks never depend on the model
    steps = [
        event_dict(e)["value"]["label"]
        for e in sink.history
        if event_dict(e).get("name") == "agent.step"
    ]
    assert f"The rule engine ran 9 lookup rules it did not reach: {LOOKUP_ISSUES} issues" in steps
    assert "Read the title block and notes of A-101" in steps
    presence = [
        event_dict(e)["value"]
        for e in sink.history
        if event_dict(e).get("name") == "agent.presence"
    ]
    assert any(p["sheetRevisionId"] == ids["a101"] for p in presence)


async def test_judge_rule_records_each_sheet_and_offline_is_not_completed(engine, scripted):
    with Session(engine) as s:
        ids = mini_set(s)
    model = scripted(
        {
            "architecture": [
                {"tools": [("run_rule_checks", {})]},
                {"tools": [("judge_rule", {"rule_key": "arch-core.wet-areas-waterproofing"})]},
                {"tools": [("judge_rule", {"rule_key": "arch-core.tag-has-schedule-row"})]},
            ]
        }
    )
    outcome = await run_review(ids["project_id"], ["architecture"], None, EventSink())
    answers = dict(model.returns["architecture"])
    judged = [r for name, r in model.returns["architecture"] if name == "judge_rule"]
    assert (
        judged[0]["not_completed"] == len(judged[0]["sheets"]) >= 1
    )  # the model client is offline
    assert {s["reason"] for s in judged[0]["sheets"]} == {"model service offline"}
    assert "is a lookup rule" in judged[1]["error"]
    assert answers["run_rule_checks"]["judged_rules"]  # listed before it was judged
    reasons = {n["reason"] for n in outcome.report["not_completed"]}
    assert reasons == {"model service offline"}


async def test_the_cross_discipline_agent_checks_revisions(engine, scripted, fake_compare):  # noqa: F811
    with Session(engine) as s:
        ids = build(s)
    fake_compare.update(changes=ids["changes"], a101={ids["a101_b"]})
    model = scripted(
        {
            "cross-discipline": [
                {"tools": [("check_revisions", {})]},
                {"tools": [("check_revisions", {})]},
                {"report": {"summary": "W3 changed; lintel L3 on S-501 needs a look."}},
            ]
        }
    )
    sink = EventSink(record=True)
    outcome = await run_review(ids["pid"], ["cross-discipline"], None, sink)
    first, second = [
        r for name, r in model.returns["cross-discipline"] if name == "check_revisions"
    ]
    assert [i["kind"] for i in first["issues"]] == ["mismatch"] and len(first["notices"]) == 1
    assert "already ran" in second["note"]
    assert len(outcome.findings) == 1 and len(outcome.notices) == 1
    names = [event_dict(e).get("name") for e in sink.history]
    assert "notice.drafted" in names and "changes.detected" in names
    labels = [
        event_dict(e)["value"]["label"]
        for e in sink.history
        if event_dict(e).get("name") == "agent.step"
    ]
    assert "Compared 2 revisions and followed links: 1 issue, 1 notice drafted" in labels
    assert outcome.report["agent_reports"]["cross-discipline"]["summary"].startswith("W3 changed")
