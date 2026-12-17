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


def test_stacked_fields_in_one_ruled_box_each_take_their_own_value():
    """A vertical title block: labels above values, no rule between fields."""
    items = [
        item(1115, 539, "REVISION", 4.7), item(1133, 551, "VERSION 0.01", 4.7),
        item(1133, 557, "02-15-2015", 4.7),
        item(1115, 665, "DATE", 4.7), item(1115, 678, "02-15-15", 6.2),
        item(1115, 700, "SHEET TITLE", 4.7), item(1117, 713, "SITE PLAN", 6.2),
        item(1115, 741, "SHEET NO.", 4.7), item(1116, 754, "A1.0", 25.1),
    ]
    # one ruled box around all of them (like the farmhouse set's title block)
    from reader.backend import PathItem

    rect = PathItem(
        segments=[(1109, 500, 1199, 500), (1199, 500, 1199, 781), (1199, 781, 1109, 781),
                  (1109, 781, 1109, 500)],
        bbox=(1109, 500, 1199, 781), closed=True,
    )
    ctx = build_context(items, [rect], W, H, None)
    fields = {k: f.value for k, f in read_title_block(ctx).fields.items()}
    assert fields["sheet_number"] == "A1.0"
    assert fields["title"] == "SITE PLAN"
    assert fields["date"] == "02-15-15"
    assert fields["revision"] == "VERSION 0.01"


def test_a_scale_statement_outside_the_title_block_is_the_sheets_scale(tmp_path):
    import pymupdf

    from reader.extract import read_page
    from reader.pymupdf_backend import PyMuPdfBackend

    doc = pymupdf.open()
    page = doc.new_page(width=1224, height=792)
    for y, (label, value) in enumerate(
        [("DATE", "02-15-15"), ("SHEET TITLE", "SITE PLAN"), ("SHEET NO.", "A1.0")]
    ):
        page.insert_text((1115, 665 + y * 38), label, fontsize=5)
        page.insert_text((1115, 680 + y * 38), value, fontsize=7)
    page.insert_text((40, 760), 'SCALE: 1/16" =1\'-0"', fontsize=8)
    path = tmp_path / "sheet.pdf"
    doc.save(path)
    reading = read_page(PyMuPdfBackend().open(path.read_bytes()), 0, "architectural")
    assert reading.scale_denominator == 192
    assert reading.title.value("scale") == '1/16" =1\'-0"'
    assert "scale_not_set" not in [w["code"] for w in reading.warnings]


def test_a_turned_page_reads_its_title_block_in_the_displayed_page(tmp_path):
    """A /Rotate page: its text is stored sideways; boxes are turned to match the page."""
    import pymupdf

    from reader.extract import read_page
    from reader.pymupdf_backend import PyMuPdfBackend

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)  # portrait media box, shown landscape
    for i, (label, value) in enumerate(
        [("DATE", "12-03-26"), ("SHEET TITLE", "SITE PLAN"), ("SHEET NO.", "A-101")]
    ):
        y = 40 + i * 70
        page.insert_text((70, y), label, fontsize=7, rotate=270)
        page.insert_text((52, y), value, fontsize=9, rotate=270)
    page.set_rotation(270)
    path = tmp_path / "turned.pdf"
    doc.save(path)
    backend = PyMuPdfBackend().open(path.read_bytes())
    assert backend.page_size(0) == (842.0, 595.0)
    sheet = next(t for t in backend.text_items(0) if t.text == "A-101")
    assert sheet.direction == (1.0, 0.0)
    assert 0 <= sheet.bbox[0] < sheet.bbox[2] <= 842 and 0 <= sheet.bbox[1] < sheet.bbox[3] <= 595
    reading = read_page(backend, 0, "architectural")
    assert reading.title.value("sheet_number") == "A-101"
    assert reading.title.value("title") == "SITE PLAN"
    assert reading.title.value("date") == "12-03-26"
