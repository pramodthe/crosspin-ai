"""Inspectors from an uploaded document: specs derived from it, and the runner.

No network: the model is a Pydantic AI `FunctionModel` installed with
`set_model_override`; the sheet is a small PDF drawn here.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pymupdf
from pydantic_ai.messages import (
    BinaryContent,
    ModelResponse,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sqlmodel import Session, select

from config import get_settings
from index.models import CompanyDocument, Element, Finding, Project
from inspectors.runner import Candidate, referee, run_inspectors
from inspectors.specs import Passage, derive_inspectors
from llm.models import set_model_override
from tests.test_reader_helpers import db_session_fixture, ingest_file  # noqa: F401

CODE_PAGES = [
    {
        "page": 1,
        "lines": [
            "NCC 2022 Volume One",
            "Section D Access and egress",
            "Part D2 Construction of exits",
            "D2D2 Doorways in exits",
            "(1) The unobstructed height of a doorway in an exit must not be less than 1980 mm.",
            "(2) A doorway must have a clear width of not less than 750 mm.",
            "Page 123",
        ],
    },
    {
        "page": 2,
        "lines": [
            "D2D3 Width of exits",
            "(1) The unobstructed width of a required exit must not be less than 1 m.",
            "Part F2 Wet areas",
            "F2D4 Wet area waterproofing",
            "(1) A wet area must be provided with a waterproofing membrane to AS 3740.",
        ],
    },
]
DOORWAY = CODE_PAGES[0]["lines"][4]


# --- specs from a document ------------------------------------------------------------


def test_a_code_like_document_gives_one_inspector_per_part():
    specs = derive_inspectors(CODE_PAGES, "doc1", "ncc-2022.pdf")
    assert [s.title for s in specs] == ["Part D2 Construction of exits", "Part F2 Wet areas"]
    assert [s.key for s in specs] == ["inspector.doc1.1", "inspector.doc1.2"]
    doorways = specs[0]
    assert [(p.page, p.line) for p in doorways.passages] == [(1, 4), (1, 5), (1, 6), (2, 1), (2, 2)]
    assert doorways.passages[0].text == "D2D2 Doorways in exits"
    assert all("Page 123" != p.text for p in doorways.passages)
    assert [p.text for p in specs[1].passages] == [
        "F2D4 Wet area waterproofing",
        CODE_PAGES[1]["lines"][4],
    ]


def test_a_document_without_part_headings_splits_at_its_clause_headings():
    pages = [
        {
            "page": 1,
            "lines": [
                "D2D2 Doorways in exits",
                "(1) The unobstructed height of a doorway in an exit must not be less "
                "than 1980 mm.",
                "D2D3 Width of exits",
                "(1) The unobstructed width of a required exit must not be less than 1 m.",
            ],
        }
    ]
    specs = derive_inspectors(pages, "d", "ncc.pdf")
    assert [s.title for s in specs] == ["D2D2 Doorways in exits", "D2D3 Width of exits"]
    assert specs[1].passages[0].line == 4


def test_a_markdown_checklist_is_one_inspector_named_by_its_heading():
    pages = [
        {
            "page": 1,
            "lines": [
                "# Practice QA checklist",
                "Sample Design Studio, a made-up practice.",
                "1. Every sheet shall show the drawing number in the title block.",
                "2. General notes shall include a waterproofing note for all wet areas.",
            ],
        }
    ]
    (spec,) = derive_inspectors(pages, "d", "checklist.md")
    assert spec.title == "Practice QA checklist"
    assert len(spec.passages) == 3


def test_numbered_items_without_headings_are_grouped_by_their_first_number():
    pages = [
        {
            "page": 1,
            "lines": [
                "3.1 Stairways shall be provided with a handrail on each side.",
                "3.2 A stairway must not have more than 18 risers in a flight.",
                "4.1 Every wet area shall be provided with a floor waste.",
            ],
        }
    ]
    specs = derive_inspectors(pages, "d", "ncc.pdf")
    assert [s.title for s in specs] == ["ncc.pdf (3)", "ncc.pdf (4)"]
    assert [len(s.passages) for s in specs] == [2, 1]


def test_the_largest_topics_are_kept_and_passages_are_capped():
    pages = [
        {
            "page": 1,
            "lines": [
                "Part A1 Small",
                "A1P1 Only one requirement line in this part.",
                "Part B1 Big",
                "B1P1 First requirement line of the big part.",
                "B1P2 Second requirement line of the big part.",
                "B1P3 Third requirement line of the big part.",
                "Part C1 Medium",
                "C1P1 First requirement line of the medium part.",
                "C1P2 Second requirement line of the medium part.",
            ],
        }
    ]
    specs = derive_inspectors(pages, "d", "ncc.pdf", max_inspectors=2, max_passages=2)
    assert [s.title for s in specs] == ["Part B1 Big", "Part C1 Medium"]
    assert len(specs[0].passages) == 2 and specs[0].more_lines == 1
    assert specs[1].more_lines == 0


def test_a_document_with_nothing_to_check_gives_no_inspectors():
    assert derive_inspectors([], "d", "empty.pdf") == []
    assert derive_inspectors([{"page": 1, "lines": ["", "12", "A"]}], "d", "blank.pdf") == []


# --- the runner, against a scripted model ---------------------------------------------


class Script:
    """A FunctionModel that answers from a list of steps and keeps what it saw."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.seen: list[tuple[list, AgentInfo]] = []
        self.returns: list[tuple[str, object]] = []
        self.model = FunctionModel(self._respond, model_name="fake-inspector")

    async def _respond(self, messages, info: AgentInfo) -> ModelResponse:
        self.seen.append((messages, info))
        for part in getattr(messages[-1], "parts", []):
            if isinstance(part, ToolReturnPart):
                self.returns.append((part.tool_name, part.content))
            elif isinstance(part, RetryPromptPart):
                self.returns.append((part.tool_name or "retry", part.content))
        step = self.steps.pop(0) if self.steps else ("output", {"summary": "Nothing found."})
        if callable(step):
            step = step(messages, info)
        if step[0] == "tool":
            tool, args = step[1], step[2]
        else:
            tool, args = info.output_tools[0].name, step[1]
        part = ToolCallPart(tool, args, tool_call_id=f"call_{len(self.seen)}")
        return ModelResponse(parts=[part], model_name="fake-inspector")


