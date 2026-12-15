"""Each agent is a Pydantic AI agent with exactly the tools its definition lists."""

from dataclasses import replace

import pytest
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.test import TestModel
from sqlmodel import Session, select

import llm.models as models
from agents.config import get_agent, get_agent_configs
from agents.events import EventSink
from agents.factory import ReviewerReport, build_agent, registered_tools
from agents.tools import TOOLS, TurnContext, execute_tool
from config import get_settings
from index.models import Finding, LlmCall
from tests import g_support, pai_support
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture
scripted = pai_support.scripted


def test_every_agent_is_built_with_exactly_its_definitions_tools():
    for cfg in get_agent_configs().values():
        agent = build_agent(cfg)
        assert registered_tools(agent) == cfg.tool_names(), cfg.id
        assert build_agent(cfg) is agent  # built once
        # A registry tool the definition does not list is not registered at all.
        missing = set(TOOLS) - set(cfg.tool_names())
        assert missing and not missing & set(registered_tools(agent)), cfg.id
    coordinator = build_agent(get_agent("coordinator"))
    assert coordinator.output_type is str
    assert build_agent(get_agent("architecture")).output_type is ReviewerReport


async def test_a_tool_not_listed_is_refused_twice_over(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    # The server's own check, for anything that reaches execute_tool directly.
    sink = EventSink(record=True)
    ctx = TurnContext(project_id=ids["project_id"], sink=sink, agent=get_agent("coordinator"))
    refused = await execute_tool(ctx, "raise_issue", {"title": "x"})
    assert "not allowed" in refused["error"] and sink.history == []
    # Review tools need a review run even for an agent that lists them.
    reviewer = TurnContext(project_id=ids["project_id"], sink=sink, agent=get_agent("architecture"))
    outside = await execute_tool(reviewer, "run_rule_checks", {})
    assert "only inside a review run" in outside["error"]


async def test_the_coordinator_model_is_only_offered_its_own_tools(engine, scripted):
    with Session(engine) as s:
        ids = mini_set(s)
    model = scripted(
        {
            "coordinator": [
                {"tools": [("raise_issue", {"title": "t"}), ("create_finding", {"title": "t"})]},
                {"text": "I can't raise issues myself."},
            ]
        }
    )
    sink = EventSink(record=True)
    cfg = get_agent("coordinator")
    ctx = TurnContext(project_id=ids["project_id"], sink=sink, agent=cfg)
    from agents.coordinator import run_turn

    await run_turn(ctx, [{"role": "user", "content": "Raise an issue on D4"}])
    _messages, info = model.seen["coordinator"][0]
    assert [t.name for t in info.function_tools] == cfg.tool_names()
    # Calls to tools the agent does not have never run: the model is told they do not exist.
    answers = dict(model.returns["coordinator"])
    assert "Unknown tool name: 'raise_issue'" in answers["raise_issue"]
    assert "Unknown tool name: 'create_finding'" in answers["create_finding"]
    assert not [e for e in sink.history if type(e).__name__.startswith("ToolCall")]
    with Session(engine) as s:
        assert s.exec(select(Finding)).all() == []


def test_agents_are_offline_without_a_key_and_online_with_a_model(engine):
    assert models.agents_online() is False  # the test fixture has no key
    models.set_model_override(TestModel())
    try:
        assert models.agents_online() is True
        wrapped = models.agent_model("agent:architecture", "run-1")
        assert isinstance(wrapped, models.RecordingModel) and wrapped.run_id == "run-1"
    finally:
        models.set_model_override(None)
    built = models.build_model(replace(get_settings(), llm_provider="openai", llm_api_key="k"))
    assert isinstance(built, OpenAIChatModel) and built.model_name == "auto"
    assert models.model_settings("chat") == {"request_timeout": models.REQUEST_TIMEOUT_S}


async def test_every_model_response_writes_one_llm_call_row(engine, scripted):
    from pydantic_ai.exceptions import ModelConnectionError

    def down(_messages, _info):
        raise ModelConnectionError("scripted-model", "connection reset")

    scripted({"architecture": [{"tools": [("query_elements", {"tag": "W1"})]}, down]})
    model = models.agent_model("agent:architecture", "run-9")
    agent = build_agent(get_agent("architecture"))
    with Session(engine) as s:
        ids = mini_set(s)
    cfg = get_agent("architecture")
    ctx = TurnContext(project_id=ids["project_id"], sink=EventSink(), agent=cfg)
    with pytest.raises(ModelConnectionError):
        await agent.run("Review run run-9.", deps=ctx, model=model)
    with Session(engine) as s:
        rows = s.exec(select(LlmCall).where(LlmCall.run_id == "run-9")).all()
    assert [(r.purpose, r.status) for r in rows] == [
        ("agent:architecture", "ok"),
        ("agent:architecture", "failed"),
    ]
    ok = rows[0]
    assert ok.model_served == pai_support.MODEL_NAME
    assert ok.input_tokens > 0 and ok.output_tokens > 0
    assert ok.latency_ms >= 0 and model.responses == 2
