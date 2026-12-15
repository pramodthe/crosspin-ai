"""The Pydantic AI agents use the company knowledge tools (scripted model, no network)."""

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.messages import ToolReturnPart
from sqlmodel import Session

from agents.config import get_agent_configs
from agents.events import EventSink, event_dict
from agents.factory import build_agent, registered_tools
from agents.review import run_review
from agents.wording import check_wording
from index.models import Finding, Project
from tests import g_support, pai_support
from tests.agent_company_support import demo_pack, ensure_workspace, past_reviews
from tests.g_support import mini_set
from tests.test_agents_pai_coordinator import _post
from tests.test_routers_agents_stream import _custom, assert_valid_order

engine = g_support.engine  # the shared temp-database fixture
scripted = pai_support.scripted


@pytest.fixture
def demo(engine) -> dict:
    with Session(engine) as s:
        ids = mini_set(s)
        ensure_workspace(s, "w1")
        project = s.get(Project, ids["project_id"])
        project.workspace_id = "w1"
        s.add(project)
        docs = demo_pack(s, "w1")
        s.commit()
    return {"project_id": ids["project_id"], "docs": docs, "ids": ids}


@pytest.fixture
def client(engine):
    from main import app

    with TestClient(app) as c:
        yield c


def test_every_agent_is_offered_the_company_tools():
    for cfg in get_agent_configs().values():
        tools = registered_tools(build_agent(cfg))
        assert {"search_company_knowledge", "company_context"} <= set(tools), cfg.id


def test_the_coordinator_answers_a_standards_question_with_quoted_citations(client, demo, scripted):
    question = "What does our standard say about wet-area set-downs?"
    model = scripted(
        {
            "coordinator": [
                {"tools": [("search_company_knowledge", {"query": "wet area set-downs"})]},
                {"tools": [("company_context", {"subject": "wet area"})]},
                {
                    "text": 'Your checklist, office-qa-checklist.md, line 11: "6. Wet area '
                    'set-downs must be shown on the floor plan and in the typical details."'
                },
            ]
        }
    )
    events = _post(client, demo["project_id"], [{"role": "user", "content": question}])
    assert_valid_order(events)
    starts = [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]
    assert starts == ["search_company_knowledge", "company_context"]
    # The model saw the tools and their results: passages with document, page and line.
    offered = {t.name for t in model.seen["coordinator"][0][1].function_tools}
    assert {"search_company_knowledge", "company_context"} <= offered
    results = dict(model.returns["coordinator"])
    passages = results["search_company_knowledge"]["passages"]
    assert any("6. Wet area set-downs must be shown" in p["quoted_text"] for p in passages)
    assert all(p["document"] and p["line"] >= 1 for p in passages)
    about = results["company_context"]
    assert (
        about["matched"][0]["name"] == "Wet area" and about["matched"][0]["type"] == "element_type"
    )
    # What the past reviews raised about wet areas, as the reviewers wrote it.
    raised = about["raised_before"]
    assert raised and "aterproofing" in raised[0]["title"]
    assert raised[0]["examples"] and "same voice" in about["note"]
    assert "unconfirmed" not in str(results)
    # Two citation events, one per tool, with company sources only.
    cited = _custom(events, "knowledge.cited")
    assert [c["query"] for c in cited] == ["wet area set-downs", "wet area"]
    kinds = {h["source_kind"] for c in cited for h in c["hits"]}
    assert kinds <= {"company_document", "company_entity", "review_comment"}
    assert {"company_entity", "review_comment"} <= kinds
    text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "line 11" in text and check_wording(text) == []


