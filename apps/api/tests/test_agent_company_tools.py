"""The company knowledge tools: what they return, their caps, guards and events."""

import pytest
from sqlmodel import Session

from agents.config import SERVER_ACTIONS, get_agent, get_agent_configs
from agents.events import EventSink, event_dict
from agents.review import describe_tool_call
from agents.tools import TOOLS, TurnContext, execute_tool
from index.models import Project
from tests import g_support
from tests.agent_company_support import add_document, company_library, ensure_workspace
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture

COMPANY_TOOLS = ("search_company_knowledge", "company_context", "past_review_patterns")
GROUPS = ("matched", "requirements", "standards", "details", "products", "past_issues", "other")


@pytest.fixture
def project(engine) -> str:
    with Session(engine) as s:
        ids = mini_set(s)
        ensure_workspace(s, "w1")
        p = s.get(Project, ids["project_id"])
        p.workspace_id = "w1"
        s.add(p)
        company_library(s, "w1")
        s.commit()
    return ids["project_id"]


def _ctx(project_id: str, agent: str = "coordinator", review=None) -> TurnContext:
    return TurnContext(
        project_id=project_id, sink=EventSink(record=True), agent=get_agent(agent), review=review
    )


def _cited(ctx: TurnContext) -> list[dict]:
    out = []
    for event in ctx.sink.history:
        data = event_dict(event)
        if data.get("name") == "knowledge.cited":
            out.append(data["value"])
    return out


def _check_source(source: dict) -> None:
    assert source["document"] and source["page"] >= 1 and source["line"] >= 1
    assert 0 < len(source["quoted_text"]) <= 300


def test_the_tools_are_registered_read_only_and_given_to_all_four_agents():
    for name in COMPANY_TOOLS:
        spec = TOOLS[name]
        assert spec.kind == "server" and spec.writes == frozenset()
        assert name in SERVER_ACTIONS
        assert "unconfirmed" not in spec.description and "page" in spec.description
        for agent in get_agent_configs().values():
            assert name in agent.actions.server, (agent.id, name)
    types = TOOLS["search_company_knowledge"].parameters["properties"]["types"]["items"]["enum"]
    assert {"requirement", "clause", "detail", "issue_pattern", "element_type"} <= set(types)
    assert "company_entity_ids" in TOOLS["raise_issue"].parameters["properties"]


async def test_search_company_knowledge_quotes_passages_with_their_entities(project):
    ctx = _ctx(project)
    result = await execute_tool(ctx, "search_company_knowledge", {"query": "window schedule"})
    assert result["query"] == "window schedule" and result["count"] >= 1
    first = result["passages"][0]
    assert (first["document"], first["page"], first["line"]) == ("qa.md", 1, 3)
    assert first["source"] == "qa.md, line 3" and first["document_kind"] == "standard"
    assert first["quoted_text"] == "1. Every window tag shall appear in the window schedule."
    assert {"Window", "Office QA checklist QA-04, clause 1"} <= {
        e["name"] for e in first["entities"]
    }
    # No confirmed or unconfirmed status any more: a quote is its own evidence.
    assert all(set(e) == {"id", "type", "name"} for e in first["entities"])
    assert all(set(r) == {"from", "relation", "to"} for r in first["related"])
    for passage in result["passages"]:
        assert passage["document"] and passage["page"] >= 1 and passage["line"] >= 1
        assert len(passage["quoted_text"]) <= 300
    assert "unconfirmed" not in str(result)
    assert result["past_comments"] == []  # this library has no past reviews
    # The chat shows the citations: passages, then entities the question names.
    cited = _cited(ctx)
    assert len(cited) == 1 and cited[0]["query"] == "window schedule"
    hits = cited[0]["hits"]
    assert 1 <= len(hits) <= 8
    assert {h["source_kind"] for h in hits} <= {"company_document", "company_entity"}
    assert hits[0]["source_kind"] == "company_document"
    assert hits[0]["meta"]["document_id"] and hits[0]["meta"]["line"] == 3
    entity_hits = [h for h in hits if h["source_kind"] == "company_entity"]
    for h in entity_hits:
        assert h["meta"]["file_name"] and h["meta"]["page"] >= 1 and h["meta"]["line"] >= 1
        assert h["meta"]["confirmed"] is False and len(h["text"]) <= 300


async def test_search_company_knowledge_narrows_by_type_and_refuses_unknown_types(project):
    ctx = _ctx(project)
    result = await execute_tool(
        ctx, "search_company_knowledge", {"query": "lintel", "types": ["detail"]}
    )
    named = [e for p in result["passages"] for e in p["entities"]] + result["entities"]
    assert named and {e["type"] for e in named} == {"detail"}
    assert result["entities"][0]["name"].startswith("TD-14")
    _check_source(result["entities"][0]["source"])
    bad = await execute_tool(
        ctx, "search_company_knowledge", {"query": "lintel", "types": ["drawing"]}
    )
    assert "error" in bad and "types must be among" in bad["error"]
    nothing = await execute_tool(ctx, "search_company_knowledge", {"query": "zebra crossing"})
    assert nothing["count"] == 0 and nothing["passages"] == [] and nothing["entities"] == []


