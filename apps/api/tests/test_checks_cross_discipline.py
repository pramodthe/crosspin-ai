"""Cross-discipline check on a hand-built W3 / L3 fixture (revision compare is faked)."""

import pytest
from sqlmodel import Session, select

import index.diff as diff
from agents.wording import check_wording
from checks.cross_discipline import run_cross_discipline_check
from index.diff import ElementChange, RevisionChanges
from index.models import Finding, Notice, Run, SheetRevision
from tests import g_support
from tests.g_support import Builder

engine = g_support.engine  # the shared temp-database fixture


def build(
    session: Session, with_link: bool = True, location: str = "W3", opening: int | None = 1200
) -> dict:
    b = Builder(session)
    a101_a = b.sheet("A-101", "architectural", "A", current=False, minutes=0)
    a501_a = b.sheet("A-501", "architectural", "A", current=False, minutes=0, scale=None)
    s501 = b.sheet("S-501", "structural", "A", minutes=1, scale=None)
    a101_b = b.sheet("A-101", "architectural", "B", minutes=10)
    a501_b = b.sheet("A-501", "architectural", "B", minutes=10, scale=None)
    b.el(a101_a, "tag", [1000, 500, 1030, 520], tag="W3", tag_kind="window")
    dim_a = b.el(a101_a, "dimension", [960, 460, 1060, 480], value_mm=1200, related_tag="W3")
    tag_b = b.el(a101_b, "tag", [1000, 500, 1030, 520], tag="W3", tag_kind="window")
    dim_b = b.el(a101_b, "dimension", [940, 460, 1080, 480], value_mm=1800, related_tag="W3")
    for label, box in (("B", [100, 400, 2000, 402]), ("C", [100, 700, 2000, 702])):
        b.el(a101_b, "gridline", box, tag=label, label=label, orientation="horizontal")
    b.el(a101_b, "gridline", [1012, 100, 1014, 1400], tag="2", label="2", orientation="vertical")
    row_a = b.el(
        a501_a,
        "schedule_row",
        [100, 150, 1100, 170],
        tag="W3",
        tag_kind="window",
        mark="W3",
        width_mm=1200,
        schedule_kind="window",
    )
    row_b = b.el(
        a501_b,
        "schedule_row",
        [100, 150, 1100, 170],
        tag="W3",
        tag_kind="window",
        mark="W3",
        width_mm=1800,
        schedule_kind="window",
    )
    attrs = {"mark": "L3", "span_mm": 1500, "location": location, "schedule_kind": "lintel"}
    if opening is not None:
        attrs["opening_width_mm"] = opening
    row_l3 = b.el(s501, "schedule_row", [100, 150, 1100, 170], tag="L3", tag_kind="lintel", **attrs)
    if with_link:
        b.link(row_l3, row_b, "supports", "named_in_row", cross=True)
    session.commit()
    return {
        "pid": b.pid,
        "a101_b": a101_b,
        "a501_b": a501_b,
        "a101_a": a101_a,
        "s501": s501,
        "tag_b": tag_b.id,
        "row_b": row_b.id,
        "row_l3": row_l3.id,
        "changes": {
            a101_b: [
                ElementChange(
                    "changed",
                    "dimension",
                    None,
                    dim_b.id,
                    dim_a.id,
                    {"value_mm": [1200, 1800]},
                    [940, 460, 1080, 480],
                    "dimension 1200 -> 1800",
                    "W3",
                )
            ],
            a501_b: [
                ElementChange(
                    "changed",
                    "schedule_row",
                    "W3",
                    row_b.id,
                    row_a.id,
                    {"width_mm": [1200, 1800]},
                    [100, 150, 1100, 170],
                    "W3 width_mm 1200 -> 1800",
                )
            ],
        },
    }


@pytest.fixture
def fake_compare(monkeypatch):
    holder: dict = {}

    def compare(session, new_id, old_id):
        rev = session.get(SheetRevision, new_id)
        number = "A-101" if new_id in holder.get("a101", ()) else "A-501"
        return RevisionChanges(
            rev.sheet_id,
            number,
            old_id,
            new_id,
            "A",
            rev.revision,
            holder["changes"].get(new_id, []),
            [],
        )

    monkeypatch.setattr(diff, "compare_revisions", compare)
    return holder


