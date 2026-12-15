"""Index tests on sample set A: alignment, revision compare, links, revisions."""

from __future__ import annotations

import math

import pytest
from sqlmodel import select

from index.alignment import compute_alignment, fit_similarity, transform_point
from index.diff import compare_revisions
from index.links import build_project_links
from index.models import Element, Link, Project, Sheet, SheetRevision
from index.sheets import calibrate, revision_key, update_title_fields
from tests.test_reader_helpers import (  # noqa: F401
    SET_A,
    db_session_fixture,
    ingest_file,
    load_set_a,
    revision,
)


def test_alignment_of_a101_and_s101_is_within_20_mm(db_session):
    project, _ = load_set_a(db_session, with_rev_b=False)
    a101 = revision(db_session, project.id, "A-101", "A")
    s101 = revision(db_session, project.id, "S-101", "A")
    al = compute_alignment(db_session, a101.id, s101.id)
    assert al.method == "grid"
    assert not al.needs_manual_points
    assert len(al.matched_labels) == 12
    assert al.max_mismatch_mm is not None and al.max_mismatch_mm < 20
    assert al.scale_factor == pytest.approx(1.0, abs=1e-3)
    assert al.warning is None


def test_alignment_without_grid_asks_for_points(db_session):
    project, _ = load_set_a(db_session, with_rev_b=False)
    a101 = revision(db_session, project.id, "A-101", "A")
    a201 = revision(db_session, project.id, "A-201", None)
    al = compute_alignment(db_session, a101.id, a201.id)
    assert al.needs_manual_points and al.transform == [1, 0, 0, 1, 0, 0]
    manual = compute_alignment(
        db_session, a101.id, a201.id, {"base": [[0, 0], [100, 0]], "other": [[10, 10], [60, 10]]}
    )
    assert manual.method == "manual"
    assert transform_point(manual.transform, (60, 10)) == pytest.approx((100, 0))
    assert manual.scale_factor == pytest.approx(2.0)


def test_two_revisions_of_one_sheet_align_by_position(db_session):
    project, _ = load_set_a(db_session)
    a = revision(db_session, project.id, "A-101", "A")
    b = revision(db_session, project.id, "A-101", "B")
    al = compute_alignment(db_session, b.id, a.id)
    assert al.method == "sheet_position" and al.transform == [1.0, 0, 0, 1.0, 0, 0]


def test_fit_similarity_recovers_rotation_scale_and_move():
    angle, s, move = math.radians(30), 1.7, (12.0, -40.0)
    src = [(0, 0), (100, 0), (50, 80), (-30, 20)]
    dst = [
        (
            s * (x * math.cos(angle) - y * math.sin(angle)) + move[0],
            s * (x * math.sin(angle) + y * math.cos(angle)) + move[1],
        )
        for x, y in src
    ]
    t = fit_similarity(src, dst)
    for p, q in zip(src, dst, strict=True):
        assert transform_point(t, p) == pytest.approx(q, abs=1e-6)


def test_compare_a501_finds_w3_width_change(db_session):
    project, _ = load_set_a(db_session)
    new = revision(db_session, project.id, "A-501", "B")
    old = revision(db_session, project.id, "A-501", "A")
    changes = compare_revisions(db_session, new.id, old.id)
    rows = [c for c in changes.element_changes if c.element_type == "schedule_row"]
    assert len(rows) == 1
    assert rows[0].kind == "changed" and rows[0].tag == "W3"
    assert rows[0].changed_attributes == {"width_mm": [1200, 1800]}
    assert changes.sheet_number == "A-501"
    assert (changes.old_revision, changes.new_revision) == ("A", "B")