def user_text(messages) -> str:
    """The first user prompt the inspector was sent."""
    for message in messages:
        for part in getattr(message, "parts", []):
            content = getattr(part, "content", None)
            if part.__class__.__name__ == "UserPromptPart" and isinstance(content, str):
                return content
    return ""


def images_in(messages) -> list[BinaryContent]:
    """Every image the inspector had been sent by this point in the conversation."""
    found = []
    for message in messages:
        for part in getattr(message, "parts", []):
            content = getattr(part, "content", None)
            if isinstance(content, list):
                found += [p for p in content if isinstance(p, BinaryContent)]
    return found


def _doc(session: Session, pages: list[dict] | None = None) -> CompanyDocument:
    doc = CompanyDocument(
        blob_url="local://x/code.md",
        file_name="code.md",
        kind="standard",
        status="ready",
        text_pages=pages or CODE_PAGES,
    )
    session.add(doc)
    session.commit()
    return doc


def _project_with_sheet(session: Session, tmp_path) -> tuple[Project, str, str]:
    """A project with one read sheet A-101 that has a GENERAL NOTES block."""
    pdf = tmp_path / "sheet.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    for y, (label, value) in enumerate(
        [("DWG NO", "A-101"), ("TITLE", "GROUND FLOOR PLAN"), ("REV", "A"), ("SCALE", "1:100")]
    ):
        page.insert_text((600, 500 + y * 15), label, fontsize=8)
        page.insert_text((680, 500 + y * 15), value, fontsize=8)
    page.insert_text((60, 60), "GENERAL NOTES", fontsize=10)
    page.insert_text((60, 78), "1. ALL DIMENSIONS ARE IN MILLIMETRES.", fontsize=8)
    page.insert_text((60, 90), "2. DO NOT SCALE FROM THIS DRAWING.", fontsize=8)
    doc.save(pdf)
    project = Project(name="p")
    session.add(project)
    session.commit()
    _, (rev,) = ingest_file(session, project.id, pdf, "architectural")
    assert rev.status == "ready" and rev.sheet_id
    note = session.exec(
        select(Element).where(Element.sheet_revision_id == rev.id, Element.type == "note")
    ).first()
    assert note is not None and note.attributes.get("heading") == "GENERAL NOTES"
    return project, rev.id, note.id


