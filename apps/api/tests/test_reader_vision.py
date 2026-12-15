"""Vision reading of flattened title blocks: what is confirmed, what is used, who may turn it off.

No network and no Tesseract: the model is a fake client, the page a fake
document, and the OCR text is given directly.
"""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace as NS

from sqlmodel import Session

from config import get_settings
from index.models import Project, SheetRevision, Workspace, WorkspaceMember
from llm.client import LlmClient
from reader import pipeline
from reader.backend import TextItem
from reader.titleblock import FieldValue, TitleBlock
from reader.vision import (
    DrawingList,
    TitleBlockAnswer,
    VisionTitleReader,
    check_answer,
    crop_box,
    merge,
    render_dpi,
)
from tests import g_support
from tests.auth_support import auth_on, bearer, client, signup  # noqa: F401 - fixtures
from tests.test_reader_helpers import db_session_fixture, ingest_file  # noqa: F401 - fixture

engine = g_support.engine  # the shared temp-database fixture

BOX = (2000.0, 1500.0, 2380.0, 1680.0)
OCR = [
    "Drawing Title",
    "BUILDING SEC. K - LEVEL 1",
    "FLOOR PLAN",
    "Scale",
    "Project No",
    "Drawing No",
    "Issue",
    "1: 100",
    "240815 DD-A2060",
    "C",
]


def checks_by_field(answer, texts=OCR, drawing_list=None):
    return {c.field: c for c in check_answer(answer, texts, drawing_list or DrawingList())}


# --- what counts as confirmed --------------------------------------------------------


def test_values_printed_on_the_sheet_are_confirmed():
    c = checks_by_field(
        TitleBlockAnswer(
            sheet_number="DD-A2060",
            title="BUILDING SEC. K - LEVEL 1 FLOOR PLAN",
            revision="C",
            scale="1:100",
            project_number="240815",
        )
    )
    assert all(x.confirmed for x in c.values()), c
    # "240815 DD-A2060" was one OCR line; the number inside it still confirms.
    assert c["sheet_number"].value == "DD-A2060"


def test_a_number_not_on_the_sheet_is_not_confirmed():
    c = checks_by_field(TitleBlockAnswer(sheet_number="DD-A2061"))
    assert not c["sheet_number"].confirmed


def test_a_number_on_the_drawing_list_is_confirmed_even_if_ocr_missed_it():
    listed = DrawingList(numbers={"DD-A1103"})
    c = checks_by_field(TitleBlockAnswer(sheet_number="DD-A1103"), drawing_list=listed)
    assert c["sheet_number"].confirmed


def test_a_drawing_list_without_the_stage_prefix_still_confirms_the_number():
    listed = DrawingList(numbers={"A1103"})
    c = checks_by_field(TitleBlockAnswer(sheet_number="DD-A1103"), drawing_list=listed)
    assert c["sheet_number"].confirmed
    other = checks_by_field(TitleBlockAnswer(sheet_number="DD-A1104"), drawing_list=listed)
    assert not other["sheet_number"].confirmed


def test_a_paper_size_is_never_a_sheet_number():
    c = checks_by_field(TitleBlockAnswer(sheet_number="A3"), texts=["Half Scale @ A3"])
    assert not c["sheet_number"].confirmed


def test_a_title_needs_most_of_its_words_on_the_sheet():
    assert checks_by_field(TitleBlockAnswer(title="LEVEL 1 FLOOR PLAN"))["title"].confirmed
    made_up = checks_by_field(TitleBlockAnswer(title="GROUND FLOOR DEMOLITION PLAN"))
    assert not made_up["title"].confirmed


def test_a_scale_must_match_the_ratio_ocr_found():
    assert checks_by_field(TitleBlockAnswer(scale="1:100"))["scale"].confirmed
    assert not checks_by_field(TitleBlockAnswer(scale="1:200"))["scale"].confirmed


def test_a_plot_note_is_never_used_as_the_scale():
    c = checks_by_field(TitleBlockAnswer(scale="Half Scale @ A3"), texts=["Half Scale @ A3"])
    assert not c["scale"].confirmed


def test_as_indicated_is_confirmed_by_its_words():
    c = checks_by_field(TitleBlockAnswer(scale="As indicated"), texts=["As", "indicated"])
    assert c["scale"].confirmed


