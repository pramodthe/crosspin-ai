"""Revision compare: what changed between two revisions of one sheet (R10.2, R10.3).

The dataclasses are the contract used by the cross-discipline check (agents
workstream); keep their fields.

Tagged elements (tags, schedule rows, gridlines, title fields) are matched by
fingerprint; untagged ones (dimensions, notes, references) by type and the
nearest position (spec review M1). A dimension carries the tag it spans as
`related_tag`, so "W3 widened" is seen through its dimension as well as its
schedule row. Line work is compared segment by segment: pieces present in
only one revision (5 mm world tolerance) are clustered into change regions.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlmodel import Session, select

from index.models import Element, Sheet, SheetRevision, SnapGeometry
from index.sheets import element_point, views_of
from reader.backend import Seg
from reader.geometry import (
    SpatialIndex,
    box_distance,
    box_expand,
    box_union,
    boxes_overlap,
    point_seg_distance,
    seg_box,
    seg_len,
)
from reader.scale import MM_PER_PT, mm_length_to_pt

UNCHANGED_MM = 5.0  # R10.3: geometry within 5 mm counts as unchanged
MATCH_RADIUS_PT = 30.0  # untagged elements further apart than this are different elements
CLUSTER_PT = 15.0  # change pieces closer than this form one region
NEAR_TAG_PT = 60.0  # a region this close to a tag is attached to it
_KEYED = {
    "tag",
    "schedule_row",
    "gridline",
    "grid_intersection",
    "title_field",
    "schedule",
    "sheet_list_entry",
}
_UNKEYED = {"dimension", "note", "reference"}
_IGNORED = {
    "position_pt",
    "cells",
    "row_index",
    "text_bbox_pt",
    "label_bbox_pt",
    "end_points_pt",
    "end_points_mm",
    "span_pt",
    "measured_mm",
    "line_pt",
    "line",
    "bubbles_pt",
    "position_mm",
    "related_tag_element_id",
    "missing",
    "headers",
    "row_count",
    "line_count",
    "related_tag",
    "enclosing_shape",
    "style",
    "schedule_name",
}


@dataclass
class ElementChange:
    """One element that was added, removed, changed or moved between revisions.

    Attributes:
        kind: "added", "removed", "changed" or "moved".
        element_type: The element type, e.g. "schedule_row" or "dimension".
        tag: The element's tag or mark, e.g. "W3"; None when it has none.
        new_element_id: The element in the new revision; None when removed.
        old_element_id: The element in the old revision; None when added.
        changed_attributes: Attribute name to [old, new], e.g.
            {"width_mm": [1200, 1800]}. Empty for added or removed.
        bbox_pt: Where to highlight it: on the new revision, or on the old
            revision when removed.
        description: One line for people, e.g. "W3 width_mm 1200 -> 1800".
        related_tag: For an untagged element (a dimension), the tag it is
            linked to, e.g. "W3"; None otherwise.
    """

    kind: str
    element_type: str
    tag: str | None
    new_element_id: str | None
    old_element_id: str | None
    changed_attributes: dict[str, list[Any]] = field(default_factory=dict)
    bbox_pt: list[float] = field(default_factory=list)
    description: str = ""
    related_tag: str | None = None


@dataclass
class ChangeRegion:
    """A region where line work changed (R10.3).

    Attributes:
        kind: "added" (lines only in the new revision) or "removed".
        bbox_pt: The region on the new revision's page.
        near_element_id: The nearest tagged element in the new revision, if close.
        near_tag: That element's tag, e.g. "W3"; None when the region stands alone.
    """

    kind: str
    bbox_pt: list[float]
    near_element_id: str | None = None
    near_tag: str | None = None


@dataclass
class RevisionChanges:
    """Everything that changed between two revisions of one sheet."""

    sheet_id: str
    sheet_number: str
    old_revision_id: str
    new_revision_id: str
    old_revision: str | None
    new_revision: str | None
    element_changes: list[ElementChange] = field(default_factory=list)
    regions: list[ChangeRegion] = field(default_factory=list)

    def to_dict(self) -> dict:
        """Return the changes as plain JSON-ready data."""
        return asdict(self)


def compare_revisions(
    session: Session, new_revision_id: str, old_revision_id: str
) -> RevisionChanges:
    """Compare two ingested revisions of the same sheet.

    Args:
        session: Open database session.
        new_revision_id: The later sheet revision.
        old_revision_id: The earlier sheet revision of the same sheet.

    Returns:
        Element changes (matched by fingerprint, or by position for untagged
        elements such as dimensions) and changed line-work regions. Empty lists
        when nothing changed.

    Raises:
        ValueError: If the revisions belong to different sheets or are not ready.
    """
    new = session.get(SheetRevision, new_revision_id)
    old = session.get(SheetRevision, old_revision_id)
    if new is None or old is None:
        raise ValueError("No sheet revision with that id.")
    if not new.sheet_id or new.sheet_id != old.sheet_id:
        raise ValueError("The two revisions belong to different sheets.")
    if new.status != "ready" or old.status != "ready":
        raise ValueError("Both revisions must be read (status ready) before they can be compared.")
    sheet = session.get(Sheet, new.sheet_id)
    scale = next(
        (v.scale_denominator for v in views_of(session, new.id) if v.scale_denominator), None
    )
    tol_pt = max(mm_length_to_pt(UNCHANGED_MM, scale), 0.3) if scale else 1.0
    new_els = _elements(session, new.id)
    old_els = _elements(session, old.id)
    result = RevisionChanges(
        sheet_id=new.sheet_id,
        sheet_number=sheet.sheet_number if sheet else "",
        old_revision_id=old.id,
        new_revision_id=new.id,
        old_revision=old.revision,
        new_revision=new.revision,
    )
    for n, o in _pairs(new_els, old_els):
        change = _change(n, o, tol_pt, scale)
        if change is not None:
            result.element_changes.append(change)
    tags = [e for e in new_els if e.type == "tag"]
    result.regions = _regions(_segments(session, new.id), _segments(session, old.id), tol_pt, tags)
    return result


def _elements(session: Session, rev_id: str) -> list[Element]:
    return [
        e
        for e in session.exec(select(Element).where(Element.sheet_revision_id == rev_id))
        if e.type in _KEYED | _UNKEYED
    ]


def _segments(session: Session, rev_id: str) -> list[Seg]:
    snap = session.get(SnapGeometry, rev_id)
    return [tuple(s) for s in ((snap.data or {}).get("segments") or [])] if snap else []


def _key(el: Element) -> str:
    # the fingerprint without the sheet number part, so a renumbered sheet still matches
    parts = (el.fingerprint or "").split("|")
    return "|".join(parts[:2]) if parts else el.type


def _greedy(news: list[Element], olds: list[Element], radius: float | None):
    cands = []
    for i, n in enumerate(news):
        for j, o in enumerate(olds):
            d = math.dist(element_point(n), element_point(o))
            if radius is None or d <= radius:
                cands.append((d, i, j))
    cands.sort()
    used_n, used_o, pairs = set(), set(), []
    for _, i, j in cands:
        if i in used_n or j in used_o:
            continue
        used_n.add(i)
        used_o.add(j)
        pairs.append((news[i], olds[j]))
    pairs += [(n, None) for i, n in enumerate(news) if i not in used_n]
    pairs += [(None, o) for j, o in enumerate(olds) if j not in used_o]
    return pairs


def _pairs(new_els: list[Element], old_els: list[Element]):
    """Pair each new element with its old counterpart (None when added or removed)."""
    groups: dict[tuple[str, str], tuple[list[Element], list[Element]]] = defaultdict(
        lambda: ([], [])
    )
    for el in new_els:
        key = ("k", _key(el)) if el.type in _KEYED else ("u", el.type)
        groups[key][0].append(el)
    for el in old_els:
        key = ("k", _key(el)) if el.type in _KEYED else ("u", el.type)
        groups[key][1].append(el)
    out = []
    for (mode, _), (news, olds) in sorted(groups.items()):
        out += _greedy(news, olds, None if mode == "k" else MATCH_RADIUS_PT)
    return out


def _comparable(el: Element) -> dict:
    attrs = {k: v for k, v in (el.attributes or {}).items() if k not in _IGNORED}
    if el.type in ("note", "reference"):
        attrs["text"] = el.text
    return attrs


def _label(el: Element) -> str:
    if el.tag:
        return el.tag
    if el.type == "title_field":
        return f"title {(el.attributes or {}).get('field')}"
    if el.type == "dimension":
        rel = (el.attributes or {}).get("related_tag")
        return f"dimension{f' of {rel}' if rel else ''} {el.text or ''}".strip()
    text = (el.text or "").split("\n")[0]
    return f"{el.type} {text[:40]}".strip()


def _change(
    n: Element | None, o: Element | None, tol_pt: float, scale: float | None
) -> ElementChange | None:
    if n is not None and o is None:
        return ElementChange(
            "added",
            n.type,
            n.tag,
            n.id,
            None,
            {},
            list(n.bbox_pt),
            f"{_label(n)} added",
            (n.attributes or {}).get("related_tag"),
        )
    if o is not None and n is None:
        return ElementChange(
            "removed",
            o.type,
            o.tag,
            None,
            o.id,
            {},
            list(o.bbox_pt),
            f"{_label(o)} removed",
            (o.attributes or {}).get("related_tag"),
        )
    na, oa = _comparable(n), _comparable(o)
    changed = {
        k: [oa.get(k), na.get(k)] for k in sorted(set(na) | set(oa)) if na.get(k) != oa.get(k)
    }
    related = (n.attributes or {}).get("related_tag") or (o.attributes or {}).get("related_tag")
    if changed:
        if n.type == "dimension" and "value_mm" in changed:
            old_v, new_v = changed["value_mm"]
            desc = f"Dimension{f' of {related}' if related else ''}: {old_v} -> {new_v}"
        elif n.type == "title_field" and set(changed) == {"value"}:
            old_v, new_v = changed["value"]
            desc = f"Title block {(n.attributes or {}).get('field')}: {old_v} -> {new_v}"
        else:
            desc = "; ".join(f"{_label(n)} {k} {v[0]} -> {v[1]}" for k, v in changed.items())
        return ElementChange(
            "changed", n.type, n.tag, n.id, o.id, changed, list(n.bbox_pt), desc, related
        )
    moved = math.dist(element_point(n), element_point(o))
    if moved > tol_pt:
        dist = f"{moved * MM_PER_PT * scale:.0f} mm" if scale else f"{moved:.1f} pt on the page"
        return ElementChange(
            "moved",
            n.type,
            n.tag,
            n.id,
            o.id,
            {},
            list(n.bbox_pt),
            f"{_label(n)} moved {dist}",
            related,
        )
    return None


def _uncovered(a_segs: list[Seg], b_segs: list[Seg], tol: float) -> list[Seg]:
    """Return the parts of segments in `a_segs` that no segment in `b_segs` lies along."""
    exact = {tuple(round(v, 1) for v in s) for s in b_segs}
    exact |= {(k[2], k[3], k[0], k[1]) for k in list(exact)}
    index = SpatialIndex(40.0)
    for s in b_segs:
        index.add(seg_box(s))
    out: list[Seg] = []
    for s in a_segs:
        if tuple(round(v, 1) for v in s) in exact:
            continue
        ln = seg_len(s)
        if ln < 0.5:
            continue
        ux, uy = (s[2] - s[0]) / ln, (s[3] - s[1]) / ln
        near = [b_segs[i] for i in index.query(box_expand(seg_box(s), tol + 1))]
        near = [
            b
            for b in near
            if seg_len(b) > 0
            and abs(ux * (b[3] - b[1]) / seg_len(b) - uy * (b[2] - b[0]) / seg_len(b)) < 0.05
        ]
        steps = max(2, min(400, int(ln / 1.0)))
        run_start = None
        for k in range(steps + 1):
            t = ln * k / steps
            px, py = s[0] + ux * t, s[1] + uy * t
            covered = any(point_seg_distance(px, py, b) <= tol for b in near)
            if not covered and run_start is None:
                run_start = t
            if (covered or k == steps) and run_start is not None:
                end = t if not covered else ln * (k - 1) / steps
                if end - run_start >= 1.0:
                    out.append(
                        (
                            s[0] + ux * run_start,
                            s[1] + uy * run_start,
                            s[0] + ux * end,
                            s[1] + uy * end,
                        )
                    )
                run_start = None
    return out


def _clusters(boxes: list) -> list[list[int]]:
    """Group boxes that lie within CLUSTER_PT of each other; return index lists."""
    parent = list(range(len(boxes)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    index = SpatialIndex(40.0)
    for i, b in enumerate(boxes):
        for j in index.query(box_expand(b, CLUSTER_PT)):
            if boxes_overlap(b, boxes[j], CLUSTER_PT):
                parent[find(i)] = find(j)
        index.add(b)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(boxes)):
        groups[find(i)].append(i)
    return list(groups.values())


def _regions(
    new_segs: list[Seg], old_segs: list[Seg], tol: float, tags: list[Element]
) -> list[ChangeRegion]:
    out: list[ChangeRegion] = []
    for kind, pieces in (
        ("added", _uncovered(new_segs, old_segs, tol)),
        ("removed", _uncovered(old_segs, new_segs, tol)),
    ):
        boxes = [seg_box(p) for p in pieces]
        for members in _clusters(boxes):
            if sum(seg_len(pieces[i]) for i in members) < 2.0:
                continue
            box = box_expand(box_union(boxes[i] for i in members), 2.0)
            near = min(tags, key=lambda t, b=box: box_distance(b, tuple(t.bbox_pt)), default=None)
            if near is not None and box_distance(box, tuple(near.bbox_pt)) > NEAR_TAG_PT:
                near = None
            out.append(
                ChangeRegion(
                    kind,
                    [round(v, 2) for v in box],
                    near.id if near else None,
                    near.tag if near else None,
                )
            )
    out.sort(key=lambda r: (r.bbox_pt[1], r.bbox_pt[0]))
    return out