def _finding(note_id: str, **kw) -> tuple:
    args = {
        "title": "General notes have no waterproofing note",
        "body": "The GENERAL NOTES block lists two notes, neither about waterproofing.",
        "quote": DOORWAY,
        "element_ids": [note_id],
        "confidence": 0.7,
    }
    args.update(kw)
    return ("tool", "submit_finding", args)


def test_the_inspector_gets_the_sheet_as_data_and_names_the_elements_it_flags(db_session, tmp_path):
    doc = _doc(db_session)
    project, rev_id, note_id = _project_with_sheet(db_session, tmp_path)
    script = Script(
        [
            ("tool", "list_elements", {"type": "note"}),
            _finding(note_id),
            ("output", {"summary": "Checked the notes on A-101; one possible issue."}),
        ]
    )
    set_model_override(script.model)
    events: list[dict] = []
    try:
        report = asyncio.run(
            run_inspectors(
                project.id,
                doc.id,
                disciplines=["architectural"],
                concurrency=1,
                on_event=events.append,
            )
        )
    finally:
        set_model_override(None)

    assert report.inspectors == ["Part D2 Construction of exits", "Part F2 Wet areas"]
    assert report.sheets == ["A-101"] and report.reason == ""
    assert len(report.outcomes) == 2  # 2 inspectors x 1 sheet; the second got no finding
    (stored,) = report.stored
    assert stored["title"] == "General notes have no waterproofing note"
    assert stored["author_id"] == f"inspector.{doc.id}.1"
    assert stored["rule_key"] == stored["author_id"]
    assert stored["model_served"] == "fake-inspector"
    ev = stored["evidence"][0]
    assert ev["element_id"] == note_id and ev["sheet_revision_id"] == rev_id
    note = db_session.get(Element, note_id)
    assert ev["bbox_pt"] == [float(v) for v in note.bbox_pt]
    (citation,) = stored["company_citations"]
    assert citation["document_id"] == doc.id and citation["document"] == "code.md"
    assert (citation["page"], citation["line"]) == (1, 5)
    assert citation["quote"] == DOORWAY
    assert citation["name"] == "Part D2 Construction of exits"
    assert citation["label"] == "code.md, page 1, line 5"
    assert stored["source_document_id"] == doc.id and stored["source_page"] == 1
    kinds = sorted(e["type"] for e in events)
    assert kinds == [
        "inspector.finding",
        "inspector.finished",
        "inspector.finished",
        "inspector.started",
        "inspector.started",
    ]

    # The payload is the sheet as data, not a picture: no image is sent up front.
    first = next(
        messages
        for messages, _ in script.seen
        if "Part D2 Construction of exits" in user_text(messages)
    )
    text = user_text(first)
    assert '"sheet_number": "A-101"' in text and '"scale": "1:100"' in text
    assert '"mm_per_point": 35.28' in text and '"note": 1' in text
    assert "F2D4" not in text
    assert images_in(first) == []
    # list_elements gave the inspector the note with its id and box.
    name, content = script.returns[0]
    assert name == "list_elements" and note_id in str(content) and "GENERAL NOTES" in str(content)


