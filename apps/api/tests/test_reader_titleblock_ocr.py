"""Title blocks as OCR reads them: labels in one row, values merged or split.

Each case reproduces a layout seen on a flattened (Bluebeam-stapled) set,
where OCR is the only source of text and neighbouring cells run together.
"""

from __future__ import annotations

from reader.backend import TextItem
from reader.page import build_context
from reader.scale import parse_scale
from reader.titleblock import PAPER_SIZE_RE, SHEET_NUMBER_RE, read_title_block

W, H = 2384.0, 1684.0


def item(x, y, text, size=9.0, width=None):
    """A text line at (x, y) in page points, about as wide as its characters."""
    w = width if width is not None else max(len(text) * size * 0.55, 6)
    return TextItem(text=text, bbox=(x, y, x + w, y + size * 0.72), size=size, font="ocr")


def read(items):
    """Return the title block's values by field name."""
    block = read_title_block(build_context(items, [], W, H, None))
    return {k: f.value for k, f in block.fields.items()}


ROW = [
    item(2065, 1594, "Scale", 8),
    item(2128, 1594, "Project No", 9),
    item(2214, 1594, "Drawing No", 9),
    item(2327, 1594, "Issue", 8),
]
TITLE = [
    item(1745, 1530, "Drawing Title", 9.5),
    item(1745, 1552, "BUILDING SEC. K - LEVEL 1", 20),
    item(1746, 1575, "FLOOR PLAN", 20),
]


def test_stage_prefixed_drawing_numbers_are_sheet_numbers():
    for good in ("DD-A2011", "CD-S-301", "DA-A-8401", "A-101", "A101", "S-501", "A-101.1"):
        assert SHEET_NUMBER_RE.match(good), good


def test_paper_sizes_are_not_drawing_numbers():
    for size in ("A0", "A1", "A3", "B4"):
        assert PAPER_SIZE_RE.match(size)
    assert not PAPER_SIZE_RE.match("A101")


def test_scale_is_read_from_below_not_from_the_next_label():
    fields = read(
        ROW
        + [
            item(2073, 1619, "1: 100", 8),
            item(2130, 1614, "240815", 20),
            item(2213, 1614, "DD-A2011", 20),
            item(2332, 1614, "C", 20),
        ]
    )
    assert fields["scale"] == "1: 100" and parse_scale(fields["scale"]) == 100
    assert fields["sheet_number"] == "DD-A2011"
    assert fields["revision"] == "C"
    assert fields["project"] == "240815"


def test_a_long_note_below_is_not_the_scale():
    fields = read(
        ROW
        + [
            item(1744, 1609, "reproduced or transmitted in any form or by any means", 8),
            item(2073, 1619, "1: 100", 8),
            item(2213, 1614, "DD-A2011", 20),
        ]
    )
    assert fields["scale"] == "1: 100"


def test_a_two_line_title_from_a_neighbouring_group_is_joined():
    fields = read(TITLE + ROW + [item(2073, 1619, "1: 100", 8), item(2213, 1614, "DD-A2011", 20)])
    assert fields["title"] == "BUILDING SEC. K - LEVEL 1 FLOOR PLAN"


def test_as_indicated_split_over_two_lines_is_joined():
    fields = read(
        ROW
        + [
            item(2087, 1619, "As", 8.5),
            item(2064, 1628, "indicated", 8),
            item(2212, 1614, "DD-A1102", 20),
        ]
    )
    assert fields["scale"] == "As indicated"


def test_a_plot_note_is_not_a_scale():
    note = item(2065, 1619, "Half Scale @ A3", 8.5)
    fields = read(ROW + [note, item(2212, 1614, "DD-A6600", 20)])
    assert fields.get("scale") is None
    assert fields["sheet_number"] == "DD-A6600"


def test_revision_merged_onto_the_number_is_split_off():
    fields = read(ROW + [item(2073, 1619, "1: 100", 8), item(2213, 1614, "DD-A2022 A", 20)])
    assert fields["sheet_number"] == "DD-A2022"
    assert fields["revision"] == "A"


def test_number_merged_with_the_project_number_is_recovered():
    row = [
        item(2126, 1529, "Project No", 9),
        item(2212, 1529, "Drawing No", 9),
        item(2327, 1529, "Issue", 8),
    ]
    fields = read(row + [item(2126, 1549, "240815 DD-A2060", 20), item(2332, 1551, "C", 20)])
    assert fields["sheet_number"] == "DD-A2060"
    assert fields["project"] == "240815"
    assert fields["revision"] == "C"


def test_a_paper_size_is_never_taken_as_the_sheet_number():
    fields = read(ROW + [item(2065, 1635, "Half Scale @ A3", 8.5), item(2128, 1614, "240815", 20)])
    assert fields.get("sheet_number") in (None, "")
