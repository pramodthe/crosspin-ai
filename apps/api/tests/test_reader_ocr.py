"""OCR fallback: TSV parsing into text lines, and the no-Tesseract path."""

from __future__ import annotations

import reader.ocr as ocr

HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num"
    "\tleft\ttop\twidth\theight\tconf\ttext\n"
)


def word(block, line, left, top, text, conf="96", width=60, height=40):
    """Build one TSV word row at 200 dpi pixel coordinates."""
    return f"5\t1\t{block}\t1\t{line}\t1\t{left}\t{top}\t{width}\t{height}\t{conf}\t{text}\n"


def test_words_on_one_tesseract_line_become_one_text_item():
    tsv = HEADER + word(1, 1, 100, 200, "DWG") + word(1, 1, 170, 200, "NO")
    items = ocr.lines_from_tsv(tsv, dpi=200)
    assert len(items) == 1
    assert items[0].text == "DWG NO"
    # 200 dpi: 1 point is 200/72 pixels, so 100 px is 36 pt.
    assert items[0].bbox[0] == 36.0
    assert items[0].bbox[1] == 72.0
    assert items[0].size > 0


def test_separate_lines_stay_separate_and_keep_reading_order():
    tsv = HEADER + word(1, 1, 100, 100, "SCALE") + word(1, 2, 100, 300, "1:100")
    items = ocr.lines_from_tsv(tsv, dpi=200)
    assert [i.text for i in items] == ["SCALE", "1:100"]


def test_low_confidence_and_blank_words_are_dropped():
    tsv = HEADER + word(1, 1, 100, 100, "W3", conf="12") + word(1, 2, 100, 200, "D4", conf="95")
    items = ocr.lines_from_tsv(tsv, dpi=200)
    assert [i.text for i in items] == ["D4"]


def test_punctuation_only_lines_are_not_text():
    tsv = HEADER + word(1, 1, 100, 100, "---", conf="99")
    assert ocr.lines_from_tsv(tsv, dpi=200) == []


def test_header_only_output_yields_nothing():
    assert ocr.lines_from_tsv(HEADER, dpi=200) == []


def test_without_tesseract_a_page_yields_no_text(monkeypatch):
    class Doc:
        def page_size(self, page):
            raise AssertionError("must not render when Tesseract is absent")

    monkeypatch.setattr(ocr, "available", lambda: False)
    assert ocr.text_items(Doc(), 0) == []
