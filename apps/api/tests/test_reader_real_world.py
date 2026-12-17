"""Real-world drawing conventions: text-aligned schedules and callout bubbles.

Drawings from other practices mark doors and windows with callouts (a letter
or number inside a small circle or hexagon) and write schedules as columns of
text under a header rule, with no rules between rows. These tests draw small
PDFs in that style and read them.
"""

from __future__ import annotations

import pymupdf

from reader.extract import read_page
from reader.pymupdf_backend import PyMuPdfBackend


def _read(tmp_path, doc: pymupdf.Document):
    path = tmp_path / "sheet.pdf"
    doc.save(path)
    return read_page(PyMuPdfBackend().open(path.read_bytes()), 0, "architectural")


def test_a_text_aligned_schedule_is_read_under_its_header(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    page.insert_text((60, 80), "DOOR SCHEDULE", fontsize=10)
    for x, head in [(60, "MARK"), (120, "SIZE"), (200, "MATERIAL")]:
        page.insert_text((x, 100), head, fontsize=7)
    page.draw_line((55, 104), (300, 104), width=0.7)  # the rule under the header
    rows = [("A", '36"x84"', "PTD WOOD"), ("B", '30"x80"', "PTD WOOD")]
    for i, (mark, size, material) in enumerate(rows):
        y = 120 + i * 14
        page.insert_text((62, y), mark, fontsize=7)
        page.insert_text((120, y), size, fontsize=7)
        page.insert_text((200, y), material, fontsize=7)
    reading = _read(tmp_path, doc)
    schedules = [e for e in reading.elements if e.type == "schedule"]
    assert len(schedules) == 1 and schedules[0].attributes["schedule_kind"] == "door"
    assert schedules[0].text == "DOOR SCHEDULE" or "SCHEDULE" in (schedules[0].text or "")
    row_els = [e for e in reading.elements if e.type == "schedule_row"]
    assert [(e.tag, e.attributes["size"], e.attributes["material"]) for e in row_els] == [
        ("A", '36"x84"', "PTD WOOD"),
        ("B", '30"x80"', "PTD WOOD"),
    ]
    assert all(e.tag_kind == "door" for e in row_els)


def test_headers_printed_together_are_split_into_their_columns(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    page.insert_text((60, 80), "WINDOW SCHEDULE", fontsize=10)
    page.insert_text((60, 100), "MARKSIZE", fontsize=7)  # MARK and SIZE run together
    page.insert_text((140, 100), "MATERIAL", fontsize=7)
    page.draw_line((55, 104), (300, 104), width=0.7)
    page.insert_text((62, 120), "1", fontsize=7)
    page.insert_text((94, 120), '30"x60"', fontsize=7)
    page.insert_text((140, 120), "PTD WOOD", fontsize=7)
    reading = _read(tmp_path, doc)
    (row,) = [e for e in reading.elements if e.type == "schedule_row"]
    assert row.tag == "1" and row.tag_kind == "window"
    assert row.attributes["size"] == '30"x60"'
    assert row.attributes["material"] == "PTD WOOD"


def test_callout_bubbles_become_tags_with_no_kind(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    # a door callout: a letter inside a small hexagon
    page.draw_polyline(
        [
            (105, 100),
            (110, 102.5),
            (110, 107.5),
            (105, 110),
            (100, 107.5),
            (100, 102.5),
            (105, 100),
        ],
        closePath=True,
    )
    page.insert_text((103, 108), "A", fontsize=6)
    # a window callout: a number inside a small circle
    page.draw_circle((200, 105), 4.5)
    page.insert_text((198.5, 108), "1", fontsize=6)
    # a grid bubble: the same mark in a big circle, which the grid stage reads
    page.draw_circle((300, 105), 13.5)
    page.insert_text((298, 110), "1", fontsize=9)
    # a bare letter with no bubble: not a callout
    page.insert_text((400, 108), "B", fontsize=7)
    reading = _read(tmp_path, doc)
    tags = [e for e in reading.elements if e.type == "tag"]
    callouts = [
        (e.tag, e.attributes.get("enclosing_shape"), e.attributes.get("callout")) for e in tags
    ]
    assert ("A", "polygon", True) in callouts
    assert ("1", "circle", True) in callouts
    # the big grid bubble is not a callout, and the bare letter is no tag
    assert all(e.bbox[2] - e.bbox[0] <= 18 for e in tags)
    assert [e.tag for e in tags].count("B") == 0
