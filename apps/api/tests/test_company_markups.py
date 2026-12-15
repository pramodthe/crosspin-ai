"""Reading a marked-up PDF: every markup kind, replies, grouping, target text, sheet number."""

import pymupdf
import pytest

from company.ingest import UnsupportedDocument
from company.markups import read_markups
from company.readers import read_document
from tests.company_support import demo_file

CERT = "Sample Building Surveying (made-up)"


def _info(annot, text="", author=CERT, date="D:20250312101500+11'00'"):
    annot.set_info(title=author, content=text, subject="", creationDate=date)
    annot.update()
    return annot


def _drawing() -> tuple[pymupdf.Document, pymupdf.Page]:
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    for text, at in (("W5", (100, 100)), ("D4", (300, 100)), ("L3", (500, 100)),
                     ("B2", (100, 300)), ("C1", (300, 300)), ("W9", (700, 300)),
                     ("GENERAL NOTES", (500, 300)), ("FFL RL 10.000", (100, 450)),
                     ("W1", (400, 450)), ("W2", (600, 450))):  # fmt: skip
        page.insert_text(at, text, fontsize=10)
    # A small title block at the bottom right: labels with values to their right.
    for text, at in (("DRAWING NO", (620, 540)), ("A-501", (700, 540)),
                     ("TITLE", (620, 560)), ("WINDOW SCHEDULE", (700, 560)),
                     ("REV", (620, 580)), ("B", (700, 580))):  # fmt: skip
        page.insert_text(at, text, fontsize=9)
    return doc, page


def _cloud(page, box, clouds=2):
    r = pymupdf.Rect(*box)
    annot = page.add_polygon_annot([r.tl, r.tr, r.br, r.bl, r.tl])
    annot.set_border(width=1.5, clouds=clouds)
    return _info(annot)


def _callout(page, target, box, text, author=CERT):
    annot = page.add_freetext_annot(box, text, fontsize=9, callout=[target, (box[0], box[1])])
    return _info(annot, text, author)


@pytest.fixture
def marked_up() -> bytes:
    doc, page = _drawing()
    # 1. Cloud + callout grouped by the PDF (Bluebeam's Cloud+): one comment.
    cloud = _cloud(page, (90, 85, 125, 105))
    callout = _callout(page, (110, 85), (150, 20, 400, 45), "W5 not shown in window schedule.")
    callout.set_irt_xref(cloud.xref)
    doc.xref_set_key(callout.xref, "RT", "/Group")
    # ... with a reply to the callout, joined to the comment.
    reply = _info(page.add_text_annot((140, 60), "Added in rev C."), "Added in rev C.",
                  author="Sample Design Studio", date="D:20250318090000+11'00'")  # fmt: skip
    reply.set_irt_xref(callout.xref)
    # 2. Rectangle + callout pointing into it, grouped by position only.
    page_box = page.add_rect_annot((290, 85, 325, 105))
    _info(page_box)
    _callout(page, (305, 95), (330, 130, 560, 155), "D4 not in door schedule.")
    # 3. Ellipse + a sticky note sitting on it.
    _info(page.add_circle_annot((490, 85, 525, 105)))
    _info(page.add_text_annot((515, 90), "Lintel L3 to be re-sized."), "Lintel L3 to be re-sized.")
    # 4. A cloud nobody explained: ignored.
    _cloud(page, (690, 285, 725, 305))
    # 5. A lone callout: its target is the tag nearest the end of its leader.
    _callout(page, (110, 297), (150, 330, 400, 355), "Bearing for B2 not shown.",
             author="Sample Structures (made-up)")  # fmt: skip
    # 6. A plain text box (no leader), an arrow, a highlight and an ink mark, each with text.
    _info(page.add_freetext_annot((40, 500, 300, 520), "General: check all tags.", fontsize=9),
          "General: check all tags.")  # fmt: skip
    _info(page.add_line_annot((380, 470), (402, 452)), "Arrow: W1 size?")
    hit = page.search_for("GENERAL NOTES")[0]
    _info(page.add_highlight_annot(hit), "Provide waterproofing note.")
    _info(page.add_ink_annot([[(590, 440), (630, 440), (630, 460)]]), "Ink: W2 head height.")
    # 7. A rectangle cloud (cloudy border on a square) with a note on it.
    square = page.add_rect_annot((290, 285, 325, 305))
    square.set_border(width=1, clouds=1)
    _info(square)
    _info(page.add_text_annot((300, 290), "1. C1 base plate."), "1. C1 base plate.")
    data = doc.tobytes()
    doc.close()
    return data


