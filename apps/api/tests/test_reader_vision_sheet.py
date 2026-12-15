"""Whole-sheet vision reading: tiles, merging, pinning, elements, and the reader.

No network: the model is a fake client. Pixel pinning runs on a small PDF
drawn here, rendered by PyMuPDF.
"""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace as NS

import pymupdf

from config import get_settings
from llm.client import LlmClient
from reader.backend import TextItem
from reader.extract import read_page
from reader.pymupdf_backend import PyMuPdfBackend
from reader.vision_sheet import (
    PX_PER_PT,
    TILE_PT,
    Callout,
    Found,
    FoundTable,
    GridBubble,
    TagMark,
    TileAnswer,
    VisionSheetReader,
    elements,
    gridlines,
    merge_items,
    merge_tables,
    pin_to_text,
    pixel_snapper,
    tile_boxes,
    to_page,
)
from tests import g_support

engine = g_support.engine  # the shared temp-database fixture


def text(t, x, y, w=20.0, h=6.0):
    return TextItem(text=t, bbox=(x, y, x + w, y + h), size=h)


# --- tiles and coordinates --------------------------------------------------------------


def test_an_a1_sheet_is_six_overlapping_tiles_that_fit_the_model():
    boxes = tile_boxes(2384, 1684)
    assert len(boxes) == 6
    assert boxes[0][:2] == (0.0, 0.0) and boxes[-1][2:] == (2384, 1684)
    for x0, y0, x1, y1 in boxes:
        assert (x1 - x0) * PX_PER_PT <= 2576 and (y1 - y0) * PX_PER_PT <= 1456
    assert boxes[1][0] < boxes[0][2], "neighbours overlap"
    assert tile_boxes(600, 400) == [(0.0, 0.0, 600, 400)]


def test_pixel_positions_map_back_to_the_page():
    answer = TileAnswer(
        grid_bubbles=[GridBubble(label="K-1", x=200, y=100)],
        callouts=[Callout(detail="2", sheet="A6402", x=0, y=0)],
        tags=[TagMark(mark="w3", kind="window", x=4000, y=40)],
    )
    items, _ = to_page(answer, (1000.0, 500.0, 1000.0 + TILE_PT[0], 500.0 + TILE_PT[1]))
    bubble, callout, tag = items
    assert (bubble.x, bubble.y) == (1100.0, 550.0)
    assert (callout.x, callout.y, callout.extra["detail"]) == (1000.0, 500.0, "2")
    assert tag.label == "W3" and tag.x == 1000.0 + TILE_PT[0], "clamped to the tile"


def test_items_read_twice_in_an_overlap_become_one():
    items = [
        Found("bubble", "K-1", 100, 100),
        Found("bubble", "K1", 110, 104),
        Found("bubble", "K-1", 400, 100),
        Found("tag", "K-1", 100, 100),
    ]
    merged = merge_items(items)
    assert len(merged) == 3
    assert merged[0].x == 105 and merged[0].y == 102


def test_table_parts_from_two_tiles_are_joined_without_repeats():
    top = FoundTable("drawing_list", "DRAWING LIST", ["Sheet Number", "Sheet Name"],
                     [["A0000", "COVER"], ["A1100", "SITE PLAN"]], (80, 40, 330, 400))
    bottom = FoundTable("drawing_list", None, [], [["A1100", "SITE PLAN"], ["A2000", "PLAN"]],
                        (80, 390, 330, 880))
    (table,) = merge_tables([bottom, top])
    assert [r[0] for r in table.rows] == ["A0000", "A1100", "A2000"]
    assert table.box == (80, 40, 330, 880) and table.title == "DRAWING LIST"


# --- pinning ------------------------------------------------------------------------------


def test_items_are_pinned_to_the_ocr_word_that_spells_them():
    items = [Found("bubble", "K-1", 100, 100), Found("callout", "A6402", 300, 300),
             Found("tag", "D4", 500, 500)]
    texts = [text("K-1", 105, 98, 10), text("2/A6402", 290, 296), text("D4", 900, 900)]
    pin_to_text(items, texts)
    bubble, callout, tag = items
    assert bubble.confirmed and bubble.x == 110 and bubble.bbox == texts[0].bbox
    assert callout.confirmed, "a callout matches a word holding its sheet number"
    assert not tag.confirmed and tag.x == 500, "too far away to be the same thing"