def test_a_revision_must_appear_as_a_word_in_the_title_block():
    assert checks_by_field(TitleBlockAnswer(revision="C"))["revision"].confirmed
    assert not checks_by_field(TitleBlockAnswer(revision="D"))["revision"].confirmed


def test_null_answers_give_no_checks():
    assert check_answer(TitleBlockAnswer(), OCR, DrawingList()) == []


# --- what is used --------------------------------------------------------------------


def ocr_title(**values):
    fields = {
        name: FieldValue(name, value, BOX, 0.6, BOX, source="ocr") for name, value in values.items()
    }
    return TitleBlock(BOX, fields)


def test_confirmed_values_replace_ocr_values_and_record_the_model():
    title = ocr_title(sheet_number="240815", scale=None)
    checks = check_answer(
        TitleBlockAnswer(sheet_number="DD-A2060", scale="1:100"), OCR, DrawingList()
    )
    merged, to_check, suggestions = merge(title, checks, BOX, "claude-haiku-5-5")
    assert merged.value("sheet_number") == "DD-A2060"
    assert merged.fields["sheet_number"].source == "vision"
    assert merged.fields["sheet_number"].model == "claude-haiku-5-5"
    assert not merged.fields["sheet_number"].to_check
    assert merged.value("scale") == "1:100"
    assert to_check == [] and suggestions == []


# Three cases seen on a flattened set (Bluebeam stapled), where
# OCR missed or cut short a cell the AI read correctly.


def test_a_number_ocr_missed_is_filled_in_and_marked_to_check():
    """OCR found nothing under "Drawing No"; the AI read DD-A2053."""
    merged, to_check, suggestions = merge(
        ocr_title(sheet_number=None),
        check_answer(TitleBlockAnswer(sheet_number="DD-A2053"), OCR, DrawingList()),
        BOX,
        "m",
    )
    assert merged.value("sheet_number") == "DD-A2053"
    assert merged.fields["sheet_number"].to_check
    assert [c.value for c in to_check] == ["DD-A2053"] and suggestions == []


def test_a_number_ocr_cut_short_is_replaced_and_marked_to_check():
    """OCR read DD-A110, losing the last digit; the AI read DD-A1103."""
    merged, to_check, _ = merge(
        ocr_title(sheet_number="DD-A110"),
        check_answer(TitleBlockAnswer(sheet_number="DD-A1103"), ["DD-A110"], DrawingList()),
        BOX,
        "m",
    )
    assert merged.value("sheet_number") == "DD-A1103"
    assert merged.fields["sheet_number"].to_check and len(to_check) == 1


def test_when_ocr_and_ai_disagree_ocr_stays_marked_and_the_ai_is_suggested():
    merged, to_check, suggestions = merge(
        ocr_title(revision="C"),
        check_answer(TitleBlockAnswer(revision="Z"), OCR, DrawingList()),
        BOX,
        "m",
    )
    assert merged.value("revision") == "C" and merged.fields["revision"].source == "ocr"
    assert merged.fields["revision"].to_check
    assert to_check == [] and [(c.field, c.value) for c in suggestions] == [("revision", "Z")]


def test_a_value_of_the_wrong_shape_is_never_used():
    merged, to_check, suggestions = merge(
        ocr_title(scale=None),
        check_answer(TitleBlockAnswer(scale="Half Scale @ A3"), OCR, DrawingList()),
        BOX,
        "m",
    )
    assert merged.value("scale") is None and to_check == []
    assert [c.value for c in suggestions] == ["Half Scale @ A3"]


def test_an_unconfirmed_number_another_sheet_has_is_never_used():
    """It would file this page as a revision of that other sheet."""
    merged, to_check, suggestions = merge(
        ocr_title(sheet_number=None),
        check_answer(TitleBlockAnswer(sheet_number="DD-A2052"), OCR, DrawingList()),
        BOX,
        "m",
        taken={"DD-A2052"},
    )
    assert merged.value("sheet_number") is None and to_check == []
    assert [c.value for c in suggestions] == ["DD-A2052"]


def test_the_crop_is_the_title_block_or_the_bottom_strip():
    assert crop_box(TitleBlock((100, 100, 200, 150)), 1000, 800) == (70, 70, 230, 180)
    # A title block in the bottom right runs on to the sheet edge, past labels OCR missed.
    assert crop_box(TitleBlock((700, 650, 960, 780)), 1000, 800) == (670, 620, 1000, 800)
    assert crop_box(TitleBlock(None), 1000, 800) == (0.0, 600.0, 1000, 800)
    assert 100 <= render_dpi((0, 0, 2384, 1684)) <= 300