def test_mismatch_pinned_on_three_sheets_with_one_notice(engine, fake_compare):
    with Session(engine) as s:
        ids = build(s)
    fake_compare.update(changes=ids["changes"], a101={ids["a101_b"]})
    with Session(engine) as s:
        result = run_cross_discipline_check(
            s, ids["pid"], [ids["a101_b"], ids["a501_b"]], "visitor"
        )
    assert len(result["findings"]) == 1
    f = result["findings"][0]
    assert (
        f["kind"] == "mismatch" and f["confidence"] == 0.9 and f["author_id"] == "cross-discipline"
    )
    assert [e["sheet_revision_id"] for e in f["evidence"]] == [
        ids["a101_b"],
        ids["a501_b"],
        ids["s501"],
    ]
    assert [e["element_id"] for e in f["evidence"]] == [ids["tag_b"], ids["row_b"], ids["row_l3"]]
    assert "1800" in f["title"] and "L3" in f["title"]
    assert len(result["notices"]) == 1
    n = result["notices"][0]
    assert n["to_discipline"] == "structural" and n["status"] == "draft"
    assert n["subject"] == "A-101 rev B: change affecting S-501"
    assert "Sheet A-101 was revised from A to B." in n["body"]
    assert (
        "1. Window W3: width 1200 -> 1800 (A-501 window schedule; A-101 grid B-C/2)." in n["body"]
    )
    assert "Affects: lintel L3 on S-501, scheduled for a 1200 opening." in n["body"]
    assert "Drafted by Design Review Canvas for review" in n["body"]
    for text in (f["title"], f["body"], n["subject"], n["body"], result["message"]):
        assert check_wording(text) == [], text
    with Session(engine) as s:
        assert s.get(Finding, f["id"]).notice_status == "draft"
        assert s.exec(select(Run)).one().kind == "cross_discipline"


def test_running_twice_creates_no_duplicates(engine, fake_compare):
    with Session(engine) as s:
        ids = build(s)
    fake_compare.update(changes=ids["changes"], a101={ids["a101_b"]})
    for _ in range(2):
        with Session(engine) as s:
            run_cross_discipline_check(s, ids["pid"], [ids["a101_b"], ids["a501_b"]])
    with Session(engine) as s:
        assert len(s.exec(select(Finding)).all()) == 1
        assert len(s.exec(select(Notice)).all()) == 1


def test_named_in_row_found_without_stored_link(engine, fake_compare):
    with Session(engine) as s:
        ids = build(s, with_link=False)
    fake_compare.update(changes=ids["changes"], a101={ids["a101_b"]})
    with Session(engine) as s:
        result = run_cross_discipline_check(s, ids["pid"], [ids["a501_b"]])
    assert [f["kind"] for f in result["findings"]] == ["mismatch"]


def test_review_needed_without_comparable_value(engine, fake_compare):
    with Session(engine) as s:
        ids = build(s, opening=None)
    # Span 1500 - 2 x 150 bearing = 1200 is comparable; remove the span too.
    with Session(engine) as s:
        from index.models import Element

        row = s.get(Element, ids["row_l3"])
        row.attributes = {k: v for k, v in row.attributes.items() if k != "span_mm"}
        s.add(row)
        s.commit()
    fake_compare.update(changes=ids["changes"], a101={ids["a101_b"]})
    with Session(engine) as s:
        result = run_cross_discipline_check(s, ids["pid"], [ids["a101_b"], ids["a501_b"]])
    assert [(f["kind"], f["confidence"]) for f in result["findings"]] == [("review_needed", 0.6)]


def test_nothing_linked_says_so_without_calling_it_safe(engine, fake_compare):
    with Session(engine) as s:
        ids = build(s, with_link=False, location="W9")
    fake_compare.update(changes=ids["changes"], a101={ids["a101_b"]})
    with Session(engine) as s:
        result = run_cross_discipline_check(s, ids["pid"], [ids["a101_b"], ids["a501_b"]])
    assert result["findings"] == [] and result["notices"] == []
    assert result["message"].startswith(
        "No linked structural elements were affected by the changes in A-101 rev B and A-501 rev B."
    )
    assert (
        "This does not mean the change is safe; it means no recorded link was found."
        in result["message"]
    )
    assert check_wording(result["message"]) == []


def test_first_revision_is_skipped(engine, fake_compare):
    with Session(engine) as s:
        ids = build(s)
        result = run_cross_discipline_check(s, ids["pid"], [ids["s501"]])
    assert result["run_id"] is None and "No earlier revision" in result["message"]
