"""Reader golden tests on sample set A (R23.4) and reader edge cases."""

from __future__ import annotations

import time

import pymupdf
import pytest

from reader.extract import read_page
from reader.golden import read_set, score_set, totals
from reader.pymupdf_backend import PyMuPdfBackend
from tests.test_reader_helpers import SET_A


@pytest.fixture(scope="module")
def set_a_scores():
    return score_set(SET_A, include_rev_b=True)


def test_every_set_a_sheet_is_ready(set_a_scores):
    assert len(set_a_scores) == 7
    for s in set_a_scores:
        assert s.status == "ready", s.sheet


@pytest.mark.parametrize("category", ["tags", "schedule_rows", "gridlines"])
def test_set_a_found_at_least_90_percent(set_a_scores, category):
    t = totals(set_a_scores)[category]
    assert t.expected > 0
    assert t.found / t.expected >= 0.9, (t.missed, t.extra)


def test_set_a_schedule_attributes_and_title_fields_match(set_a_scores):
    for s in set_a_scores:
        assert s.attribute_errors == [], s.sheet
        assert s.title_errors == [], s.sheet


def test_a101_reads_well_under_15_seconds():
    doc = PyMuPdfBackend().open((SET_A / "set-a-rev-a-architectural.pdf").read_bytes())
    start = time.perf_counter()
    reading = read_page(doc, 0, "architectural")
    assert time.perf_counter() - start < 5.0
    assert reading.title.value("sheet_number") == "A-101"


def test_a101_dimensions_are_tied_to_their_tags():
    readings = read_set(SET_A)
    a101 = readings["A-101"][0]
    dims = {
        d.attributes["related_tag"]: d.attributes["value_mm"] for d in a101.of_type("dimension")
    }
    assert dims["W2"] == 1500  # e4: the plan says 1500, the schedule 900
    assert dims["D2"] == 870  # e6
    assert dims["W3"] == 1200
    assert readings["A-101-rev-B"][0] is not None
    rev_b = {
        d.attributes["related_tag"]: d.attributes["value_mm"]
        for d in readings["A-101-rev-B"][0].of_type("dimension")
    }
    assert rev_b["W3"] == 1800
    assert all(w["code"] != "scale_mismatch" for w in a101.warnings)


def test_set_a_warnings_for_missing_fields_and_scale():
    readings = read_set(SET_A)
    codes = {k: {w["code"] for w in r.warnings} for k, (r, _) in readings.items()}
    assert "needs_confirmation" in codes["A-201"]  # e5: no revision
    assert "needs_confirmation" in codes["S-101"]  # e8: no scale in the title block
    assert "scale_not_set" in codes["A-501"]  # NTS
    assert "needs_confirmation" not in codes["A-101"]
    s101 = readings["S-101"][0]
    assert s101.scale_denominator == 100  # from the view title "STRUCTURAL PLAN 1:100"
    assert s101.title.value("scale") is None


def _pdf(draw) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    draw(page)
    return doc.tobytes()


def test_blank_page_is_unsupported():
    doc = PyMuPdfBackend().open(_pdf(lambda page: None))
    reading = read_page(doc, 0)
    assert reading.status == "unsupported"
    assert reading.elements == []


def test_not_a_pdf_is_rejected_with_a_reason():
    with pytest.raises(ValueError, match="not a PDF"):
        PyMuPdfBackend().open(b"hello")


def test_drawing_list_becomes_sheet_list_entries():
    def draw(page):
        x0, y0, widths, row = 100, 100, [60, 200], 20
        page.insert_text((x0, y0 - 6), "DRAWING LIST", fontsize=10)
        rows = [["DWG NO.", "TITLE"], ["A-101", "GROUND FLOOR PLAN"], ["A-201", "ELEVATIONS"]]
        xs = [x0, x0 + widths[0], x0 + sum(widths)]
        for i in range(len(rows) + 1):
            page.draw_line((xs[0], y0 + i * row), (xs[-1], y0 + i * row))
        for x in xs:
            page.draw_line((x, y0), (x, y0 + len(rows) * row))
        for i, r in enumerate(rows):
            for j, cell in enumerate(r):
                page.insert_text((xs[j] + 4, y0 + i * row + 14), cell, fontsize=8)

    reading = read_page(PyMuPdfBackend().open(_pdf(draw)), 0, "architectural")
    entries = reading.of_type("sheet_list_entry")
    assert [(e.attributes["sheet_number"], e.attributes["title"]) for e in entries] == [
        ("A-101", "GROUND FLOOR PLAN"),
        ("A-201", "ELEVATIONS"),
    ]
    assert reading.of_type("schedule_row") == []


def test_header_synonyms_map_to_standard_names():
    from reader.schedules import canonical_header, parse_mm

    assert canonical_header("NO.") == ("mark", True)
    assert canonical_header("W") == ("width_mm", True)
    assert canonical_header("H") == ("height_mm", True)
    assert canonical_header("OPENING") == ("opening_width_mm", True)
    assert canonical_header("Width (mm)") == ("width_mm", True)
    assert canonical_header("Frame colour") == ("frame_colour", False)
    assert parse_mm("1,200 mm") == 1200


def test_dimension_that_disagrees_with_the_scale_warns():
    def draw(page):
        page.insert_text((600, 500), "DRAWING NO: X-001", fontsize=8)
        page.insert_text((600, 512), "SCALE: 1:100", fontsize=8)
        page.insert_text((600, 524), "TITLE: TEST PLAN", fontsize=8)
        page.insert_text((600, 536), "REV: A", fontsize=8)
        page.draw_line((100, 300), (200, 300))  # 100 pt = 3528 mm at 1:100
        for x in (100, 200):
            page.draw_line((x - 3, 303), (x + 3, 297))  # ticks
            page.draw_line((x, 320), (x, 295))  # extension lines
        page.insert_text((140, 296), "2000", fontsize=7)

    reading = read_page(PyMuPdfBackend().open(_pdf(draw)), 0, "architectural")
    assert reading.title.value("sheet_number") == "X-001" and reading.scale_denominator == 100
    dims = reading.of_type("dimension")
    assert len(dims) == 1 and dims[0].attributes["value_mm"] == 2000
    assert dims[0].attributes["measured_mm"] == pytest.approx(3527.8, abs=0.5)
    assert "scale_mismatch" in {w["code"] for w in reading.warnings}
    assert "needs_confirmation" not in {w["code"] for w in reading.warnings}