# --- the request and the reader, against fake clients ---------------------------------


class FakeDoc:
    def __init__(self):
        self.rendered = []

    def render_region(self, page, box, dpi):
        self.rendered.append((page, box, dpi))
        return b"\x89PNG-crop"


class FakeCompletions:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.reply, Exception):
            raise self.reply
        content = json.dumps(self.reply)
        return NS(
            model="accounts/fireworks/models/vision",
            usage=NS(prompt_tokens=900, completion_tokens=40),
            choices=[NS(message=NS(content=content))],
        )


def openai_client(reply):
    completions = FakeCompletions(reply)
    settings = replace(get_settings(), llm_api_key="test-key", llm_provider="openai")
    return LlmClient(settings, NS(chat=NS(completions=completions)), backoff_s=0), completions


def texts():
    return [
        TextItem(text=t, bbox=(2100, 1550 + i * 10, 2200, 1558 + i * 10), size=8)
        for i, t in enumerate(OCR)
    ]


def test_the_reader_sends_only_the_crop_and_uses_confirmed_values(engine):
    llm, completions = openai_client(
        {"sheet_number": "DD-A2060", "title": None, "revision": "C", "scale": "1:100"}
    )
    doc = FakeDoc()
    reader = VisionTitleReader(llm, model="vision-model")
    title, warnings = reader(doc, 3, ocr_title(sheet_number=None), texts(), 2384, 1684)

    assert title.value("sheet_number") == "DD-A2060" and title.value("scale") == "1:100"
    assert [w["code"] for w in warnings] == ["vision"]
    (page, box, _), = doc.rendered
    assert page == 3 and box[0] > 1000, "only the title block region is rendered"
    call = completions.calls[0]
    assert call["model"] == "vision-model"
    image, text = call["messages"][1]["content"]
    assert image["image_url"]["url"].startswith("data:image/png;base64,")
    assert text == {"type": "text", "text": "Read this title block."}


def test_an_unconfirmed_value_is_filled_in_with_a_warning_to_confirm_it(engine):
    llm, _ = openai_client({"sheet_number": "DD-A7777"})
    title, warnings = VisionTitleReader(llm)(
        FakeDoc(), 0, ocr_title(sheet_number=None), texts(), 2384, 1684
    )
    assert title.value("sheet_number") == "DD-A7777" and title.fields["sheet_number"].to_check
    assert [w["code"] for w in warnings] == ["vision", "vision_to_check"]
    assert "DD-A7777" in warnings[1]["message"]


def test_a_reading_the_reader_will_not_use_becomes_a_suggestion_warning(engine):
    llm, _ = openai_client({"sheet_number": "A3"})
    title, warnings = VisionTitleReader(llm)(
        FakeDoc(), 0, ocr_title(sheet_number=None), texts(), 2384, 1684
    )
    assert title.value("sheet_number") is None
    (warning,) = warnings
    assert warning["code"] == "vision_unconfirmed" and '"A3"' in warning["message"]


def test_a_failed_request_keeps_the_ocr_reading_and_says_so(engine):
    llm, _ = openai_client(ValueError("boom"))
    original = ocr_title(sheet_number="DD-A2060")
    title, warnings = VisionTitleReader(llm)(FakeDoc(), 0, original, texts(), 2384, 1684)
    assert title is original
    assert [w["code"] for w in warnings] == ["vision_not_completed"]


async def test_inside_a_running_event_loop_the_reader_steps_aside(engine):
    llm, completions = openai_client({"sheet_number": "DD-A2060"})
    original = ocr_title(sheet_number=None)
    title, warnings = VisionTitleReader(llm)(FakeDoc(), 0, original, texts(), 2384, 1684)
    assert title is original and completions.calls == []
    assert [w["code"] for w in warnings] == ["vision_not_completed"]