def test_every_markup_kind_with_replies_grouping_and_targets(marked_up):
    comments = read_markups(marked_up, "certifier-review.pdf")
    by_text = {c.text: c for c in comments}
    assert len(comments) == 9  # the unexplained cloud and the reply are not comments
    w5 = by_text["W5 not shown in window schedule."]
    assert (w5.markup_kind, w5.target_text, w5.rect) == ("cloud", "W5", [90.0, 85.0, 125.0, 105.0])
    assert w5.replies == [("Sample Design Studio", "Added in rev C.")]
    assert w5.full_text().endswith("Reply from Sample Design Studio: Added in rev C.")
    assert w5.commented_at.isoformat() == "2025-03-12T10:15:00+11:00"
    assert (w5.reviewer, w5.reviewer_role) == (CERT, "certifier")
    d4 = by_text["D4 not in door schedule."]
    assert (d4.markup_kind, d4.target_text) == ("rectangle", "D4")
    l3 = by_text["Lintel L3 to be re-sized."]
    assert (l3.markup_kind, l3.target_text) == ("ellipse", "L3")
    b2 = by_text["Bearing for B2 not shown."]
    assert (b2.markup_kind, b2.target_text, b2.reviewer_role) == ("callout", "B2", "engineer")
    assert by_text["General: check all tags."].markup_kind == "text"
    assert by_text["Arrow: W1 size?"].markup_kind == "arrow"
    notes = by_text["Provide waterproofing note."]
    assert (notes.markup_kind, notes.target_text) == ("highlight", "GENERAL NOTES")
    assert by_text["Ink: W2 head height."].markup_kind == "ink"
    c1 = by_text["C1 base plate."]
    assert (c1.markup_kind, c1.number, c1.target_text) == ("cloud", "1", "C1")
    # Every comment knows its sheet from the page's title block.
    assert {(c.page, c.sheet_number, c.sheet_title) for c in comments} == {
        (1, "A-501", "WINDOW SCHEDULE")
    }


def test_the_title_block_is_read_without_the_reviewers_text_boxes():
    doc, page = _drawing()
    # A reviewer's text box right on the title block must not become its value.
    _callout(page, (700, 540), (640, 500, 830, 530), "Revision missing from title block.")
    data = doc.tobytes()
    [comment] = read_markups(data, "review.pdf")
    assert comment.sheet_number == "A-501"
    assert read_document(data, "review.pdf", thumbnails=False).markup_count == 1


def test_the_sample_certifier_review_reads_fifteen_comments_on_four_sheets():
    comments = read_markups(demo_file("certifier-review-3-ridge-lane.pdf"), "x.pdf")
    assert len(comments) == 15
    assert {c.sheet_number for c in comments} == {"A-101", "A-201", "A-501", "S-101"}
    assert {c.markup_kind for c in comments} == {"cloud", "rectangle", "note", "callout"}
    targets = {c.target_text for c in comments}
    assert {"W5", "D4", "W2", "W6", "D5", "L3", "4/A-302"} <= targets
    assert all(c.reviewer == CERT and c.reviewer_role == "certifier" for c in comments)
    assert sum(1 for c in comments if c.replies) == 1


def test_a_pdf_without_markups_gives_none_and_a_bad_one_is_refused():
    doc, _page = _drawing()
    assert read_markups(doc.tobytes(), "plain.pdf") == []
    with pytest.raises(UnsupportedDocument):
        read_markups(b"not a pdf", "x.pdf")