def drawn_grid():
    """A page with a thin gridline at x=200 and a wall drawn over a gridline at x=400."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.draw_line((200, 40), (200, 360), width=0.25, dashes="[8 3] 0")
    page.draw_rect(pymupdf.Rect(395, 40, 405, 360), color=(0, 0, 0), fill=(0, 0, 0))
    return PyMuPdfBackend().open(doc.tobytes())


def test_a_gridline_is_pinned_to_the_thin_line_drawn_under_its_bubble():
    snap = pixel_snapper(drawn_grid(), 0, 600, 400)
    x, ok = snap(198.0, 40, 360, True)
    assert ok and abs(x - 200) < 0.5


def test_a_wall_drawn_over_a_gridline_pins_nothing():
    snap = pixel_snapper(drawn_grid(), 0, 600, 400)
    assert snap(401.0, 40, 360, True) == (401.0, False)
    assert snap(300.0, 40, 360, True) == (300.0, False), "no line there at all"


def test_gridline_direction_from_its_bubbles_or_from_the_row_it_sits_in():
    bubbles = [
        Found("bubble", "1", 100, 50), Found("bubble", "1", 100, 500),
        Found("bubble", "2", 300, 50), Found("bubble", "3", 500, 50),
        Found("bubble", "A", 40, 200),
    ]
    built = {g.label: g for g, _ in gridlines(bubbles, None, 600, 600)}
    assert built["1"].orientation == "vertical" and built["1"].a == (100, 50)
    assert built["2"].orientation == "vertical", "in a row with other bubbles along the top"
    assert built["A"].orientation == "horizontal"
    assert built["A"].b[0] == 500, "runs to where the other gridlines' bubbles end"


# --- elements -------------------------------------------------------------------------


def test_a_drawing_list_becomes_sheet_list_entries():
    rows = [["A1100", "OVERALL SITE PLAN"], ["", "1100 SITE PLANS"]]
    header = ["Sheet Number", "Sheet Name"]
    table = FoundTable("drawing_list", "DRAWING LIST", header, rows, (80, 40, 330, 100))
    texts = [text("A1100 OVERALL SITE PLAN", 90, 60, 200)]
    (entry,) = elements([], [table], texts, None, "m")
    assert entry.type == "sheet_list_entry"
    assert entry.attributes["sheet_number"] == "A1100"
    assert entry.attributes["title"] == "OVERALL SITE PLAN"
    assert entry.attributes["confirmed"] and entry.attributes["source"] == "vision"
    assert entry.bbox[1] == 59, "the row sits on its OCR line"


def test_a_window_schedule_becomes_rows_a_tag_can_link_to():
    table = FoundTable("window_schedule", "WINDOW SCHEDULE", ["MARK", "WIDTH", "HEIGHT"],
                       [["W1", "1200", "1500"], ["W3", "1,800 mm", "2100"]], (1500, 100, 1900, 220))
    out = elements([], [table], [], None, "m")
    schedule = next(e for e in out if e.type == "schedule")
    rows = [e for e in out if e.type == "schedule_row"]
    assert schedule.attributes["schedule_kind"] == "window"
    assert schedule.attributes["row_count"] == 2
    assert [(r.tag, r.tag_kind, r.attributes["width_mm"]) for r in rows] == [
        ("W1", "window", 1200), ("W3", "window", 1800)
    ]
    assert not rows[0].attributes["confirmed"], "no OCR line confirmed it"


def test_callouts_and_tags_become_references_and_tags():
    items = [Found("callout", "A3101", 860, 290, {"detail": "1"}, confirmed=False),
             Found("tag", "D4", 500, 500, {"kind": "door"}, bbox=(495, 497, 505, 503),
                   confirmed=True)]
    ref, tag = elements(items, [], [], None, "m")
    assert ref.type == "reference" and ref.text == "1/A3101"
    assert ref.attributes["target_sheet"] == "A3101" and ref.confidence == 0.6
    assert tag.type == "tag" and tag.tag_kind == "door" and tag.confidence == 0.85


# --- the reader, against a fake model --------------------------------------------------


class FakeCompletions:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0) if self.answers else TileAnswer()
        return NS(
            model="vision-model",
            usage=NS(prompt_tokens=4800, completion_tokens=60),
            choices=[NS(message=NS(content=json.dumps(answer.model_dump())))],
        )


def fake_client(answers):
    completions = FakeCompletions(answers)
    settings = replace(get_settings(), llm_api_key="test-key", llm_provider="openai")
    return LlmClient(settings, NS(chat=NS(completions=completions)), backoff_s=0), completions


def test_the_reader_sends_every_tile_and_returns_pinned_elements(engine):
    doc = drawn_grid()
    first = TileAnswer(
        grid_bubbles=[GridBubble(label="1", x=396, y=60)],  # 198 pt: the line is at 200
        callouts=[Callout(detail="2", sheet="A6402", x=600, y=400)],
    )
    llm, completions = fake_client([first])
    texts = [text("A6402", 295, 197, 12)]
    found, warnings = VisionSheetReader(llm)(doc, 0, texts, [], 600, 400, [])

    assert len(completions.calls) == 1, "a small page is one tile"
    image, prompt = completions.calls[0]["messages"][1]["content"]
    assert image["image_url"]["url"].startswith("data:image/png;base64,")
    grid = next(e for e in found if e.type == "gridline")
    assert grid.attributes["confirmed"] and abs(grid.attributes["line_pt"][0][0] - 200) < 0.5
    ref = next(e for e in found if e.type == "reference")
    assert ref.attributes["confirmed"] and ref.attributes["model"] == "vision-model"
    (warning,) = warnings
    assert warning["code"] == "vision_sheet" and "1 gridlines, 1 callouts" in warning["message"]


def test_a_page_with_a_text_layer_never_calls_the_sheet_reader():
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    page.insert_text((600, 560), "DWG NO", fontsize=8)
    page.insert_text((680, 560), "A-101", fontsize=8)

    def never(*args):
        raise AssertionError("a text layer is read exactly; the AI must not be asked")

    read_page(PyMuPdfBackend().open(doc.tobytes()), 0, None, sheet_reader=never)


def test_only_callouts_naming_a_sheet_number_are_kept():
    """Misreads seen on a flattened set: view names, room numbers, grid labels, paper sizes."""
    from reader.vision_sheet import looks_like_sheet_number

    for good in ("A3101", "A-101", "S-301", "DD-A2011"):
        assert looks_like_sheet_number(good), good
    for bad in ("A3", "02", "H.X.20", "J_ELEVATION 1", "K-2", "A30", "-", "6", "N_GF", "A-D"):
        assert not looks_like_sheet_number(bad), bad
    items = [Found("callout", "A3101", 10, 10, {"detail": "1"}),
             Found("callout", "J_ELEVATION 1", 50, 50, {"detail": "1"}),
             Found("tag", "H.G.02", 90, 90, {"kind": "other"}),
             Found("tag", "W3", 120, 120, {"kind": "window"})]
    out = elements(items, [], [], None, "m")
    assert [(e.type, e.text) for e in out] == [("reference", "1/A3101"), ("tag", "W3")]


def test_a_grid_label_read_as_a_door_tag_is_dropped_once_the_grid_is_known():
    from reader.extract import PageReading, _drop_grid_labels_read_as_tags
    from reader.page import ElementDraft

    reading = PageReading(status="ready", width_pt=600, height_pt=400)
    reading.elements = [
        ElementDraft(type="dimension", bbox=(0, 0, 1, 1)),
        ElementDraft(type="tag", bbox=(10, 10, 20, 20), tag="D1", tag_kind="door"),
        ElementDraft(type="tag", bbox=(30, 10, 40, 20), tag="D4", tag_kind="door"),
        ElementDraft(type="gridline", bbox=(0, 0, 600, 1), tag="D-1"),
    ]
    reading.dimension_links = [(0, 1), (0, 2)]
    _drop_grid_labels_read_as_tags(reading)
    assert [e.tag for e in reading.elements if e.type == "tag"] == ["D4"]
    assert reading.dimension_links == [(0, 1)], "the link to D4 follows it to its new place"