async def test_anthropic_requests_put_the_image_before_the_text(engine):
    class FakeMessages:
        calls: list = []

        async def parse(self, **kwargs):
            self.calls.append(kwargs)
            return NS(
                model="claude-haiku-5-5",
                usage=NS(input_tokens=900, output_tokens=40),
                stop_reason="end_turn",
                stop_details=None,
                parsed_output=TitleBlockAnswer(sheet_number="DD-A2060"),
            )

    messages = FakeMessages()
    settings = replace(get_settings(), llm_provider="anthropic", llm_model="claude-haiku-5-5")
    llm = LlmClient(settings, anthropic_client=NS(messages=messages), backoff_s=0)
    answer, served = await llm.complete_json(
        purpose="vision:title_block",
        system="s",
        user="Read this title block.",
        schema=TitleBlockAnswer,
        images=[b"png"],
    )
    assert answer.sheet_number == "DD-A2060" and served == "claude-haiku-5-5"
    image, text = messages.calls[0]["messages"][0]["content"]
    assert image["type"] == "image" and image["source"]["media_type"] == "image/png"
    assert text == {"type": "text", "text": "Read this title block."}


# --- when vision is allowed ----------------------------------------------------------


def make_revision(session, vision_reading=True):
    workspace = Workspace(name="Practice", vision_reading=vision_reading)
    session.add(workspace)
    session.commit()
    project = Project(name="Job", workspace_id=workspace.id)
    session.add(project)
    session.commit()
    return SheetRevision(project_id=project.id, document_id="d" * 32, page_index=0)


def test_vision_is_off_in_offline_mode(engine, monkeypatch):
    offline = LlmClient(replace(get_settings(), llm_api_key=""))
    monkeypatch.setattr(pipeline, "vision_client", lambda: offline)
    with Session(engine) as s:
        assert pipeline.vision_reader(s, make_revision(s)) is None


def test_vision_follows_the_workspace_switch(engine, monkeypatch):
    llm, _ = openai_client({})
    monkeypatch.setattr(pipeline, "vision_client", lambda: llm)
    with Session(engine) as s:
        assert isinstance(pipeline.vision_reader(s, make_revision(s, True)), VisionTitleReader)
        assert pipeline.vision_reader(s, make_revision(s, False)) is None


def test_vision_follows_the_server_switch(engine, monkeypatch):
    llm, _ = openai_client({})
    monkeypatch.setattr(pipeline, "vision_client", lambda: llm)
    monkeypatch.setattr(
        pipeline, "get_settings", lambda: replace(get_settings(), vision_reading=False)
    )
    with Session(engine) as s:
        assert pipeline.vision_reader(s, make_revision(s)) is None


def test_a_page_with_a_text_layer_never_calls_the_title_reader():
    import pymupdf

    from reader.extract import read_page
    from reader.pymupdf_backend import PyMuPdfBackend

    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    page.insert_text((600, 560), "DWG NO", fontsize=8)
    page.insert_text((680, 560), "A-101", fontsize=8)
    page.insert_text((600, 575), "SCALE", fontsize=8)
    page.insert_text((680, 575), "1:100", fontsize=8)

    def never(*args):
        raise AssertionError("a text layer is read exactly; vision must not be asked")

    reading = read_page(PyMuPdfBackend().open(doc.tobytes()), 0, None, title_reader=never)
    assert reading.title.value("sheet_number") == "A-101"
    assert all(e.attributes.get("source") == "text" for e in reading.of_type("title_field"))


# --- the setting, over the API --------------------------------------------------------


def test_the_owner_can_turn_vision_off_and_members_cannot(client, engine):  # noqa: F811
    owner = signup(client, "owner@example.com", "Olive Owner")
    other = signup(client, "member@example.com", "Mo Member")
    workspace_id = owner["workspace"]["id"]
    assert owner["workspace"]["vision_reading"] is True
    with Session(engine) as s:
        s.add(WorkspaceMember(workspace_id=workspace_id, user_id=other["user"]["id"]))
        s.commit()

    url = f"/workspaces/{workspace_id}/settings"
    denied = client.patch(url, json={"vision_reading": False}, headers=bearer(other["token"]))
    assert denied.status_code == 403

    ok = client.patch(url, json={"vision_reading": False}, headers=bearer(owner["token"]))
    assert ok.status_code == 200 and ok.json()["vision_reading"] is False
    seen = client.get(f"/workspaces/{workspace_id}", headers=bearer(other["token"]))
    assert seen.json()["workspace"]["vision_reading"] is False


def test_every_request_runs_on_one_long_lived_event_loop():
    """A new loop per page left the HTTP client's connections on a closed loop."""
    import asyncio

    from reader.vision import _run

    async def which_loop():
        return id(asyncio.get_running_loop()), None

    first, _ = _run(which_loop())
    second, _ = _run(which_loop())
    assert first is not None and first == second