def test_compare_a101_finds_w3_dimension_change_and_regions(db_session):
    project, _ = load_set_a(db_session)
    new = revision(db_session, project.id, "A-101", "B")
    old = revision(db_session, project.id, "A-101", "A")
    changes = compare_revisions(db_session, new.id, old.id)
    dims = [c for c in changes.element_changes if c.element_type == "dimension"]
    assert len(dims) == 1
    assert dims[0].kind == "changed"
    assert dims[0].related_tag == "W3"
    assert dims[0].changed_attributes["value_mm"] == [1200, 1800]
    assert not [c for c in changes.element_changes if c.element_type == "tag"]
    assert changes.regions, "line work around W3 changed"
    assert {r.near_tag for r in changes.regions} == {"W3"}
    assert {r.kind for r in changes.regions} == {"added", "removed"}


def test_compare_rejects_different_sheets(db_session):
    project, _ = load_set_a(db_session, with_rev_b=False)
    a = revision(db_session, project.id, "A-101", "A")
    s = revision(db_session, project.id, "S-101", "A")
    with pytest.raises(ValueError):
        compare_revisions(db_session, a.id, s.id)


def _linked(session, kind):
    out = []
    for link in session.exec(select(Link).where(Link.kind == kind)):
        a, b = session.get(Element, link.from_element_id), session.get(Element, link.to_element_id)
        sa = session.get(Sheet, session.get(SheetRevision, a.sheet_revision_id).sheet_id)
        sb = session.get(Sheet, session.get(SheetRevision, b.sheet_revision_id).sheet_id)
        out.append((a, sa.sheet_number, b, sb.sheet_number, link))
    return out


def test_build_project_links_creates_l3_supports_w3(db_session):
    project, _ = load_set_a(db_session)
    count = build_project_links(db_session, project.id)
    db_session.commit()
    assert count > 0
    supports = _linked(db_session, "supports")
    l3 = [(b, sb, link) for a, sa, b, sb, link in supports if a.tag == "L3" and sa == "S-501"]
    targets = {(b.type, sb) for b, sb, _ in l3}
    assert ("schedule_row", "A-501") in targets
    assert ("tag", "A-101") in targets
    for b, _sb, link in l3:
        assert b.tag == "W3" and link.basis == "named_in_row" and link.confidence == 0.9
        assert link.cross_discipline
        # cross-discipline links point at current revisions only (rev B)
        assert db_session.get(SheetRevision, b.sheet_revision_id).is_current
    same = _linked(db_session, "same_position")
    assert any(a.tag == "L3" and b.tag == "W3" for a, _, b, _, _ in same)


def test_links_inside_the_set(db_session):
    project, _ = load_set_a(db_session, with_rev_b=False)
    build_project_links(db_session, project.id)
    scheduled = {(a.tag, sa) for a, sa, b, sb, _ in _linked(db_session, "scheduled_by")}
    assert ("W2", "A-101") in scheduled and ("L3", "S-101") in scheduled
    assert ("D4", "A-101") not in scheduled  # e1: no row
    assert ("W6", "A-201") not in scheduled  # e7: no row
    refs = {(a.text, sb) for a, sa, b, sb, _ in _linked(db_session, "references")}
    assert ("1/A-201", "A-201") in refs
    assert not any(text == "5/A-301" for text, _ in refs)  # e3: unresolved
    dims = {
        (a.attributes["related_tag"], b.tag)
        for a, _, b, _, _ in _linked(db_session, "dimension_of")
    }
    assert ("W2", "W2") in dims and ("D2", "D2") in dims


def test_old_revisions_keep_their_own_links(db_session):
    project, _ = load_set_a(db_session)
    build_project_links(db_session, project.id)
    old_tag = next(
        e
        for e in db_session.exec(select(Element).where(Element.tag == "W3", Element.type == "tag"))
        if db_session.get(SheetRevision, e.sheet_revision_id).revision == "A"
        and db_session.get(SheetRevision, e.sheet_revision_id).discipline == "architectural"
        and db_session.get(
            Sheet, db_session.get(SheetRevision, e.sheet_revision_id).sheet_id
        ).sheet_number
        == "A-101"
    )
    link = db_session.exec(
        select(Link).where(Link.from_element_id == old_tag.id, Link.kind == "scheduled_by")
    ).one()
    row = db_session.get(Element, link.to_element_id)
    assert row.attributes["width_mm"] == 1200  # rev A tag links to the rev A schedule