def test_the_inspector_can_look_at_a_zoomed_part_of_the_drawing(db_session, tmp_path):
    doc = _doc(db_session)
    project, rev_id, _note_id = _project_with_sheet(db_session, tmp_path)
    script = Script(
        [
            ("tool", "view_region", {"x0": 40, "y0": 40, "x1": 300, "y1": 120, "zoom": 2}),
            (
                "tool",
                "submit_finding",
                {
                    "title": "Notes block may be missing a waterproofing note",
                    "body": "The notes in this region list two items, neither about waterproofing.",
                    "quote": DOORWAY,
                    "region": [60, 55, 220, 95],
                    "confidence": 0.5,
                },
            ),
            ("output", {"summary": "Looked at the notes; one possible issue."}),
            ("output", {"summary": "Nothing found."}),
        ]
    )
    set_model_override(script.model)
    try:
        report = asyncio.run(
            run_inspectors(project.id, doc.id, sheet_revision_ids=[rev_id], concurrency=1)
        )
    finally:
        set_model_override(None)
    (stored,) = report.stored
    ev = stored["evidence"][0]
    assert ev["element_id"] is None and ev["bbox_pt"] == [60.0, 55.0, 220.0, 95.0]
    assert images_in(script.seen[0][0]) == [], "no image before the inspector asked for one"
    assert len(images_in(script.seen[1][0])) == 1, "the region image arrives after the tool call"
    assert any(
        name == "view_region" and "Region x 40" in str(c) for name, c in script.returns
    )


def test_an_unknown_element_id_is_refused_and_the_inspector_can_correct_it(db_session, tmp_path):
    doc = _doc(db_session)
    project, rev_id, note_id = _project_with_sheet(db_session, tmp_path)
    script = Script(
        [
            _finding("no-such-element"),
            _finding(note_id),
            ("output", {"summary": "Checked."}),
            ("output", {"summary": "Nothing found."}),
        ]
    )
    set_model_override(script.model)
    try:
        report = asyncio.run(
            run_inspectors(project.id, doc.id, sheet_revision_ids=[rev_id], concurrency=1)
        )
    finally:
        set_model_override(None)
    assert len(report.stored) == 1
    assert report.stored[0]["evidence"][0]["element_id"] == note_id
    assert any(
        name == "submit_finding" and "Unknown element" in str(c) for name, c in script.returns
    )


def test_a_bad_quote_is_refused_and_the_inspector_can_correct_it(db_session, tmp_path):
    doc = _doc(db_session)
    project, rev_id, note_id = _project_with_sheet(db_session, tmp_path)
    script = Script(
        [
            _finding(note_id, quote="Stairways shall have handrails."),
            _finding(note_id),
            ("output", {"summary": "Checked."}),
            ("output", {"summary": "Nothing found."}),
        ]
    )
    set_model_override(script.model)
    try:
        report = asyncio.run(
            run_inspectors(project.id, doc.id, sheet_revision_ids=[rev_id], concurrency=1)
        )
    finally:
        set_model_override(None)
    assert len(report.stored) == 1
    assert any(
        name == "submit_finding" and "not one of your requirement" in str(c)
        for name, c in script.returns
    )


def test_running_again_updates_the_same_issue_instead_of_duplicating_it(db_session, tmp_path):
    doc = _doc(db_session)
    project, rev_id, note_id = _project_with_sheet(db_session, tmp_path)
    steps = [_finding(note_id), ("output", {"summary": "Checked."})] * 2
    for _ in range(2):
        set_model_override(Script(steps[:2]).model)
        try:
            asyncio.run(
                run_inspectors(project.id, doc.id, sheet_revision_ids=[rev_id], concurrency=1)
            )
        finally:
            set_model_override(None)
    with Session(db_session.get_bind()) as s:
        rows = s.exec(select(Finding).where(Finding.project_id == project.id)).all()
    assert len(rows) == 1


