"""Test support for the agents workstream: temp databases and hand-built element indexes.

Nothing here uses the drawing reader; elements and links are written directly.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session

import db
from config import get_settings
from index.models import Document, Element, Link, Project, Sheet, SheetRevision, View
from llm.client import LlmClient, set_llm_client
from rules.seed import seed_project_rules
from tests.data_support import make_test_engine


def make_db(tmp_path):
    """Point the app at an empty database (SQLite, or Postgres) and force offline mode."""
    engine = make_test_engine(tmp_path)  # see tests/data_support.py
    db.set_engine(engine)
    db.init_db()
    set_llm_client(LlmClient(replace(get_settings(), llm_api_key=""), backoff_s=0))
    return engine


@pytest.fixture
def engine(tmp_path):
    eng = make_db(tmp_path)
    yield eng
    set_llm_client(None)


class Builder:
    """Write a small project by hand."""

    def __init__(self, session: Session, name: str = "Test project", seed: bool = True):
        self.s = session
        self.project = Project(name=name)
        session.add(self.project)
        session.flush()
        if seed:
            seed_project_rules(session, self.project.id)
        self.docs: dict[str, Document] = {}
        self.sheets: dict[str, Sheet] = {}
        self.t0 = datetime(2025, 12, 14, 9, 0, tzinfo=UTC)

    @property
    def pid(self) -> str:
        return self.project.id

    def sheet(
        self,
        number: str,
        discipline: str,
        revision: str | None = "A",
        current: bool = True,
        minutes: int = 0,
        scale: float | None = 100,
    ) -> str:
        doc = self.docs.get(discipline + (revision or ""))
        if doc is None:
            doc = Document(
                project_id=self.pid,
                blob_url=f"local://x/{discipline}.pdf",
                file_name=f"{discipline}.pdf",
                discipline=discipline,
            )
            self.s.add(doc)
            self.s.flush()
            self.docs[discipline + (revision or "")] = doc
        sheet = self.sheets.get(number)
        if sheet is None:
            sheet = Sheet(
                project_id=self.pid,
                discipline=discipline,
                sheet_number=number,
                title=f"{number} TITLE",
            )
            self.s.add(sheet)
            self.s.flush()
            self.sheets[number] = sheet
        rev = SheetRevision(
            project_id=self.pid,
            sheet_id=sheet.id,
            document_id=doc.id,
            page_index=0,
            discipline=discipline,
            revision=revision,
            status="ready",
            scale_status="set" if scale else "not_set",
            width_pt=2384,
            height_pt=1684,
            is_current=current,
            ingested_at=self.t0 + timedelta(minutes=minutes),
        )
        self.s.add(rev)
        self.s.flush()
        if scale:
            self.s.add(
                View(
                    sheet_revision_id=rev.id,
                    bbox_pt=[0, 0, 2384, 1684],
                    scale_denominator=scale,
                    origin_pt=[0, 0],
                )
            )
        return rev.id

    def el(
        self,
        rev: str,
        type_: str,
        bbox: list,
        tag: str | None = None,
        tag_kind: str | None = None,
        text: str | None = None,
        **attrs,
    ) -> Element:
        e = Element(
            project_id=self.pid,
            sheet_revision_id=rev,
            type=type_,
            tag=tag,
            tag_kind=tag_kind,
            text=text,
            bbox_pt=list(bbox),
            bbox_mm=[v * 25.4 / 72 * 100 for v in bbox],
            attributes=attrs,
        )
        self.s.add(e)
        self.s.flush()
        return e

    def title(self, rev: str, **fields: str | None) -> None:
        y = 1500.0
        for name, value in fields.items():
            self.el(
                rev,
                "title_field",
                [2000, y, 2300, y + 20],
                text=value,
                field=name,
                value=value,
                missing=value is None,
            )
            y += 25

    def link(
        self, a: Element, b: Element, kind: str, basis: str = "same_mark", cross: bool = False
    ) -> Link:
        li = Link(
            project_id=self.pid,
            from_element_id=a.id,
            to_element_id=b.id,
            kind=kind,
            basis=basis,
            cross_discipline=cross,
        )
        self.s.add(li)
        self.s.flush()
        return li


def mini_set(session: Session) -> dict:
    """Build a five-sheet set with known planted problems.

    Planted: D4 has no row (A-101); W6 has no row (A-201); W5 row has no tag
    (A-501); reference 5/A-301 (A-201) points to a missing sheet; W2 is
    scheduled 900 but dimensioned 1500 (A-101); A-201 has no revision;
    S-101 has no scale; A-501 has no date; A-101 notes have no waterproofing.
    """
    b = Builder(session)
    a101 = b.sheet("A-101", "architectural")
    a201 = b.sheet("A-201", "architectural", revision=None)
    a501 = b.sheet("A-501", "architectural", scale=None)
    s101 = b.sheet("S-101", "structural", scale=None)
    s501 = b.sheet("S-501", "structural", scale=None)

    b.title(
        a101,
        sheet_number="A-101",
        title="GROUND FLOOR PLAN",
        revision="A",
        scale="1:100",
        date="12.03.2025",
    )
    b.title(
        a201,
        sheet_number="A-201",
        title="ELEVATIONS",
        revision=None,
        scale="1:100",
        date="12.03.2025",
    )
    b.title(a501, sheet_number="A-501", title="SCHEDULES", revision="A", scale="NTS", date=None)
    b.title(
        s101,
        sheet_number="S-101",
        title="STRUCTURAL PLAN",
        revision="A",
        scale=None,
        date="12.03.2025",
    )
    b.title(
        s501,
        sheet_number="S-501",
        title="LINTEL SCHEDULE",
        revision="A",
        scale="NTS",
        date="12.03.2025",
    )

    w1 = b.el(a101, "tag", [400, 300, 430, 320], tag="W1", tag_kind="window", text="W1")
    w2 = b.el(a101, "tag", [700, 300, 730, 320], tag="W2", tag_kind="window", text="W2")
    d1 = b.el(a101, "tag", [400, 600, 430, 620], tag="D1", tag_kind="door", text="D1")
    d4 = b.el(a101, "tag", [900, 600, 930, 620], tag="D4", tag_kind="door", text="D4")
    dim_w1 = b.el(
        a101,
        "dimension",
        [380, 260, 450, 280],
        text="1200",
        value_mm=1200,
        related_tag="W1",
        end_points_pt=[[380, 270], [414.0157, 270]],
    )
    dim_w2 = b.el(
        a101,
        "dimension",
        [680, 260, 760, 280],
        text="1500",
        value_mm=1500,
        related_tag="W2",
        end_points_pt=[[680, 270], [722.52, 270]],
    )
    b.el(
        a101,
        "note",
        [1700, 100, 2300, 300],
        text="GENERAL NOTES 1. ALL DIMENSIONS IN MM. 2. CHECK ON SITE.",
        kind="notes",
    )
    b.el(a101, "note", [500, 500, 600, 520], text="LIVING", kind="label")
    b.el(
        a101,
        "reference",
        [1000, 900, 1040, 940],
        text="1/A-201",
        detail_number="1",
        target_sheet="A-201",
    )
    b.el(
        a101,
        "gridline",
        [300, 100, 302, 1400],
        tag="1",
        text="1",
        label="1",
        orientation="vertical",
    )
    b.el(
        a101,
        "gridline",
        [100, 200, 2000, 202],
        tag="A",
        text="A",
        label="A",
        orientation="horizontal",
    )

    w1e = b.el(a201, "tag", [400, 300, 430, 320], tag="W1", tag_kind="window", text="W1")
    b.el(a201, "tag", [800, 300, 830, 320], tag="W6", tag_kind="window", text="W6")
    b.el(
        a201,
        "reference",
        [1000, 900, 1040, 940],
        text="5/A-301",
        detail_number="5",
        target_sheet="A-301",
    )
    b.el(a201, "note", [500, 1000, 700, 1020], text="NORTH ELEVATION", kind="label")

    b.el(a501, "schedule", [100, 100, 1100, 400], text="WINDOW SCHEDULE", schedule_kind="window")
    row_w1 = b.el(
        a501,
        "schedule_row",
        [100, 150, 1100, 170],
        tag="W1",
        tag_kind="window",
        mark="W1",
        width_mm=1200,
        height_mm=1500,
        schedule_kind="window",
    )
    row_w2 = b.el(
        a501,
        "schedule_row",
        [100, 175, 1100, 195],
        tag="W2",
        tag_kind="window",
        mark="W2",
        width_mm=900,
        height_mm=1200,
        schedule_kind="window",
    )
    b.el(
        a501,
        "schedule_row",
        [100, 200, 1100, 220],
        tag="W5",
        tag_kind="window",
        mark="W5",
        width_mm=1800,
        height_mm=1500,
        schedule_kind="window",
    )
    b.el(
        a501, "tag", [110, 152, 130, 168], tag="W5", tag_kind="window", text="W5"
    )  # mark printed in the table
    b.el(a501, "schedule", [100, 500, 1100, 700], text="DOOR SCHEDULE", schedule_kind="door")
    row_d1 = b.el(
        a501,
        "schedule_row",
        [100, 550, 1100, 570],
        tag="D1",
        tag_kind="door",
        mark="D1",
        width_mm=920,
        height_mm=2040,
        schedule_kind="door",
    )

    l1 = b.el(s101, "tag", [400, 280, 430, 300], tag="L1", tag_kind="lintel", text="L1")
    row_l1 = b.el(
        s501,
        "schedule_row",
        [100, 150, 1100, 170],
        tag="L1",
        tag_kind="lintel",
        mark="L1",
        opening_width_mm=1200,
        span_mm=1500,
        location="W1",
        schedule_kind="lintel",
    )

    for tag, row in ((w1, row_w1), (w1e, row_w1), (w2, row_w2), (d1, row_d1), (l1, row_l1)):
        b.link(tag, row, "scheduled_by")
    b.link(dim_w1, w1, "dimension_of", "dimension_span")
    b.link(dim_w2, w2, "dimension_of", "dimension_span")
    b.link(row_l1, row_w1, "supports", "named_in_row", cross=True)
    session.commit()
    return {
        "project_id": b.pid,
        "a101": a101,
        "a201": a201,
        "a501": a501,
        "s101": s101,
        "s501": s501,
        "builder": b,
        "d4": d4.id,
        "w2": w2.id,
        "row_w1": row_w1.id,
    }