def test_a_value_to_check_asks_for_confirmation_until_a_person_confirms_it(db_session, tmp_path):
    import pymupdf

    from index.sheets import refresh_warnings, title_field, update_title_fields

    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    for y, (label, value) in enumerate(
        [("DWG NO", "A-101"), ("TITLE", "GROUND FLOOR PLAN"), ("REV", "B"), ("SCALE", "1:100")]
    ):
        page.insert_text((600, 520 + y * 15), label, fontsize=8)
        page.insert_text((680, 520 + y * 15), value, fontsize=8)
    path = tmp_path / "one.pdf"
    doc.save(path)
    project = Project(name="p")
    db_session.add(project)
    db_session.commit()
    _, (rev,) = ingest_file(db_session, project.id, path, "architectural")
    assert not rev.needs_confirmation

    # As the vision reader leaves a value the sheet's text did not confirm:
    field = title_field(db_session, rev.id, "sheet_number")
    field.attributes = {**field.attributes, "to_check": True, "source": "vision"}
    db_session.add(field)
    note = {"code": "vision_to_check", "bbox_pt": None, "message": "confirm it below"}
    rev.warnings = [*(rev.warnings or []), note]
    refresh_warnings(db_session, rev)
    assert rev.needs_confirmation
    (warning,) = [w for w in rev.warnings if w["code"] == "needs_confirmation"]
    assert "please confirm: sheet number" in warning["message"]

    # The form sends the value back as it stands: confirmed by a person.
    update_title_fields(db_session, rev, {"sheet_number": "A-101"})
    db_session.commit()
    field = title_field(db_session, rev.id, "sheet_number")
    assert not rev.needs_confirmation
    assert "to_check" not in field.attributes and field.attributes["source"] == "user"
    assert all(w["code"] != "vision_to_check" for w in rev.warnings)


def test_a_project_title_line_read_into_the_drawing_title_is_rejected():
    """Seen on a flattened set: the model joined the project title's last line on."""
    from reader.vision import spills_over

    title_box = (2000.0, 1330.0, 2380.0, 1380.0)
    ocr = FieldValue("title", "MODIFICATIONS TO BUILDING SEC-EF", title_box, 0.6, title_box)
    lines = [
        TextItem(text="SAMPLETON SS +", bbox=(2000, 1240, 2350, 1262), size=20),
        TextItem(text="SAMPLETON SSC +", bbox=(2000, 1268, 2360, 1290), size=20),
        TextItem(text="Drawing Title", bbox=(2000, 1305, 2080, 1312), size=8),
        TextItem(text="MODIFICATIONS TO", bbox=(2000, 1332, 2300, 1354), size=20),
        TextItem(text="BUILDING SEC-EF", bbox=(2000, 1358, 2280, 1378), size=20),
    ]
    spilled = "SAMPLETON SSC + MODIFICATIONS TO BUILDING SEC-EF"
    assert spills_over(spilled, ocr, lines)


def test_a_real_correction_inside_the_title_is_kept():
    """OCR dropped "L -"; the model's fuller title is right."""
    from reader.vision import spills_over

    box = (2000.0, 1330.0, 2380.0, 1380.0)
    ocr = FieldValue("title", "BUILDING SEC. LEVEL 1 FLOOR PLAN", box, 0.6, box)
    lines = [TextItem(text="BUILDING SEC. LEVEL 1", bbox=(2000, 1332, 2300, 1354), size=20)]
    assert not spills_over("BUILDING SEC. L - LEVEL 1 FLOOR PLAN", ocr, lines)


def test_a_render_sheet_is_not_asked_for_a_scale(db_session, tmp_path):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    for y, (label, value) in enumerate(
        [("DWG NO", "A-6605"), ("TITLE", "RENDERS SECONDARY SCHOOL"), ("REV", "A")]
    ):
        page.insert_text((600, 520 + y * 15), label, fontsize=8)
        page.insert_text((680, 520 + y * 15), value, fontsize=8)
    path = tmp_path / "render.pdf"
    doc.save(path)
    project = Project(name="p")
    db_session.add(project)
    db_session.commit()
    _, (rev,) = ingest_file(db_session, project.id, path, "architectural")
    assert not rev.needs_confirmation, "no scale is needed on a render"
    assert not [w for w in rev.warnings if w["code"] in ("needs_confirmation", "scale_not_set")]