async def test_a_reviewer_cites_company_knowledge_on_an_issue_it_raises(engine, demo, scripted):
    pid, ids = demo["project_id"], demo["ids"]
    chosen: dict = {}

    def raise_with_past_issue(messages, info):
        # Name the requirement company_context returned for W2.
        about = next(r for name, r in model.returns["architecture"] if name == "company_context")
        chosen["id"] = about["requirements"][0]["id"]
        chosen["name"] = about["requirements"][0]["name"]
        return {
            "tools": [
                (
                    "raise_issue",
                    {
                        "title": "W2 opening reads 1500 on the plan",
                        "explanation": "The dimension on A-101 reads 1500 mm for W2. The "
                        "office checklist asks for every window to be scheduled.",
                        "evidence_element_ids": [ids["w2"]],
                        "next_step": "Check the lintel over W2 with the engineer.",
                        "company_entity_ids": [chosen["id"]],
                    },
                )
            ]
        }

    model = scripted(
        {
            "architecture": [
                {"tools": [("company_context", {"subject": "W2"})]},
                raise_with_past_issue,
                {
                    "tools": [
                        (
                            "raise_issue",
                            {
                                "title": "W1 opening",
                                "explanation": "Seen on A-101.",
                                "evidence_element_ids": [ids["row_w1"]],
                                "next_step": "Check it.",
                                "company_entity_ids": ["not-a-company-entity"],
                            },
                        )
                    ]
                },
                {"report": {"summary": "Raised one issue about W2.", "issues_raised": []}},
            ]
        }
    )
    sink = EventSink(record=True)
    outcome = await run_review(pid, ["architecture"], None, sink)
    answers = [r for name, r in model.returns["architecture"] if name == "raise_issue"]
    assert answers[0]["created"] is True and answers[0]["cited"][0] == chosen["name"]
    assert "not company knowledge this project uses" in answers[1]["error"]

    issue = next(f for f in outcome.findings if f["title"].startswith("W2 opening"))
    top = issue["company_citations"][0]
    assert top["entity_id"] == chosen["id"] and top["entity_type"] in ("clause", "requirement")
    assert top["document"].endswith((".md", ".pdf")) and top["line"] >= 1
    assert "Company knowledge" not in issue["body"] and check_wording(issue["body"]) == []
    assert "unconfirmed" not in issue["body"]
    assert len(issue["company_citations"]) <= 5
    with Session(engine) as s:
        assert s.get(Finding, issue["id"]).kind == "observation"
    cited = [
        event_dict(e)["value"]
        for e in sink.history
        if event_dict(e).get("name") == "knowledge.cited"
    ]
    assert any(c.get("finding_id") == issue["id"] for c in cited)
    steps = [
        event_dict(e)["value"]["label"]
        for e in sink.history
        if event_dict(e).get("name") == "agent.step"
    ]
    assert any(label.startswith("Read the company knowledge about W2:") for label in steps)


async def test_a_reviewers_brief_names_the_company_sources_it_may_read(engine, demo, scripted):
    model = scripted({"company-assistant": [{"report": {"summary": "Nothing to add."}}]})
    await run_review(demo["project_id"], ["company-assistant", "architecture"])
    first = model.seen["architecture"][0][0][0].parts[-1].content
    assert "This project uses 6 company knowledge sources" in first
    assert "company_context and search_company_knowledge read them" in first
    assert "Past reviews this project uses flag " in first


@pytest.fixture
def reviewed(engine) -> dict:
    # The mini set in w1 with the made-up past reviews, the judged waterproofing
    # check switched on, and the id of A-101's general notes.
    from sqlmodel import select

    from index.models import Element

    with Session(engine) as s:
        ids = mini_set(s)
        ensure_workspace(s, "w1")
        project = s.get(Project, ids["project_id"])
        project.workspace_id = "w1"
        s.add(project)
        past = past_reviews(s, "w1", judged_on=True)
        notes = s.exec(
            select(Element).where(Element.sheet_revision_id == ids["a101"], Element.type == "note")
        ).all()
        general = next(n.id for n in notes if (n.text or "").startswith("GENERAL NOTES"))
        s.commit()
    return {"project_id": ids["project_id"], "past": past, "notes": general}