def test_with_no_model_key_nothing_runs(db_session, tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    from llm import client as llm_client

    saved = llm_client._client
    llm_client._client = llm_client.LlmClient(replace(get_settings(), llm_api_key=""))
    doc = _doc(db_session)
    project, _rev_id, _note_id = _project_with_sheet(db_session, tmp_path)
    set_model_override(None)
    try:
        report = asyncio.run(run_inspectors(project.id, doc.id))
    finally:
        llm_client._client = saved
    assert report.outcomes == [] and report.stored == []
    assert "No model key" in report.reason


def test_an_unknown_document_raises(db_session):
    import pytest

    with pytest.raises(LookupError):
        asyncio.run(run_inspectors("p", "no-such-doc"))


# --- the referee ------------------------------------------------------------------------


def _sheet_data():
    from inspectors.runner import SheetData, SheetEl

    el = SheetEl(
        id="el1",
        type="note",
        tag=None,
        tag_kind=None,
        text="GENERAL NOTES",
        attributes={},
        bbox_pt=[100.0, 100.0, 160.0, 140.0],
        bbox_mm=None,
    )
    return SheetData(
        number="A-101",
        title="GROUND FLOOR PLAN",
        discipline="architectural",
        width_pt=842.0,
        height_pt=595.0,
        scale=100.0,
        mm_per_pt=35.28,
        elements=[el],
        counts={"note": 1},
        by_id={"el1": el},
    )


def _candidate(**kw) -> Candidate:
    base = dict(
        title="General notes have no waterproofing note",
        body="The notes are drawn without a waterproofing note.",
        passage=Passage(1, 5, DOORWAY),
        bbox_pt=(100.0, 100.0, 160.0, 140.0),
        element_ids=["el1"],
        severity="check",
        confidence=0.7,
    )
    base.update(kw)
    return Candidate(**base)


def test_a_quote_that_is_not_in_the_document_is_rejected():
    spec = derive_inspectors(CODE_PAGES, "d", "ncc.pdf")[0]
    pages = [{"page": 1, "lines": ["something else entirely"]}]
    kept, rejected = referee([_candidate()], spec, _sheet("A-101"), pages, _sheet_data())
    assert kept == [] and rejected == 1


def test_a_finding_naming_an_element_not_on_the_sheet_is_rejected():
    spec = derive_inspectors(CODE_PAGES, "d", "ncc.pdf")[0]
    kept, rejected = referee(
        [_candidate(element_ids=["el1", "ghost"])], spec, _sheet("A-101"), CODE_PAGES, _sheet_data()
    )
    assert kept == [] and rejected == 1


def test_a_body_claiming_compliance_is_replaced_and_confidence_is_clamped():
    spec = derive_inspectors(CODE_PAGES, "d", "ncc.pdf")[0]
    (ok,) = referee(
        [_candidate(body="The doorway complies with the code.", confidence=0.99)],
        spec,
        _sheet("A-101"),
        CODE_PAGES,
        _sheet_data(),
    )[0]
    assert "complies" not in ok.body.lower()
    assert ok.confidence == 0.9 and [e.id for e in ok.elements] == ["el1"]
    (low,) = referee(
        [_candidate(confidence=0.01)], spec, _sheet("A-101"), CODE_PAGES, _sheet_data()
    )[0]
    assert low.confidence == 0.3


def test_raw_element_ids_are_removed_from_the_wording():
    spec = derive_inspectors(CODE_PAGES, "d", "ncc.pdf")[0]
    (ok,) = referee(
        [_candidate(body="The BATH room (note e90fdfb26b1a4c9bbeadca3e06da8a04) has no membrane.")],
        spec,
        _sheet("A-101"),
        CODE_PAGES,
        _sheet_data(),
    )[0]
    assert ok.body == "The BATH room has no membrane."
    assert [e.id for e in ok.elements] == ["el1"]


def test_a_tiny_region_box_is_widened_so_its_pin_can_be_seen():
    spec = derive_inspectors(CODE_PAGES, "d", "ncc.pdf")[0]
    (ok,) = referee(
        [_candidate(element_ids=[], bbox_pt=(100.0, 100.0, 102.0, 102.0))],
        spec,
        _sheet("A-101"),
        CODE_PAGES,
        _sheet_data(),
    )[0]
    x0, y0, x1, y1 = ok.bbox_pt
    assert x1 - x0 >= 12 and y1 - y0 >= 12 and (x0 + x1) / 2 == 101


def _sheet(number: str):
    from inspectors.runner import SheetInfo

    return SheetInfo("r", "d", "local://x", 0, number, "GROUND FLOOR PLAN", "architectural")