async def test_search_company_knowledge_caps_passages_and_quotes(engine, project):
    long_line = "Every window shall be flashed at the head and sill " + "with care " * 60
    text = "# Window manual\n\n" + "\n".join(f"{n}. {long_line}" for n in range(1, 21))
    with Session(engine) as s:
        add_document(s, "w1", "window-manual.md", text.encode(), "specification")
        s.commit()
    ctx = _ctx(project)
    result = await execute_tool(
        ctx, "search_company_knowledge", {"query": "window flashed at the head and sill"}
    )
    assert len(result["passages"]) == 6
    assert all(len(p["quoted_text"]) <= 300 for p in result["passages"])
    assert any(p["quoted_text"].endswith("…") for p in result["passages"])
    assert all(len(p["entities"]) <= 6 and len(p["related"]) <= 6 for p in result["passages"])
    assert len(result["entities"]) <= 6
    assert len(_cited(ctx)[0]["hits"]) <= 8


async def test_company_context_groups_what_the_company_knows_about_a_tag(project):
    ctx = _ctx(project)
    result = await execute_tool(ctx, "company_context", {"subject": "W1"})
    assert result["subject"] == "W1"
    assert result["about"]["tag"] == "W1" and result["about"]["element_type"] == "window"
    assert [m["name"] for m in result["matched"]] == ["Window"]
    names = {g: [i["name"] for i in result[g]] for g in GROUPS}
    assert "Office QA checklist QA-04, clause 1" in names["requirements"]
    assert "TD-21 Window head flashing" in names["details"]
    assert "Office QA checklist QA-04" in names["standards"]
    past = next(i for i in result["past_issues"] if i["name"].startswith("Lintel not resized"))
    assert past["seen_on_projects"] == 2 and "status" not in past
    assert past["how"].startswith("linked: caused_by")
    for group in GROUPS:
        assert len(result[group]) <= 5
        for item in result[group]:
            assert set(item) >= {"id", "type", "name", "source"} and "status" not in item
            if item["source"] is not None:
                _check_source(item["source"])
    assert result["count"] <= 20 + 5 and result["raised_before"] == []
    assert "unconfirmed" not in str(result)
    cited = _cited(ctx)
    assert len(cited) == 1 and cited[0]["query"] == "W1"
    assert {h["source_kind"] for h in cited[0]["hits"]} == {"company_entity"}
    assert cited[0]["hits"][0]["title"] == "Window (element type)"
    assert len(cited[0]["hits"]) <= 8


async def test_company_context_reads_element_types_words_and_refuses_a_blank_subject(project):
    ctx = _ctx(project)
    lintels = await execute_tool(ctx, "company_context", {"subject": "lintels"})
    assert lintels["about"]["element_type"] == "lintel"
    assert [m["name"] for m in lintels["matched"]] == ["Lintel"]
    assert "TD-14 Lintel over opening up to 2400" in [i["name"] for i in lintels["details"]]
    tagged = await execute_tool(ctx, "company_context", {"subject": "lintel L3"})
    assert tagged["about"]["tag"] == "L3" and tagged["about"]["element_type"] == "lintel"
    unknown = await execute_tool(ctx, "company_context", {"subject": "zebra crossing"})
    assert unknown["count"] == 0 and unknown["matched"] == []
    blank = await execute_tool(ctx, "company_context", {"subject": "  "})
    assert "error" in blank


async def test_a_reviewer_reads_the_tools_on_its_work_card_without_chat_citations(project):
    class Steps:
        def __init__(self):
            self.done = []

        def tool_started(self, name, args):
            return name

        def tool_finished(self, step, name, args, result):
            self.done.append(describe_tool_call(name, args, result))

    steps = Steps()
    ctx = _ctx(project, agent="architecture", review=steps)
    result = await execute_tool(ctx, "company_context", {"subject": "W1"})
    assert result["matched"]
    await execute_tool(ctx, "search_company_knowledge", {"query": "lintel not resized"})
    assert _cited(ctx) == []  # a reviewer's reads show on its card, not in the chat
    labels = [label for label, _detail in steps.done]
    assert labels[0].startswith("Read the company knowledge about W1:")
    assert labels[1].startswith("Searched the company knowledge for “lintel not resized”:")
    assert "past issue" in steps.done[0][1]


async def test_the_tools_say_nothing_is_stored_for_a_project_with_no_company_knowledge(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        s.commit()
    ctx = _ctx(ids["project_id"])
    found = await execute_tool(ctx, "search_company_knowledge", {"query": "window schedule"})
    assert found["count"] == 0
    about = await execute_tool(ctx, "company_context", {"subject": "W1"})
    assert about["count"] == 0 and about["about"]["element_type"] == "window"
    assert [c["hits"] for c in _cited(ctx)] == [[], []]
