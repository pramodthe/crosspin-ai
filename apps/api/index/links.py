"""Links between elements, inside one set and across disciplines (design.md 4.2 #13, 9.1).

Inside a set (every ready revision keeps its own links):

- `scheduled_by` (basis `same_mark`): a tag to the schedule row with the
  same mark and a matching kind, on a sheet of the same discipline.
- `references` (basis `same_mark`): a reference to the sheet-number title
  field of the sheet it names.
- `dimension_of` (basis `dimension_span`): a dimension to the tag it spans.

Each revision is linked within its own upload: a sheet in the same document
if there is one, otherwise the current revision of that sheet.

Across disciplines (current revisions only):

- `supports` (basis `named_in_row`, 0.9): a structural schedule row whose
  location names an architectural mark ("W3"), to the architectural
  schedule row and tags with that mark.
- `same_position` (basis `grid_position`, 0.6): a structural tag and the
  nearest architectural tag after aligning the two plans on their grid.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict

from sqlmodel import Session, col, delete, select

from index.alignment import MISMATCH_WARNING_MM, compute_alignment, transform_point
from index.models import Element, Link, Sheet, SheetRevision
from index.numbers import find_sheet
from index.sheets import element_point, views_of
from reader.scale import mm_length_to_pt
from reader.tags import normalise_mark, tag_kind

SAME_POSITION_MM = (
    1000.0  # a structural tag within 1 m of an architectural tag on the aligned plans
)
_ARCH_MARK = re.compile(r"(?<![A-Z0-9])([WD])\s?-?(\d{1,3}[A-Z]?)(?![0-9])")
_LINK_TYPES = ("tag", "schedule_row", "reference", "dimension", "title_field")


def _set_context(rev: SheetRevision, revs: list[SheetRevision]) -> dict[str, SheetRevision]:
    """Return, for each sheet, the revision this revision should link to."""
    out: dict[str, SheetRevision] = {}
    for r in revs:
        if r.document_id == rev.document_id:
            out[r.sheet_id] = r
    for r in revs:
        if r.sheet_id not in out and r.is_current:
            out[r.sheet_id] = r
    out[rev.sheet_id] = rev
    return out


def build_project_links(session: Session, project_id: str) -> int:
    """Rebuild every link in a project from the current element index.

    Safe to call again at any time: it replaces the project's links. Uses only
    sheet revisions with status "ready". Links involving older revisions are
    kept for the revisions they belong to, so revision compare can follow them.
    Flushes; the caller commits.

    Args:
        session: Open database session.
        project_id: The project to rebuild.

    Returns:
        The number of links stored.
    """
    session.exec(delete(Link).where(Link.project_id == project_id))
    revs = [
        r
        for r in session.exec(
            select(SheetRevision).where(
                SheetRevision.project_id == project_id, SheetRevision.status == "ready"
            )
        )
        if r.sheet_id
    ]
    if not revs:
        session.flush()
        return 0
    rev_by_id = {r.id: r for r in revs}
    elements = list(
        session.exec(
            select(Element).where(
                col(Element.sheet_revision_id).in_(list(rev_by_id)),
                col(Element.type).in_(_LINK_TYPES),
            )
        )
    )
    by_rev: dict[str, dict[str, list[Element]]] = defaultdict(lambda: defaultdict(list))
    for el in elements:
        by_rev[el.sheet_revision_id][el.type].append(el)
    sheet_number_el: dict[str, Element] = {}
    for el in elements:
        if el.type == "title_field" and (el.attributes or {}).get("field") == "sheet_number":
            sheet_number_el[el.sheet_revision_id] = el
    sheets = {s.id: s for s in session.exec(select(Sheet).where(Sheet.project_id == project_id))}
    links: list[Link] = []
    seen: set[tuple[str, str, str]] = set()

    def add(
        a: Element, b: Element, kind: str, basis: str, conf: float, cross: bool = False
    ) -> None:
        key = (a.id, b.id, kind)
        if key in seen:
            return
        seen.add(key)
        links.append(
            Link(
                project_id=project_id,
                from_element_id=a.id,
                to_element_id=b.id,
                kind=kind,
                basis=basis,
                confidence=conf,
                cross_discipline=cross,
            )
        )

    for rev in revs:
        context = _set_context(rev, revs)
        mine = by_rev[rev.id]
        # tag -> schedule row with the same mark, same discipline
        rows: dict[str, list[Element]] = defaultdict(list)
        for other in context.values():
            if other.discipline != rev.discipline:
                continue
            for row in by_rev[other.id]["schedule_row"]:
                rows[normalise_mark(row.tag or (row.attributes or {}).get("mark"))].append(row)
        for tag in mine["tag"]:
            for row in rows.get(normalise_mark(tag.tag), []):
                row_kind = (row.attributes or {}).get("schedule_kind") or row.tag_kind
                kind = tag.tag_kind or tag_kind(tag.tag)
                if row_kind and kind and row_kind != kind:
                    continue
                add(tag, row, "scheduled_by", "same_mark", 1.0 if row_kind else 0.8)
        # reference -> the sheet it names
        by_number = {
            sheets[s_id].sheet_number.upper(): r for s_id, r in context.items() if s_id in sheets
        }
        for ref in mine["reference"]:
            target = str((ref.attributes or {}).get("target_sheet") or "").upper()
            matched = find_sheet(target, by_number)
            target_rev = by_number.get(matched) if matched else None
            if target_rev and target_rev.id in sheet_number_el:
                add(
                    ref,
                    sheet_number_el[target_rev.id],
                    "references",
                    "same_mark",
                    1.0,
                    cross=target_rev.discipline != rev.discipline,
                )
        # dimension -> the tag it spans
        tags_by_id = {t.id: t for t in mine["tag"]}
        for dim in mine["dimension"]:
            tag = tags_by_id.get((dim.attributes or {}).get("related_tag_element_id"))
            if tag is not None:
                add(dim, tag, "dimension_of", "dimension_span", 0.9)

    current = [r for r in revs if r.is_current]
    arch = [r for r in current if r.discipline == "architectural"]
    struct = [r for r in current if r.discipline == "structural"]
    # supports: structural schedule row naming an architectural mark
    arch_rows: dict[str, list[Element]] = defaultdict(list)
    arch_tags: dict[str, list[Element]] = defaultdict(list)
    for r in arch:
        for row in by_rev[r.id]["schedule_row"]:
            arch_rows[normalise_mark(row.tag)].append(row)
        for tag in by_rev[r.id]["tag"]:
            arch_tags[normalise_mark(tag.tag)].append(tag)
    for r in struct:
        for row in by_rev[r.id]["schedule_row"]:
            attrs = row.attributes or {}
            text = " ".join(str(attrs.get(k) or "") for k in ("location", "description", "remarks"))
            for m in _ARCH_MARK.finditer(text.upper()):
                mark = normalise_mark(m.group(1) + m.group(2))
                for target in arch_rows.get(mark, []) + arch_tags.get(mark, []):
                    add(row, target, "supports", "named_in_row", 0.9, cross=True)
    # same_position: structural and architectural tags at the same place on the aligned grid
    for s_rev in struct:
        s_tags = by_rev[s_rev.id]["tag"]
        if not s_tags:
            continue
        for a_rev in arch:
            a_tags = by_rev[a_rev.id]["tag"]
            if not a_tags:
                continue
            al = compute_alignment(session, a_rev.id, s_rev.id)
            if al.needs_manual_points or (al.max_mismatch_mm or 0) > MISMATCH_WARNING_MM:
                continue
            scale = next(
                (v.scale_denominator for v in views_of(session, a_rev.id) if v.scale_denominator),
                None,
            )
            tol = mm_length_to_pt(SAME_POSITION_MM, scale) if scale else 30.0
            for st in s_tags:
                p = transform_point(al.transform, element_point(st))
                best = min(a_tags, key=lambda t, p=p: math.dist(p, element_point(t)))
                if math.dist(p, element_point(best)) <= tol:
                    add(st, best, "same_position", "grid_position", 0.6, cross=True)
    session.add_all(links)
    session.flush()
    return len(links)
