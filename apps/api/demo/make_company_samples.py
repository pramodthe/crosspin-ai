# ruff: noqa: E501  (the sample texts and register rows read best one per line)
"""Make the made-up company knowledge samples in `apps/api/demo/company/`.

`docs/company-knowledge-v2.md` section 6. Everything here is invented and
says so in the files themselves: the practice ("Sample Design Studio"), the
certifier ("Sample Building Surveying (made-up)"), the engineer ("Sample
Structures (made-up)"), the builder, the client and the three past projects.

Writes:

    certifier-documentation-requirements.pdf   Requirements: a made-up building
                                               surveyor's 25 numbered documentation
                                               requirements for a construction
                                               certificate
    certifier-review-3-ridge-lane.pdf          Past review: four sheets of a made-up
                                               past house (plan, elevations, window
                                               and door schedule, structural plan)
                                               with 16 real PDF markups by the
                                               certifier (clouds with callouts,
                                               boxes, sticky notes) and one reply
    engineer-markup-3-ridge-lane.pdf           Past review: the structural plan
                                               marked up by the engineer
    certifier-rfi-letter-14-banksia-ct.pdf     Past review: a one-page request for
                                               information with eight numbered items
    rfi-register-past-jobs.xlsx                Past review: 20 rows across three past
                                               projects (No., Project, Sheet, From,
                                               Comment, Response, Status, Date)

The drawings reuse the sample drawing generator (`samples/generate.py`):
the past house is the demo project's layout with its own address, marks and
sizes, so the problems reviewers flagged there are the ones the demo
project has (tags missing from the schedule, schedule rows with no tag, a
title block without revision or scale, a reference to a missing sheet, a
schedule width that differs from the plan, a lintel not re-sized after a
window grew), and a demo review shows "raised before" on most issues.

Run from the repository root (the files are committed; run it again only to
change them):

    uv run --project apps/api python apps/api/demo/make_company_samples.py
"""

from __future__ import annotations

import copy
import importlib.util
import math
import sys
from pathlib import Path

import openpyxl
import pymupdf

HERE = Path(__file__).resolve().parent
OUT = HERE / "company"
REPO = HERE.parent.parent.parent

CERTIFIER = "Sample Building Surveying (made-up)"
ENGINEER = "Sample Structures (made-up)"
BUILDER = "Sample Constructions (made-up)"
CLIENT = "Client (made-up)"
PRACTICE = "Sample Design Studio (made-up)"
RED = (0.85, 0.1, 0.1)
BLUE = (0.1, 0.3, 0.8)
LABEL = (
    "SAMPLE, MADE-UP PAST REVIEW FOR DEMONSTRATION ONLY. NOT A REAL PROJECT, REVIEWER OR CERTIFIER."
)


