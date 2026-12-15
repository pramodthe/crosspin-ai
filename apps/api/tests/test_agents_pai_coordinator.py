"""The Coordinator on Pydantic AI, through POST /agents/coordinator/run (scripted model)."""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.exceptions import ModelConnectionError
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from sqlmodel import Session, select

from agents.coordinator import conversation
from agents.wording import check_wording
from index.models import LlmCall
from tests import g_support, pai_support
from tests.g_support import mini_set
from tests.test_routers_agents_stream import _custom, _text, assert_valid_order

engine = g_support.engine  # the shared temp-database fixture
scripted = pai_support.scripted


@pytest.fixture
def client(engine):
    from main import app

    with TestClient(app) as c:
        yield c


def _post(client, project_id, messages, canvas=None):
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [
            {"id": f"m{i}", "role": m["role"], "content": m["content"]}
            for i, m in enumerate(messages)
        ],
        "tools": [],
        "context": [{"description": "canvas_state", "value": json.dumps(canvas or {})}],
        "forwardedProps": {"projectId": project_id, "visitorId": "v1", "displayName": "Sam"},
    }
    events = []
    with client.stream("POST", "/agents/coordinator/run", json=body) as resp:
        assert resp.status_code == 200
        buffer = ""
        for chunk in resp.iter_text():
            buffer += chunk
            while "\n\n" in buffer:
                block, buffer = buffer.split("\n\n", 1)
                if block.startswith("data: "):
                    events.append(json.loads(block[len("data: ") :]))
    return events


def test_text_and_tool_calls_stream_in_ag_ui_order(client, engine, scripted):
    with Session(engine) as s:
        ids = mini_set(s)
    scripted(
        {
            "coordinator": [
                {
                    "tools": [
                        ("canvas_go_to", {"tag": "D4"}),
                        ("get_sheet_text", {"sheet_number": "A-101"}),
                    ]
                },
                {"tools": [("search_knowledge", {"query": "door schedule"})]},
                {"text": "D4 is on A-101 and has no row in the door schedule."},
            ]
        }
    )
    events = _post(client, ids["project_id"], [{"role": "user", "content": "Where is D4?"}])
    assert_valid_order(events)
    starts = [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]
    assert starts == ["canvas_go_to", "get_sheet_text", "search_knowledge"]
    # Browser tools fire and forget with resolved arguments; server tools return a result.
    go = json.loads(next(e["delta"] for e in events if e["type"] == "TOOL_CALL_ARGS"))
    assert go["sheetRevisionId"] == ids["a101"] and go["label"] == "D4"
    results = [e for e in events if e["type"] == "TOOL_CALL_RESULT"]
    assert len(results) == 2 and "quoted_text" in results[0]["content"]
    assert _custom(events, "knowledge.cited")[0]["query"] == "door schedule"
    # The first piece of text arrives with the part itself, the rest as deltas.
    assert _text(events) == "D4 is on A-101 and has no row in the door schedule."
    first_text = next(i for i, e in enumerate(events) if e["type"] == "TEXT_MESSAGE_START")
    last_tool = max(i for i, e in enumerate(events) if e["type"].startswith("TOOL_CALL"))
    assert last_tool < first_text
    # One llm_call row per model response, with the served model and tokens.
    with Session(engine) as s:
        rows = s.exec(select(LlmCall).where(LlmCall.purpose == "agent:coordinator")).all()
    assert len(rows) == 3 and all(r.status == "ok" and r.run_id is None for r in rows)
    assert all(r.model_served == pai_support.MODEL_NAME and r.input_tokens > 0 for r in rows)


def test_earlier_turns_and_the_canvas_reach_the_model(client, engine, scripted):
    with Session(engine) as s:
        ids = mini_set(s)
    model = scripted({"coordinator": [{"text": "W1 is in the window schedule."}]})
    canvas = {"activeSheetNumber": "A-101", "selection": {"elementIds": [ids["d4"]]}}
    messages = [
        {"role": "assistant", "content": "Hello, I can help with this set."},
        {"role": "user", "content": "Is D4 scheduled?"},
        {"role": "assistant", "content": "No, D4 has no row."},
        {"role": "user", "content": "And W1?"},
    ]
    events = _post(client, ids["project_id"], messages, canvas)
    assert_valid_order(events)
    sent, info = model.seen["coordinator"][0]
    assert isinstance(sent[0], ModelRequest) and sent[0].parts[0].content == "Is D4 scheduled?"
    assert isinstance(sent[1], ModelResponse) and sent[1].parts[0].content == "No, D4 has no row."
    assert sent[-1].parts[-1].content == "And W1?"
    assert "You are the coordinator" in info.instructions
    assert (
        '"activeSheetNumber": "A-101"' in info.instructions
        and "Project summary" in info.instructions
    )


def test_history_drops_a_greeting_and_joins_repeated_roles():
    prompt, history = conversation(
        [
            {"role": "assistant", "content": "Hi"},
            {"role": "user", "content": "One"},
            {"role": "user", "content": "Two"},
            {"role": "assistant", "content": "Answer"},
            {"role": "tool", "content": "ignored"},
            {"role": "user", "content": "Three"},
        ]
    )
    assert prompt == "Three"
    assert [type(m) for m in history] == [ModelRequest, ModelResponse]
    first = history[0].parts[0]
    assert isinstance(first, UserPromptPart) and first.content == "One\n\nTwo"
    assert isinstance(history[1].parts[0], TextPart)
    assert conversation([]) == ("", [])


def test_a_compliance_claim_is_corrected_at_once(client, engine, scripted):
    with Session(engine) as s:
        ids = mini_set(s)
    scripted({"coordinator": [{"text": "The set is compliant with the building code."}]})
    events = _post(client, ids["project_id"], [{"role": "user", "content": "Is it fine?"}])
    assert_valid_order(events)
    assert sum(e["type"] == "TEXT_MESSAGE_START" for e in events) == 2
    reply = _text(events)
    assert "Correction:" in reply and "does not certify compliance" in reply
    assert check_wording(reply.split("Correction:", 1)[1]) == []


def test_a_failing_model_falls_back_to_the_scripted_router(client, engine, scripted):
    with Session(engine) as s:
        ids = mini_set(s)

    def down(_messages, _info):
        raise ModelConnectionError(pai_support.MODEL_NAME, "connection reset")

    scripted({"coordinator": [down]})
    events = _post(
        client, ids["project_id"], [{"role": "user", "content": "Is D4 in the schedule?"}]
    )
    assert_valid_order(events)
    assert events[-1]["type"] == "RUN_FINISHED"
    text = _text(events)
    assert "not responding" in text and "No. D4 is tagged on A-101" in text
    with Session(engine) as s:
        statuses = [r.status for r in s.exec(select(LlmCall)).all()]
    assert statuses == ["failed"]


def test_a_coordinator_that_keeps_calling_tools_is_stopped(client, engine, scripted):
    with Session(engine) as s:
        ids = mini_set(s)
    loop = [{"tools": [("list_findings", {})]} for _ in range(20)]
    scripted({"coordinator": loop})
    events = _post(client, ids["project_id"], [{"role": "user", "content": "List everything"}])
    assert_valid_order(events)
    calls = [e for e in events if e["type"] == "TOOL_CALL_START"]
    assert len(calls) == 8  # eight rounds of tool calls, then the limit
    assert "I stopped after 8 rounds of tool calls" in _text(events)