def test_revision_b_becomes_current_and_same_revision_conflicts(db_session):
    project, _ = load_set_a(db_session)
    a = revision(db_session, project.id, "A-101", "A")
    b = revision(db_session, project.id, "A-101", "B")
    assert b.is_current and not a.is_current and not b.revision_conflict
    # uploading rev A again: same revision as stored -> conflict, not current (R10.6)
    _, again = ingest_file(
        db_session, project.id, SET_A / "set-a-rev-a-architectural.pdf", "architectural"
    )
    dup = next(r for r in again if r.page_index == 0)
    assert dup.revision == "A" and dup.revision_conflict and not dup.is_current
    db_session.refresh(b)
    assert b.is_current


def test_revision_labels_sort():
    assert revision_key("A") < revision_key("B") < revision_key("Z") < revision_key("AA")
    assert revision_key("P1") < revision_key("P2") < revision_key("P10")
    assert revision_key(None) < revision_key("A")


def test_typed_scale_and_calibration_recompute_mm(db_session):
    project = Project(name="t")
    db_session.add(project)
    db_session.commit()
    _, revs = ingest_file(
        db_session, project.id, SET_A / "set-a-rev-a-architectural.pdf", "architectural"
    )
    a501 = next(r for r in revs if r.page_index == 2)
    assert a501.scale_status == "not_set"
    row = db_session.exec(
        select(Element).where(Element.sheet_revision_id == a501.id, Element.type == "schedule_row")
    ).first()
    assert row.bbox_mm is None
    update_title_fields(db_session, a501, {"scale": "1:50"})
    db_session.commit()
    db_session.refresh(row)
    assert a501.scale_status == "user" and row.bbox_mm is not None
    assert "scale_not_set" not in {w["code"] for w in a501.warnings}
    # calibrate: 100 points = 3528 mm means 1:100
    calibrate(db_session, a501, [0, 0], [100, 0], 3527.78)
    db_session.commit()
    db_session.refresh(row)
    assert row.bbox_mm[0] == pytest.approx(row.bbox_pt[0] * 35.2778, rel=1e-3)


def test_typed_revision_clears_needs_confirmation(db_session):
    project = Project(name="t")
    db_session.add(project)
    db_session.commit()
    _, revs = ingest_file(
        db_session, project.id, SET_A / "set-a-rev-a-architectural.pdf", "architectural"
    )
    a201 = next(r for r in revs if r.page_index == 1)
    assert a201.needs_confirmation and a201.revision is None
    update_title_fields(db_session, a201, {"revision": "a"})
    db_session.commit()
    assert not a201.needs_confirmation and a201.revision == "A"


def test_scanned_page_is_unsupported_and_unassigned(db_session, tmp_path):
    import pymupdf

    from index.serialize import project_detail

    doc = pymupdf.open()
    doc.new_page(width=842, height=595)
    path = tmp_path / "scan.pdf"
    doc.save(path)
    project = Project(name="scan")
    db_session.add(project)
    db_session.commit()
    _, revs = ingest_file(db_session, project.id, path, "architectural")
    assert revs[0].status == "unsupported" and revs[0].sheet_id is None
    assert "scanned" in revs[0].status_reason
    detail = project_detail(db_session, project)
    assert [r["status"] for r in detail["unassigned_revisions"]] == ["unsupported"]


def test_flattened_page_with_outlines_but_no_text_is_unsupported(db_session, tmp_path):
    """A flattened export has thousands of paths and no text; it must not read as ready."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    shape = page.new_shape()
    for i in range(20):
        shape.draw_rect(pymupdf.Rect(40 + i * 10, 40, 46 + i * 10, 200))
    shape.finish(width=0.5)
    shape.commit()
    path = tmp_path / "flattened.pdf"
    doc.save(path)
    project = Project(name="flattened")
    db_session.add(project)
    db_session.commit()
    _, revs = ingest_file(db_session, project.id, path, "architectural")
    assert revs[0].status == "unsupported" and revs[0].sheet_id is None
    assert "text layer" in revs[0].status_reason
