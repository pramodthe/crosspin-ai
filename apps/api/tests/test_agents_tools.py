import json

from sqlmodel import Session, select

from agents.config import BROWSER_ACTIONS, SERVER_ACTIONS, get_agent, load_agent_configs
from agents.events import EventSink, event_dict
from agents.tools import TOOLS, TurnContext, execute_tool
from index.models import Element, Finding, Link, Notice, Sheet, SheetRevision, View
from rules.findings_store import evidence_item
from tests import g_support
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture

PROTECTED = {
    "sheet",
    "sheetrevision",
    "element",
    "link",
    "view",
    "document",
    "snapgeometry",
    "measurement",
    "comment",
    "project",
}
SENDING_WORDS = ("send", "email", "mail", "notify", "post", "publish", "export", "share", "forward")


def test_registry_matches_config_vocabulary():
    names = set(TOOLS)
    assert names == SERVER_ACTIONS | BROWSER_ACTIONS
    assert {t.name for t in TOOLS.values() if t.kind == "browser"} == BROWSER_ACTIONS


def test_p4_no_tool_can_change_sheets_elements_or_person_findings():
    for spec in TOOLS.values():
        assert not (spec.writes & PROTECTED), spec.name
        assert not any(
            word in spec.name for word in ("edit", "update", "delete", "remove", "modify")
        ), spec.name
        if spec.kind == "browser":
            assert spec.writes == frozenset(), spec.name


def test_p5_no_code_path_sends_a_notice():
    for spec in TOOLS.values():
        assert not any(word in spec.name for word in SENDING_WORDS), spec.name
    from main import app

    paths = app.openapi()["paths"]
    for path in paths:
        assert not any(word in path for word in ("send", "email", "mail")), path
    notice_routes = sorted(
        (p, sorted(m.upper() for m in ops)) for p, ops in paths.items() if "notice" in p
    )
    assert notice_routes == [
        ("/notices/{notice_id}", ["PATCH"]),
        ("/projects/{project_id}/notices", ["GET"]),
    ]


def _snapshot(s: Session) -> tuple:
    rows = []
    for model in (Sheet, SheetRevision, Element, Link, View):
        rows.append(
            sorted(
                json.dumps(r.model_dump(), sort_keys=True, default=str)
                for r in s.exec(select(model))
            )
        )
    return tuple(rows)


async def test_p4_running_every_coordinator_tool_leaves_index_and_person_findings_alone(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        person = Finding(
            project_id=ids["project_id"],
            author_kind="user",
            author_id="Sam",
            kind="manual",
            title="Mine",
            body="b",
            evidence=[evidence_item(ids["a101"], [0, 0, 5, 5])],
        )
        s.add(person)
        s.commit()
        person_id = person.id
        person_before = json.dumps(person.model_dump(), sort_keys=True, default=str)
        before = _snapshot(s)
    ctx = TurnContext(
        project_id=ids["project_id"], sink=EventSink(record=True), agent=get_agent("coordinator")
    )
    calls = [
        ("query_elements", {"type": "tag"}),
        ("get_schedule", {}),
        ("get_sheet_text", {"sheet_number": "A-101"}),
        ("measure", {"tag": "W2"}),
        ("find_linked", {"tag": "W1"}),
        ("start_review", {"agent_ids": ["architecture"]}),
        ("list_findings", {}),
        ("draft_notice", {"finding_ids": [person_id], "to_discipline": "structural"}),
        ("canvas_go_to", {"tag": "D4"}),
        ("canvas_highlight", {"tags": ["W1"]}),
        ("canvas_clear_highlights", {}),
        ("canvas_set_layers", {"layers": {"A-DIMS": False}}),
        ("canvas_show_measure", {"tag": "W2"}),
    ]
    for name, args in calls:
        result = await execute_tool(ctx, name, args)
        assert "error" not in result, (name, result)
    with Session(engine) as s:
        assert _snapshot(s) == before
        assert (
            json.dumps(s.get(Finding, person_id).model_dump(), sort_keys=True, default=str)
            == person_before
        )
        assert s.exec(select(Notice)).one().status == "draft"


async def test_r13_4_unlisted_action_is_refused_without_events(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    sink = EventSink(record=True)
    reviewer = load_agent_configs()["architecture"]
    ctx = TurnContext(project_id=ids["project_id"], sink=sink, agent=reviewer)
    result = await execute_tool(ctx, "draft_notice", {"finding_ids": []})
    assert "not allowed" in result["error"]
    result = await execute_tool(ctx, "start_review", {})
    assert "not allowed" in result["error"]
    assert sink.history == []
    unknown = await execute_tool(ctx, "send_email", {})
    assert "unknown tool" in unknown["error"]


async def test_browser_tools_emit_resolved_args(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    sink = EventSink(record=True)
    ctx = TurnContext(project_id=ids["project_id"], sink=sink, agent=get_agent("coordinator"))
    await execute_tool(ctx, "canvas_go_to", {"tag": "D4"})
    await execute_tool(ctx, "canvas_show_measure", {"tag": "W2"})
    events = [event_dict(e) for e in sink.history]
    assert [e["type"] for e in events] == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END"] * 2
    go = json.loads(events[1]["delta"])
    assert go == {
        "sheetRevisionId": ids["a101"],
        "bboxPt": [900.0, 600.0, 930.0, 620.0],
        "label": "D4",
    }
    m = json.loads(events[4]["delta"])
    assert m["sheetRevisionId"] == ids["a101"] and m["pointsPt"] == [
        [680.0, 270.0],
        [722.52, 270.0],
    ]
    assert round(m["distanceMm"]) == 1500 and m["dyMm"] == 0


async def test_overlay_resolves_both_revisions_and_alignment(engine, monkeypatch):
    import index.alignment as alignment

    with Session(engine) as s:
        ids = mini_set(s)

    def fake(session, base_id, other_id, manual_points=None):
        return alignment.Alignment(matched_labels=["A/1", "C/4"], max_mismatch_mm=1.5)

    monkeypatch.setattr(alignment, "compute_alignment", fake)
    sink = EventSink(record=True)
    ctx = TurnContext(project_id=ids["project_id"], sink=sink, agent=get_agent("coordinator"))
    res = await execute_tool(
        ctx, "canvas_overlay", {"base_sheet_number": "A-101", "other_sheet_number": "S-101"}
    )
    args = res["args"][0]
    assert (
        args["baseSheetRevisionId"] == ids["a101"] and args["otherSheetRevisionId"] == ids["s101"]
    )
    assert args["alignment"]["matched_labels"] == ["A/1", "C/4"]
    assert [event_dict(e)["type"] for e in sink.history][0] == "TOOL_CALL_START"