async def test_the_company_assistant_writes_in_the_past_reviewers_voice_without_copying(
    engine, reviewed, scripted
):
    example = "Provide waterproofing note to wet areas (AS 3740). Bathroom 2 shows none."
    seen_examples: list[str] = []

    def copy_the_old_job(messages, info):
        # The examples came back from past_review_patterns, in this request's prompt.
        returned = [
            p.content
            for m in messages
            for p in getattr(m, "parts", [])
            if isinstance(p, ToolReturnPart) and p.tool_name == "past_review_patterns"
        ]
        seen_examples.extend(str(r) for r in returned)
        return {
            "tools": [
                (
                    "raise_issue",
                    {
                        "title": "Provide waterproofing note to wet areas. Bathroom 2 on A-103 "
                        "shows none.",
                        "explanation": "As on 3 Ridge Lane, the general notes have no "
                        "waterproofing note.",
                        "evidence_element_ids": [reviewed["notes"]],
                        "next_step": "Provide waterproofing note to wet areas (AS 3740).",
                        "rule_key": "review-patterns.waterproofing",
                    },
                )
            ]
        }

    model = scripted(
        {
            "company-assistant": [
                {"tools": [("past_review_patterns", {"subject": "wet areas"})]},
                copy_the_old_job,
                {
                    "tools": [
                        (
                            "raise_issue",
                            {
                                "title": "Provide waterproofing note to wet areas (AS 3740).",
                                "explanation": "The general notes on A-101 have no "
                                "waterproofing note for the wet areas.",
                                "evidence_element_ids": [reviewed["notes"]],
                                "next_step": "Add waterproofing note to the general notes on "
                                "A-101.",
                                "rule_key": "review-patterns.waterproofing",
                            },
                        )
                    ]
                },
                {"report": {"summary": "Raised one issue about wet areas.", "issues_raised": []}},
            ]
        }
    )
    outcome = await run_review(reviewed["project_id"], ["company-assistant"])

    # The instructions ask for the voice; the examples reached the prompt as quoted data.
    instructions = model.seen["company-assistant"][0][1].instructions
    assert "same voice" in instructions and "never copy the old job" in instructions
    assert seen_examples and example in seen_examples[0]
    patterns = dict(model.returns["company-assistant"])["past_review_patterns"]
    assert patterns["patterns"][0]["title"] == "Waterproofing note missing for wet areas"
    assert "never copy" in patterns["note"]

    # Copying the old job's project and sheet is refused; the rewrite is stored.
    answers = [r for name, r in model.returns["company-assistant"] if name == "raise_issue"]
    assert "copies details of an old job" in answers[0]["error"]
    assert '"3 Ridge Lane"' in answers[0]["error"] and '"A-103"' in answers[0]["error"]
    assert answers[1]["created"] is True
    assert answers[1]["raised_before"][0]["quoted_text"] == example

    issue = next(f for f in outcome.findings if f["number"] == answers[1]["issue"])
    assert issue["title"] == "Provide waterproofing note to wet areas (AS 3740)."
    assert issue["recommendation"] == "Add waterproofing note to the general notes on A-101."
    written = issue["body"].split("\n\n")[0] + issue["title"] + issue["recommendation"]
    for detail in ("3 Ridge Lane", "A-103", "Bathroom 2", "14 Banksia Ct", "A-102"):
        assert detail not in written
    comments = [c for c in issue["company_citations"] if c.get("source_kind") == "review_comment"]
    assert {c["pattern_id"] for c in comments} == {reviewed["past"]["patterns"]["waterproofing"]}
    assert "Raised before" not in issue["body"] and check_wording(issue["body"]) == []


async def test_a_reviewers_brief_counts_the_problems_past_reviews_flag(engine, reviewed, scripted):
    model = scripted({"company-assistant": [{"report": {"summary": "Nothing to add."}}]})
    await run_review(reviewed["project_id"], ["company-assistant"])
    first = model.seen["company-assistant"][0][0][0].parts[-1].content
    assert "Past reviews this project uses flag 4 recurring problems" in first
    assert "past_review_patterns lists them" in first
    rules = dict(model.returns["company-assistant"])
    assert rules == {}  # it went straight to its report; the engine ran its lookup rules