def _generator():  # noqa: ANN202
    # samples/generate.py is a script, not a package: load it by path.
    path = REPO / "samples" / "generate.py"
    spec = importlib.util.spec_from_file_location("sample_generate", path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules["sample_generate"] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


g = _generator()


def pdf_date(day: int, month: int = 3, year: int = 2025, hour: int = 10, minute: int = 0) -> str:
    """Return a PDF date string, e.g. "D:20250312100000+11'00'" (Sydney summer time)."""
    return f"D:{year:04d}{month:02d}{day:02d}{hour:02d}{minute:02d}00+11'00'"


# ---------------------------------------------------------------------------
# The past house: 3 Ridge Lane
# ---------------------------------------------------------------------------


def ridge_lane():  # noqa: ANN201
    """Return the made-up past house "3 Ridge Lane", built on the demo project's layout.

    Its planted problems, which the reviewers then flagged: D4 tagged but
    not scheduled; W5 tagged on an elevation but not scheduled; W6 and D5
    scheduled but not tagged; W2 900 in the schedule and 1500 on the plan;
    W3 widened to 2400 while lintel L3 is sized for an 1800 opening; detail
    4/A-302 referenced but not issued; A-201 without a revision; A-501
    without a date; S-101 without a scale; no waterproofing note.
    """
    p = copy.deepcopy(g.project_a())
    p.key = "ridge-lane"
    p.address = "3 RIDGE LANE, SAMPLEVALE"
    p.practice = "SAMPLE DESIGN STUDIO"
    p.engineer = "SAMPLE STRUCTURES (MADE-UP)"
    p.drawn = "SD"
    for o in p.openings:
        if o.tag == "W3":
            o.width = 2400
    for ev in p.elevations:
        for w in ev["windows"]:
            if w["tag"] == "W3":
                w["width"] = 2400
            if w["tag"] == "W6":
                w["tag"] = "W5"  # tagged, never scheduled
    p.window_rows = [r for r in p.window_rows if r["mark"] != "W5"]
    for r in p.window_rows:
        if r["mark"] == "W3":
            r["width_mm"] = 2400
    p.window_rows.append({"mark": "W6", "width_mm": 1800, "height_mm": 600, "type": "FIXED"})
    for r in p.lintel_rows:
        if r["mark"] == "L3":
            r["opening_width_mm"], r["span_mm"] = 1800, 2100
    p.detail_refs = [{"elevation": 2, "number": "4", "sheet": "A-302", "ex": -600, "ez": 2700}]
    p.sheets = {
        "plan": g.SheetInfo("A-101", "GROUND FLOOR PLAN", "B", "1:100 @ A1", "03.03.2025"),
        "elev": g.SheetInfo("A-201", "ELEVATIONS", "", "1:100 @ A1", "03.03.2025"),
        "sched": g.SheetInfo("A-501", "WINDOW AND DOOR SCHEDULE", "B", "NTS", ""),
        "splan": g.SheetInfo("S-101", "STRUCTURAL PLAN", "A", "", "28.02.2025"),
        "ssched": g.SheetInfo("S-501", "LINTEL SCHEDULE", "A", "NTS", "28.02.2025"),
    }
    return p


# ---------------------------------------------------------------------------
# Markups
# ---------------------------------------------------------------------------


def _find(page: pymupdf.Page, text: str, near: tuple[float, float] | None = None) -> pymupdf.Rect:
    # The box of a word on the drawing (the one nearest `near` when several).
    hits = [r for r in page.search_for(text) if page.get_textbox(r).strip() == text] or list(
        page.search_for(text)
    )
    if not hits:
        raise LookupError(f"{text!r} is not on the page")
    if near is None:
        return hits[0]
    return min(
        hits, key=lambda r: math.hypot((r.x0 + r.x1) / 2 - near[0], (r.y0 + r.y1) / 2 - near[1])
    )


def _grow(rect: pymupdf.Rect, pad: float) -> pymupdf.Rect:
    return pymupdf.Rect(rect.x0 - pad, rect.y0 - pad, rect.x1 + pad, rect.y1 + pad)


def _info(annot: pymupdf.Annot, author: str, subject: str, date: str, content: str = "") -> None:
    annot.set_info(title=author, subject=subject, content=content, creationDate=date, modDate=date)


def cloud(page, rect, author: str, date: str, pad: float = 10.0):  # noqa: ANN001, ANN201
    """Draw a red revision cloud (a polygon with a cloudy border) around a box."""
    r = _grow(rect, pad)
    annot = page.add_polygon_annot([r.tl, r.tr, r.br, r.bl, r.tl])
    annot.set_border(width=1.5, clouds=2)
    annot.set_colors(stroke=RED)
    _info(annot, author, "Cloud+", date)
    annot.update()
    return annot


def box(page, rect, author: str, date: str, pad: float = 6.0):  # noqa: ANN001, ANN201
    """Draw a red rectangle markup around a box."""
    annot = page.add_rect_annot(_grow(rect, pad))
    annot.set_border(width=1.5)
    annot.set_colors(stroke=RED)
    _info(annot, author, "Rectangle", date)
    annot.update()
    return annot


def callout(  # noqa: PLR0913
    page,  # noqa: ANN001
    target: tuple[float, float],
    text: str,
    author: str,
    date: str,
    offset: tuple[float, float] = (140.0, -120.0),
    parent=None,  # noqa: ANN001
    group: bool = False,
    color: tuple = RED,
):  # noqa: ANN201
    """Write a text box with a leader line ending at `target` (a Bluebeam callout).

    With `parent`, the callout is "in reply to" that markup; with `group`,
    it is grouped with it (reply type Group), as Bluebeam's Cloud+ is.
    """
    width = 440.0
    lines = max(1, math.ceil(pymupdf.get_text_length(text, "helv", 14) / (width - 16)))
    height = 19.0 * lines + 12
    x0 = min(max(target[0] + offset[0], 40.0), page.rect.width - width - 40)
    y0 = min(max(target[1] + offset[1], 40.0), page.rect.height - height - 40)
    rect = pymupdf.Rect(x0, y0, x0 + width, y0 + height)
    knee = (x0 - 30, y0 + height / 2)
    annot = page.add_freetext_annot(
        rect,
        text,
        fontsize=14,
        text_color=color,
        border_width=1,
        callout=[target, knee, (x0, y0 + height / 2)],
        line_end=pymupdf.PDF_ANNOT_LE_OPEN_ARROW,
    )
    _info(annot, author, "Callout", date, text)
    annot.update()
    if parent is not None:
        annot.set_irt_xref(parent.xref)
        if group:
            page.parent.xref_set_key(annot.xref, "RT", "/Group")
    return annot


def note(page, point: tuple[float, float], text: str, author: str, date: str, parent=None):  # noqa: ANN001, ANN201
    """Add a sticky note (a Text annotation) at a point."""
    annot = page.add_text_annot(point, text, icon="Comment")
    annot.set_colors(stroke=RED)
    _info(annot, author, "Note", date, text)
    annot.update()
    if parent is not None:
        annot.set_irt_xref(parent.xref)
    return annot


def _centre(rect: pymupdf.Rect) -> tuple[float, float]:
    return ((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)


def _label(page: pymupdf.Page) -> None:
    page.insert_text((g.mm(25), g.mm(18)), LABEL, fontsize=16, fontname="hebo", color=RED)


def _title_cell(page: pymupdf.Page, label: str) -> pymupdf.Rect:
    # A title block label (bottom right) and the cell under it.
    r = _find(page, label, (page.rect.width, page.rect.height))
    return pymupdf.Rect(r.x0 - 4, r.y0 - 4, r.x0 + g.mm(36), r.y1 + g.mm(12))


def certifier_review(path: Path) -> int:
    """Write the certifier's marked-up review of 3 Ridge Lane; return the markup count."""
    proj = ridge_lane()
    s = proj.sheets
    doc, layers = g.new_doc(g.ARCH_LAYERS + g.STRUCT_LAYERS)
    g.arch_plan(doc, layers, proj, s["plan"], proj.openings)
    g.elevations_sheet(doc, layers, proj, s["elev"])
    g.arch_schedule_sheet(doc, layers, proj, s["sched"], proj.window_rows, proj.door_rows)
    g.struct_plan(doc, layers, proj, s["splan"])
    count = 0

    plan, elev, sched, struct = doc[0], doc[1], doc[2], doc[3]
    for page in doc:
        _label(page)

    # A-101 ground floor plan
    d4 = _find(plan, "D4")
    c = cloud(plan, d4, CERTIFIER, pdf_date(12))
    callout(plan, (d4.x1 + 8, d4.y0 - 6), "D4 not shown in door schedule. Provide schedule entry.",
            CERTIFIER, pdf_date(12), parent=c, group=True)  # fmt: skip
    w2 = _find(plan, "W2")
    box(plan, w2, CERTIFIER, pdf_date(12, minute=5))
    callout(plan, (w2.x1 + 4, w2.y0 - 4),
            "W2 dimensioned 1500 on plan but 900 in window schedule. Coordinate.",
            CERTIFIER, pdf_date(12, minute=5), offset=(160.0, -150.0))  # fmt: skip
    grid_text = _find(plan, "8000")
    c = cloud(plan, grid_text, CERTIFIER, pdf_date(12, minute=10), pad=14)
    note(plan, (grid_text.x1 - 4, grid_text.y0 - 2),
         "Overall dimension does not equal sum of strings. Check and correct.",
         CERTIFIER, pdf_date(12, minute=10))  # fmt: skip
    notes_heading = _find(plan, "GENERAL NOTES")
    box(plan, notes_heading, CERTIFIER, pdf_date(12, minute=15), pad=4)
    callout(plan, (notes_heading.x1 + 4, notes_heading.y1),
            "Provide waterproofing note to wet areas (AS 3740).",
            CERTIFIER, pdf_date(12, minute=15), offset=(-60.0, 130.0))  # fmt: skip
    living = _find(plan, "LIVING")
    note(plan, (living.x1 + 6, living.y0), "Show FFL to all rooms.", CERTIFIER,
         pdf_date(12, minute=20))  # fmt: skip
    count += 5

    # A-201 elevations
    rev = _title_cell(elev, "REV")
    box(elev, rev, CERTIFIER, pdf_date(12, 3, hour=11), pad=2)
    callout(elev, (rev.x0, rev.y0 + 10), "Revision missing from title block.", CERTIFIER,
            pdf_date(12, hour=11), offset=(-760.0, -320.0))  # fmt: skip
    ref = _find(elev, "A-302")
    bubble = pymupdf.Rect(ref.x0 - 6, ref.y0 - 26, ref.x1 + 6, ref.y1 + 4)
    c = cloud(elev, bubble, CERTIFIER, pdf_date(12, hour=11, minute=5), pad=8)
    callout(elev, (bubble.x1 + 8, bubble.y0), "Detail 4/A-302 referenced but sheet not provided.",
            CERTIFIER, pdf_date(12, hour=11, minute=5), parent=c, group=True)  # fmt: skip
    w5 = _find(elev, "W5")
    c = cloud(elev, w5, CERTIFIER, pdf_date(12, hour=11, minute=10))
    talk = callout(elev, (w5.x1 + 8, w5.y0 - 6),
                   "W5 not shown in window schedule. Provide schedule entry.",
                   CERTIFIER, pdf_date(12, hour=11, minute=10), parent=c, group=True)  # fmt: skip
    note(
        elev,
        (w5.x1 + 40, w5.y0 - 40),
        "Added to the window schedule in revision C.",
        PRACTICE,
        pdf_date(18, hour=9),
        parent=talk,
    )  # fmt: skip  (a reply)
    ffl = _find(elev, "FFL RL 10.000")
    callout(elev, (ffl.x0, ffl.y1), "Confirm FFL relative to natural ground; show RLs on all elevations.",
            CERTIFIER, pdf_date(12, hour=11, minute=15), offset=(60.0, 60.0))  # fmt: skip
    count += 4

    # A-501 window and door schedule
    w6 = _find(sched, "W6")
    row = pymupdf.Rect(w6.x0 - 20, w6.y0 - 4, w6.x1 + g.mm(110), w6.y1 + 4)
    c = cloud(sched, row, CERTIFIER, pdf_date(12, hour=11, minute=30), pad=4)
    callout(sched, (row.x1 + 6, row.y1), "W6 is scheduled but not shown on plans or elevations. Tag or delete.",
            CERTIFIER, pdf_date(12, hour=11, minute=30), offset=(80.0, 90.0), parent=c,
            group=True)  # fmt: skip
    d5 = _find(sched, "D5")
    c = cloud(sched, d5, CERTIFIER, pdf_date(12, hour=11, minute=35), pad=6)
    note(sched, (d5.x1 + 2, d5.y0 - 2), "D5 in door schedule not tagged on the floor plan.",
         CERTIFIER, pdf_date(12, hour=11, minute=35))  # fmt: skip
    date_cell = _title_cell(sched, "DATE")
    box(sched, date_cell, CERTIFIER, pdf_date(12, hour=11, minute=40), pad=2)
    callout(sched, (date_cell.x0, date_cell.y0 + 10), "Date missing from title block.", CERTIFIER,
            pdf_date(12, hour=11, minute=40), offset=(-760.0, -320.0))  # fmt: skip
    count += 3

    # S-101 structural plan
    scale = _title_cell(struct, "SCALE")
    box(struct, scale, CERTIFIER, pdf_date(12, hour=12), pad=2)
    callout(struct, (scale.x0, scale.y0 + 10), "Scale missing from title block.", CERTIFIER,
            pdf_date(12, hour=12), offset=(-760.0, -320.0))  # fmt: skip
    l3 = _find(struct, "L3")
    c = cloud(struct, l3, CERTIFIER, pdf_date(12, hour=12, minute=5))
    callout(struct, (l3.x1 + 8, l3.y0 - 6),
            "Lintel L3 to be checked by the engineer for the revised W3 opening (now 2400).",
            CERTIFIER, pdf_date(12, hour=12, minute=5), parent=c, group=True)  # fmt: skip
    notes_heading = _find(struct, "STRUCTURAL NOTES")
    note(struct, (notes_heading.x1 + 10, notes_heading.y0),
         "Tie-down and bracing details not shown. Provide engineer's details.",
         CERTIFIER, pdf_date(12, hour=12, minute=10))  # fmt: skip
    count += 3

    g.save(doc, path, "3 Ridge Lane: certifier review (sample, made-up)")
    _subject(path, "Sample, made-up marked-up past review by a made-up certifier")
    return count  # comments; the reply joins the W5 comment


def engineer_markup(path: Path) -> int:
    """Write the engineer's markup of the 3 Ridge Lane structural plan; return its count."""
    proj = ridge_lane()
    doc, layers = g.new_doc(g.STRUCT_LAYERS)
    g.struct_plan(doc, layers, proj, proj.sheets["splan"])
    page = doc[0]
    _label(page)
    l3 = _find(page, "L3")
    c = cloud(page, l3, ENGINEER, pdf_date(14, hour=15))
    callout(page, (l3.x1 + 8, l3.y0 - 6),
            "W3 opening now 2400. Lintel L3 sized for 1800, to be re-designed. Advise architect.",
            ENGINEER, pdf_date(14, hour=15), parent=c, group=True, color=BLUE)  # fmt: skip
    b2 = _find(page, "B2")
    c = cloud(page, b2, ENGINEER, pdf_date(14, hour=15, minute=10))
    callout(page, (b2.x1 + 8, b2.y0 - 6), "Bearing for B2 not shown.", ENGINEER,
            pdf_date(14, hour=15, minute=10), parent=c, group=True, color=BLUE)  # fmt: skip
    c3 = _find(page, "C3")
    note(page, (c3.x1 + 6, c3.y0), "Column C3 base plate and footing detail to be confirmed.",
         ENGINEER, pdf_date(14, hour=15, minute=20))  # fmt: skip
    g.save(doc, path, "3 Ridge Lane: engineer markup (sample, made-up)")
    _subject(path, "Sample, made-up marked-up past review by a made-up engineer")
    return 3


def _subject(path: Path, subject: str) -> None:
    doc = pymupdf.open(path)
    meta = dict(doc.metadata or {})
    meta.update({"subject": subject, "author": "Design Review Canvas sample generator",
                 "creator": "apps/api/demo/make_company_samples.py"})  # fmt: skip
    doc.set_metadata(meta)
    doc.saveIncr()
    doc.close()


# ---------------------------------------------------------------------------
# Text documents
# ---------------------------------------------------------------------------

REQUIREMENTS = [
    "Every sheet shall show the drawing number, drawing title, revision and scale in the title block.",
    "Every sheet shall show the date of issue in the title block.",
    "Every sheet shall show the drafter's name (drawn by) in the title block.",
    "Every window and door tag shall appear in the window or door schedule.",
    "All schedule rows shall have a matching tag on the plans or elevations.",
    "All detail and section references shall resolve to sheets included in the set.",
    "The sheet list shall name every sheet issued, and only those sheets.",
    "Window and door widths in the schedules shall agree with the plan dimensions.",
    "The general notes shall include a waterproofing note for wet areas to AS 3740.",
    "Wet areas shall be detailed with the membrane extent and floor set-downs.",
    "Finished floor levels (FFL) shall be shown to all rooms.",
    "Reduced levels (RL) shall be shown on all elevations and sections.",
    "Overall dimensions shall equal the sum of the dimension strings.",
    "A north point shall be shown on every plan.",
    "The lintel schedule shall be coordinated with the window and door openings.",
    "Lintels must be re-sized by the engineer when an opening changes size.",
    "Bearings of beams and lintels shall be shown on the structural plan.",
    "Tie-down and bracing details shall be provided by the structural engineer.",
    "Smoke alarm locations shall be shown on the floor plans.",
    "Stair riser and going dimensions shall be shown on the sections.",
    "Balustrade heights shall be noted where a floor is more than 1 m above the ground.",
    "Glazing shall be noted as safety glass to AS 1288 where required.",
    "Bushfire attack level (BAL) construction requirements must be noted where applicable.",
    "Energy rating requirements must be shown on the drawings.",
    "Revisions shall be clouded and listed in the revision table on each sheet.",
]


def _text_page(
    doc: pymupdf.Document, lines: list[tuple[str, float, bool]], top: float = 60.0
) -> None:
    page = doc.new_page(width=595, height=842)
    y = top
    for text, size, bold in lines:
        if text:
            page.insert_text((50, y), text, fontsize=size, fontname="hebo" if bold else "helv")
        y += size * 1.55 if text else size


def requirements_pdf(path: Path) -> int:
    """Write the certifier's documentation requirements; return the item count."""
    lines: list[tuple[str, float, bool]] = [
        (CERTIFIER, 14, True),
        ("Construction certificate documentation requirements", 12, True),
        (
            "SAMPLE, MADE-UP DOCUMENT FOR DEMONSTRATION ONLY. Not a real certifier or standard.",
            8,
            False,
        ),
        ("Issue 3, 1 February 2025", 9, False),
        ("", 8, False),
        (
            "Drawings lodged for a construction certificate shall meet the requirements below.",
            9,
            False,
        ),
        ("", 8, False),
    ]
    sections = [
        ("TITLE BLOCKS AND SHEETS", REQUIREMENTS[0:3]),
        ("SCHEDULES AND REFERENCES", REQUIREMENTS[3:8]),
        ("WET AREAS AND LEVELS", REQUIREMENTS[8:13]),
        ("STRUCTURE", REQUIREMENTS[13:18]),
        ("SAFETY, FIRE AND ENERGY", REQUIREMENTS[18:25]),
    ]
    n = 0
    for heading, items in sections:
        lines.append((heading, 10, True))
        for item in items:
            n += 1
            lines.append((f"{n}. {item}", 9, False))
        lines.append(("", 8, False))
    lines.append(
        ("Incomplete documentation will be returned with a request for information.", 9, False)
    )
    doc = pymupdf.open()
    _text_page(doc, lines)
    doc.set_metadata({"title": "Construction certificate documentation requirements (sample, made-up)",
                      "author": CERTIFIER, "subject": "Sample, made-up requirements",
                      "creator": "apps/api/demo/make_company_samples.py"})  # fmt: skip
    doc.save(path, garbage=3, deflate=True)
    doc.close()
    return n


RFI_ITEMS = [
    ("Window W4 shown on A-102 is not in the window schedule on A-601. Provide schedule entry.",),
    ("Drawing A-201 title block has no revision. Provide revision to all sheets.",),
    ("Detail 3/A-401 referenced on A-301 but sheet A-401 not provided.",),
    ("Provide waterproofing details and notes to the bathroom and laundry (AS 3740).",),
    ("Show FFL and ceiling heights to all rooms on A-101.",),
    (
        "Window W7 width in schedule (1200) does not match plan dimension (1500) on",
        "A-101. Coordinate.",
    ),
    ("Lintel schedule S-501 not updated for widened opening D1. Engineer to confirm", "lintel L5."),
    ("Scale missing from title block of S-101.",),
]


def rfi_letter(path: Path) -> int:
    """Write the certifier's one-page request for information; return the item count."""
    lines: list[tuple[str, float, bool]] = [
        (CERTIFIER, 13, True),
        ("Building surveying and certification (made-up)", 8, False),
        ("SAMPLE, MADE-UP LETTER FOR DEMONSTRATION ONLY", 8, True),
        ("", 6, False),
        ("17 April 2025", 9, False),
        ("", 6, False),
        ("Sample Design Studio (made-up)", 9, False),
        ("", 6, False),
        ("Project: 14 Banksia Court, Sampleton (made-up)", 9, True),
        ("Re: Request for further information, construction certificate application", 9, True),
        ("", 6, False),
        (
            "We have reviewed the drawings lodged with the application. Before the construction",
            9,
            False,
        ),
        ("certificate can be issued, please address the following items.", 9, False),
        ("", 6, False),
    ]
    for n, parts in enumerate(RFI_ITEMS, start=1):
        lines.append((f"{n}. {parts[0]}", 9, False))
        for more in parts[1:]:
            lines.append((f"    {more}", 9, False))
    lines += [
        ("", 6, False),
        ("Please provide amended drawings within 14 days.", 9, False),
        ("", 6, False),
        ("Yours faithfully,", 9, False),
        ("", 6, False),
        ("Alex Sample", 9, False),
        ("Building Surveyor", 9, False),
        (CERTIFIER, 9, False),
    ]
    doc = pymupdf.open()
    _text_page(doc, lines)
    doc.set_metadata({"title": "Request for information, 14 Banksia Court (sample, made-up)",
                      "author": CERTIFIER, "subject": "Sample, made-up review letter",
                      "creator": "apps/api/demo/make_company_samples.py"})  # fmt: skip
    doc.save(path, garbage=3, deflate=True)
    doc.close()
    return len(RFI_ITEMS)


RIDGE = "3 Ridge Lane, Samplevale"
BANKSIA = "14 Banksia Court, Sampleton"
WATTLE = "7 Wattle Road, Exampleton"

REGISTER = [
    (RIDGE, "A-101", BUILDER, "D3 not in door schedule - cannot order.",
     "Added to door schedule, revision C.", "Closed", "2025-03-20"),
    (RIDGE, "S-501", BUILDER, "Lintel over W3 still shows 1800 opening, window now 2400. Confirm lintel size.",
     "Engineer re-designed L3.", "Closed", "2025-03-24"),
    (RIDGE, "A-201", CLIENT, "Can the kitchen window sill be lowered to 900?",
     "Yes, sill lowered; W3 height revised.", "Closed", "2025-03-26"),
    (RIDGE, "A-101", CERTIFIER, "Glazing to bathroom window W4 to be obscure safety glass to AS 1288.",
     "Noted in window schedule.", "Closed", "2025-03-12"),
    (BANKSIA, "A-102", BUILDER, "W4 not shown in window schedule. Need size to order.",
     "Schedule updated.", "Closed", "2025-04-22"),
    (BANKSIA, "A-601", CERTIFIER, "W9 is in the window schedule but not shown on the plans or elevations.",
     "W9 removed from schedule.", "Closed", "2025-04-17"),
    (BANKSIA, "A-301", CERTIFIER, "Section 2/A-402 referenced but A-402 not provided.",
     "A-402 issued.", "Closed", "2025-04-17"),
    (BANKSIA, "A-101", BUILDER, "Plan dimension for W7 is 1500 but schedule says 1200. Which is right?",
     "1500 is correct; schedule fixed.", "Closed", "2025-04-29"),
    (BANKSIA, "S-101", CERTIFIER, "No scale in the title block of S-101.",
     "Scale added.", "Closed", "2025-04-17"),
    (BANKSIA, "A-101", CERTIFIER, "Provide waterproofing details to the ensuite and laundry.",
     "Waterproofing note added.", "Closed", "2025-04-17"),
    (BANKSIA, "A-001", CERTIFIER, "Energy rating stamp and NatHERS requirements not shown on drawings.",
     "Added to A-001.", "Closed", "2025-04-17"),
    (WATTLE, "A-101", CERTIFIER, "Revision not shown in title block on several sheets.",
     "Revision added to all sheets.", "Closed", "2025-06-03"),
    (WATTLE, "A-102", CERTIFIER, "Show finished floor levels to all rooms and the RL of the garage slab.",
     "Levels added.", "Closed", "2025-06-03"),
    (WATTLE, "A-501", BUILDER, "D2 shown on plan but missing from door schedule.",
     "Added.", "Closed", "2025-06-10"),
    (WATTLE, "S-101", ENGINEER, "Bearing for lintel L2 not shown. Minimum 150 each end.",
     "Bearing noted.", "Closed", "2025-06-05"),
    (WATTLE, "A-101", CERTIFIER, "Smoke alarm locations not shown on the floor plan.",
     "Added.", "Closed", "2025-06-03"),
    (WATTLE, "A-201", CERTIFIER, "Date missing from title block of A-201.",
     "Date added.", "Closed", "2025-06-03"),
    (WATTLE, "A-301", BUILDER, "Overall dimension on section does not add up to the strings.",
     "", "Open", "2025-06-12"),
    (WATTLE, "A-101", CLIENT, "Please confirm the balustrade height to the deck.",
     "1000 above the deck.", "Closed", "2025-06-14"),
    (WATTLE, "S-501", ENGINEER, "Lintel L4 not updated after W6 widened to 2100. Re-size required.",
     "", "Open", "2025-06-16"),
]  # fmt: skip


def register_xlsx(path: Path) -> int:
    """Write the RFI and comment register of three past jobs; return the row count."""
    from datetime import date

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "RFI register"
    sheet.append(["RFI and comment register, past jobs (sample, made-up: not real projects)"])
    sheet.append([])
    sheet.append(["No.", "Project", "Sheet", "From", "Comment", "Response", "Status", "Date"])
    for n, (project, sheet_no, who, comment, response, status, day) in enumerate(REGISTER, start=1):
        sheet.append([n, project, sheet_no, who, comment, response or None, status,
                      date.fromisoformat(day)])  # fmt: skip
    for column, width in zip("ABCDEFGH", (6, 28, 8, 34, 70, 36, 9, 12), strict=True):
        sheet.column_dimensions[column].width = width
    for row in sheet.iter_rows(min_row=4, min_col=8, max_col=8):
        for cell in row:
            cell.number_format = "yyyy-mm-dd"
    workbook.properties.title = "RFI register, past jobs (sample, made-up)"
    workbook.properties.creator = "Design Review Canvas sample generator"
    workbook.save(path)
    return len(REGISTER)


def main() -> None:
    """Write every sample file into `apps/api/demo/company/`."""
    OUT.mkdir(parents=True, exist_ok=True)
    made = {
        "certifier-documentation-requirements.pdf": requirements_pdf(
            OUT / "certifier-documentation-requirements.pdf"
        ),
        "certifier-review-3-ridge-lane.pdf": certifier_review(
            OUT / "certifier-review-3-ridge-lane.pdf"
        ),
        "engineer-markup-3-ridge-lane.pdf": engineer_markup(
            OUT / "engineer-markup-3-ridge-lane.pdf"
        ),
        "certifier-rfi-letter-14-banksia-ct.pdf": rfi_letter(
            OUT / "certifier-rfi-letter-14-banksia-ct.pdf"
        ),
        "rfi-register-past-jobs.xlsx": register_xlsx(OUT / "rfi-register-past-jobs.xlsx"),
    }
    for name, count in made.items():
        print(f"wrote demo/company/{name} ({count} items)")


if __name__ == "__main__":
    main()
