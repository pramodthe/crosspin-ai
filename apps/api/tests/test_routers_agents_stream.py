"""POST /agents/coordinator/run through TestClient: AG-UI events in a valid order."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from agents.wording import check_wording
from tests import g_support
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture


@pytest.fixture
def client(engine):
    from main import app

    with TestClient(app) as c:
        yield c


def _run(client, project_id, text, canvas=None, agents=None):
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
            "includedAgentIds": agents or [],
        },
    }
    events = []
    with client.stream("POST", "/agents/coordinator/run", json=body) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        buffer = ""
        for chunk in resp.iter_text():
            buffer += chunk
            while "\n\n" in buffer:
                block, buffer = buffer.split("\n\n", 1)
                if block.startswith("data: "):
                    events.append(json.loads(block[len("data: ") :]))
    return events


def assert_valid_order(events):
    """Check the AG-UI order rules the web client relies on (contract 4)."""
    assert events[0]["type"] == "RUN_STARTED"
    assert events[-1]["type"] in ("RUN_FINISHED", "RUN_ERROR")
    assert sum(e["type"] in ("RUN_FINISHED", "RUN_ERROR") for e in events) == 1
    i = 0
    open_calls: set[str] = set()
    while i < len(events):
        e = events[i]
        if e["type"] == "TEXT_MESSAGE_START":
            mid = e["messageId"]
            i += 1
            while events[i]["type"] == "TEXT_MESSAGE_CONTENT":
                assert events[i]["messageId"] == mid
                i += 1
            assert events[i] == {"type": "TEXT_MESSAGE_END", "messageId": mid}
        elif e["type"] == "TOOL_CALL_START":
            tid = e["toolCallId"]
            assert events[i + 1]["type"] == "TOOL_CALL_ARGS" and events[i + 1]["toolCallId"] == tid
            json.loads(events[i + 1]["delta"])
            assert events[i + 2] == {"type": "TOOL_CALL_END", "toolCallId": tid}
            open_calls.add(tid)
            i += 2
        elif e["type"] == "TOOL_CALL_RESULT":
            assert e["toolCallId"] in open_calls
        elif e["type"] in (
            "TEXT_MESSAGE_CONTENT",
            "TEXT_MESSAGE_END",
            "TOOL_CALL_ARGS",
            "TOOL_CALL_END",
        ):
            raise AssertionError(f"{e['type']} out of place at {i}")
        i += 1


def _custom(events, name):
    return [e["value"] for e in events if e["type"] == "CUSTOM" and e["name"] == name]


def _text(events):
    return "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")


def test_check_this_set_streams_findings_report_and_summary(client, engine):
    with Session(engine) as s:
        ids = mini_set(s)
    events = _run(client, ids["project_id"], "Check this set before I issue it")
    assert_valid_order(events)
    types = [e["type"] for e in events]
    created = _custom(events, "finding.created")
    assert len(created) == 7 and all(f["evidence"] and f["colour"] == "#0891b2" for f in created)
    assert all(f["number"] and f["recommendation"] for f in created)
    assert check_wording(" ".join(f["recommendation"] for f in created)) == []
    # Each reviewer says which stage it is at, so the chat can show who did what.
    steps = _custom(events, "agent.step")
    assert {s["agentId"] for s in steps} == {"architecture", "company-assistant"}
    arch = [(s["step"], s["status"]) for s in steps if s["agentId"] == "architecture"]
    assert arch[:3] == [("read", "done"), ("lookup", "started"), ("lookup", "done")]
    assert all(s["agentName"] and s["colour"].startswith("#") and s["label"] for s in steps)
    reports = _custom(events, "run.report")
    assert len(reports) == 1 and reports[0]["status"] == "finished"
    first_finding = next(i for i, e in enumerate(events) if e.get("name") == "finding.created")
    report_at = next(i for i, e in enumerate(events) if e.get("name") == "run.report")
    last_text = max(i for i, t in enumerate(types) if t == "TEXT_MESSAGE_START")
    assert first_finding < report_at < last_text < len(events) - 1
    assert "STATE_SNAPSHOT" in types
    steps = [e["stepName"] for e in events if e["type"] == "STEP_STARTED"]
    assert steps == ["lookup_checks", "judged_checks", "summary"]
    calls = [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]
    assert calls == ["start_review", "canvas_go_to"]
    reply = _text(events)
    assert "Checked 5 sheets" in reply and "not completed" in reply
    assert check_wording(reply) == []
    # The finding stays stored for a reload (R22.3).
    listed = client.get(f"/projects/{ids['project_id']}/findings").json()
    assert {f["id"] for f in listed} == {f["id"] for f in created}


def test_refusal_for_email(client, engine):
    with Session(engine) as s:
        ids = mini_set(s)
    events = _run(client, ids["project_id"], "Email the engineer about W3")
    assert_valid_order(events)
    assert [e["type"] for e in events if e["type"].startswith(("TOOL", "CUSTOM"))] == []
    reply = _text(events)
    assert "can't send" in reply and "draft a notice" in reply


def test_is_this_in_the_schedule_uses_selection(client, engine):
    with Session(engine) as s:
        ids = mini_set(s)
    canvas = {
        "selection": {
            "elementIds": [ids["d4"]],
            "elements": [{"id": ids["d4"], "type": "tag", "tag": "D4"}],
            "findingId": None,
        }
    }
    events = _run(client, ids["project_id"], "Is this door in the schedule?", canvas=canvas)
    assert_valid_order(events)
    assert [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"] == [
        "canvas_go_to",
        "canvas_highlight",
    ]
    assert _text(events).startswith("No. D4 is tagged on A-101")
    events = _run(client, ids["project_id"], "Is W1 in the schedule?")
    assert (
        "Yes. W1 is tagged on A-101 and A-201, and has a row in the window schedule on A-501"
        in _text(events)
    )


def test_rate_limit_refuses_with_reset_time(client, engine, monkeypatch):
    from dataclasses import replace

    import agents.review as review
    from config import get_settings

    monkeypatch.setattr(
        review, "get_settings", lambda: replace(get_settings(), run_rate_limit_per_hour=1)
    )
    monkeypatch.setattr(
        "agents.offline.get_settings", lambda: replace(get_settings(), run_rate_limit_per_hour=1)
    )
    with Session(engine) as s:
        ids = mini_set(s)
    _run(client, ids["project_id"], "review")
    events = _run(client, ids["project_id"], "review")
    assert "which is the limit" in _text(events) and "UTC" in _text(events)
    assert _custom(events, "run.report") == []


def test_bad_requests(client, engine):
    assert client.post("/agents/coordinator/run", json={"nope": 1}).status_code == 400
    body = {
        "threadId": "t",
        "runId": "r",
        "state": {},
        "messages": [],
        "tools": [],
        "context": [],
        "forwardedProps": {"projectId": "missing"},
    }
    assert client.post("/agents/coordinator/run", json=body).status_code == 404
