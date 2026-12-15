"""Sheet revisions after reading: revisions, scales, views and title fields.

Used by the reader pipeline and the sheet endpoints:

- `attach_revision` puts a read page on its sheet (by sheet number) and
  decides which revision is current (R10.1, R10.5, R10.6).
- `recompute_world` recalculates every element's millimetre values after a
  scale or view change (R3.6) and refreshes the sheet's warnings.
- `update_title_fields`, `calibrate` and `add_view` back the PATCH,
  calibrate and views endpoints.
"""

from __future__ import annotations

import math
import re

from sqlmodel import Session, select

from index.models import Element, Sheet, SheetRevision, View, new_id
from reader.scale import (
    MM_PER_PT,
    box_to_world,
    not_drawn_to_scale,
    parse_scale,
    sheet_to_world,
)
from reader.titleblock import REQUIRED_FIELDS

SCALE_MISMATCH_TOLERANCE = 0.02
_TAGGED_TYPES = {"tag", "schedule_row", "gridline", "grid_intersection"}


def revision_key(label: str | None) -> tuple:
    """Return a sort key for revision labels: "A" < "B" < "Z" < "AA"; "P1" < "P2"; "1" < "2".

    An empty label sorts before every other label.
    """
    if not label:
        return ((-1, 0, ""),)
    parts = re.findall(r"[A-Z]+|\d+", label.upper())
    if not parts:
        return ((0, 0, label.upper()),)
    return tuple((1, int(p), "") if p.isdigit() else (0, len(p), p) for p in parts)


def element_fingerprint(
    type_: str,
    tag: str | None,
    sheet_number: str | None,
    attributes: dict,
    point: tuple[float, float],
    text: str | None = None,
) -> str:
    """Return the identity of an element across revisions (design.md 5.4, review M1).

    Tagged elements use type, tag and sheet number, e.g. "tag|W3|A-101".
    Title fields and schedules use their field or name. Untagged elements
    (dimensions, notes, references) add a rounded page position so they do
    not all share one fingerprint, e.g. "dimension|A-101|@1230,450".
    """
    sn = (sheet_number or "?").upper()
    if tag and type_ in _TAGGED_TYPES:
        return f"{type_}|{tag.upper()}|{sn}"
    if type_ == "title_field":
        return f"title_field|{attributes.get('field')}|{sn}"
    if type_ == "schedule":
        return f"schedule|{attributes.get('schedule_kind') or attributes.get('name') or '?'}|{sn}"
    if type_ == "sheet_list_entry":
        return f"sheet_list_entry|{attributes.get('sheet_number')}|{sn}"
    x, y = point
    pos = f"@{int(round(x / 5.0) * 5)},{int(round(y / 5.0) * 5)}"
    if type_ == "reference" and text:
        return f"reference|{text.upper()}|{sn}|{pos}"
    return f"{type_}|{sn}|{pos}"


def element_point(el: Element) -> tuple[float, float]:
    """Return an element's reference point on the page: its stored position, else its centre."""
    p = (el.attributes or {}).get("position_pt")
    if p:
        return (float(p[0]), float(p[1]))
    b = el.bbox_pt or [0, 0, 0, 0]
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def revisions_of(session: Session, sheet_id: str) -> list[SheetRevision]:
    """Return a sheet's revisions, oldest first (by revision label, then upload order)."""
    revs = list(session.exec(select(SheetRevision).where(SheetRevision.sheet_id == sheet_id)))
    return sorted(
        revs, key=lambda r: (revision_key(r.revision), r.ingested_at is None, r.ingested_at or 0)
    )


def sheet_number_of(session: Session, rev: SheetRevision) -> str | None:
    """Return the revision's sheet number, from its sheet or its title field."""
    if rev.sheet_id:
        sheet = session.get(Sheet, rev.sheet_id)
        if sheet:
            return sheet.sheet_number
    field = title_field(session, rev.id, "sheet_number")
    return (field.attributes or {}).get("value") if field else None


def title_field(session: Session, rev_id: str, name: str) -> Element | None:
    """Return a revision's title field element by field name, or None."""
    for el in session.exec(
        select(Element).where(Element.sheet_revision_id == rev_id, Element.type == "title_field")
    ):
        if (el.attributes or {}).get("field") == name:
            return el
    return None


def attach_revision(
    session: Session, rev: SheetRevision, sheet_number: str, title: str | None
) -> Sheet:
    """Put a revision on the sheet with its sheet number and set which revision is current.

    Creates the sheet when it is new. A revision whose label is later than
    every other ready revision of the sheet becomes current. A revision whose
    label is the same or earlier is kept with `revision_conflict=True` and is
    not current until the user confirms it (R10.6).

    Args:
        session: Open database session.
        rev: The revision just read.
        sheet_number: The sheet number from its title block, e.g. "A-101".
        title: The sheet title, e.g. "GROUND FLOOR PLAN"; None if not found.

    Returns:
        The sheet.
    """
    number = sheet_number.strip().upper()
    old_sheet_id = rev.sheet_id
    sheet = session.exec(
        select(Sheet).where(Sheet.project_id == rev.project_id, Sheet.sheet_number == number)
    ).first()
    if sheet is None:
        sheet = Sheet(
            project_id=rev.project_id,
            discipline=rev.discipline,
            sheet_number=number,
            title=title or "",
        )
        session.add(sheet)
        session.flush()
    rev.sheet_id = sheet.id
    others = [
        r
        for r in session.exec(select(SheetRevision).where(SheetRevision.sheet_id == sheet.id))
        if r.id != rev.id and r.status == "ready"
    ]
    if not others:
        rev.is_current, rev.revision_conflict = True, False
    else:
        newest = max(others, key=lambda r: revision_key(r.revision))
        was_confirmed = rev.is_current and old_sheet_id == sheet.id and not rev.revision_conflict
        if was_confirmed or (
            rev.revision and revision_key(rev.revision) > revision_key(newest.revision)
        ):
            rev.is_current, rev.revision_conflict = True, False
            for r in others:
                if r.is_current:
                    r.is_current = False
                    session.add(r)
        else:
            rev.is_current, rev.revision_conflict = False, True
    if rev.is_current and title:
        sheet.title = title
    session.add(sheet)
    session.add(rev)
    if old_sheet_id and old_sheet_id != sheet.id:
        _after_leaving(session, old_sheet_id, rev.id)
    return sheet


def _after_leaving(session: Session, sheet_id: str, rev_id: str) -> None:
    """Tidy a sheet a revision moved away from: delete it if empty, else pick a current one."""
    rest = [
        r
        for r in session.exec(select(SheetRevision).where(SheetRevision.sheet_id == sheet_id))
        if r.id != rev_id
    ]
    if not rest:
        sheet = session.get(Sheet, sheet_id)
        if sheet:
            session.delete(sheet)
        return
    if not any(r.is_current for r in rest):
        ready = [r for r in rest if r.status == "ready" and not r.revision_conflict] or rest
        best = max(ready, key=lambda r: revision_key(r.revision))
        best.is_current = True
        session.add(best)


def confirm_revision(session: Session, rev: SheetRevision) -> None:
    """Make a conflicting revision current after the user confirms it (R10.6)."""
    rev.revision_conflict = False
    rev.is_current = True
    if rev.sheet_id:
        for r in session.exec(select(SheetRevision).where(SheetRevision.sheet_id == rev.sheet_id)):
            if r.id != rev.id and r.is_current:
                r.is_current = False
                session.add(r)
    session.add(rev)


def views_of(session: Session, rev_id: str) -> list[View]:
    """Return a revision's views, the automatic main view first."""
    views = list(session.exec(select(View).where(View.sheet_revision_id == rev_id)))
    return sorted(views, key=lambda v: (v.source == "user", _area(v.bbox_pt)), reverse=False)


def _area(b: list) -> float:
    return (b[2] - b[0]) * (b[3] - b[1]) if b and len(b) == 4 else 0.0


def view_for_point(views: list[View], pt: tuple[float, float] | list[float]) -> View | None:
    """Return the smallest view whose box contains a page point (else the largest view)."""
    inside = [
        v
        for v in views
        if v.bbox_pt
        and v.bbox_pt[0] <= pt[0] <= v.bbox_pt[2]
        and v.bbox_pt[1] <= pt[1] <= v.bbox_pt[3]
    ]
    if inside:
        return min(inside, key=lambda v: _area(v.bbox_pt))
    return max(views, key=lambda v: _area(v.bbox_pt)) if views else None


def world_values(el: Element, view: View | None) -> None:
    """Set an element's millimetre values from its view (None when the view has no scale)."""
    scale = view.scale_denominator if view else None
    origin = view.origin_pt if view else [0, 0]
    el.view_id = view.id if view else None
    el.bbox_mm = box_to_world(el.bbox_pt, origin, scale) if el.bbox_pt else None
    el.position_mm = sheet_to_world(element_point(el), origin, scale)
    attrs = dict(el.attributes or {})
    if el.type == "dimension" and attrs.get("end_points_pt"):
        pts = attrs["end_points_pt"]
        attrs["end_points_mm"] = [sheet_to_world(p, origin, scale) for p in pts] if scale else None
        span = math.dist(pts[0], pts[1])
        attrs["measured_mm"] = round(span * MM_PER_PT * scale, 1) if scale else None
    elif el.type == "gridline" and attrs.get("line_pt"):
        attrs["line"] = (
            [sheet_to_world(p, origin, scale) for p in attrs["line_pt"]] if scale else None
        )
    elif el.type == "grid_intersection":
        attrs["position_mm"] = el.position_mm
    el.attributes = attrs


def recompute_world(session: Session, rev: SheetRevision) -> None:
    """Recompute every element's mm values from the views, then refresh warnings (R3.6)."""
    views = views_of(session, rev.id)
    for el in session.exec(select(Element).where(Element.sheet_revision_id == rev.id)):
        world_values(el, view_for_point(views, element_point(el)))
        session.add(el)
    scaled = [v for v in views if v.scale_denominator]
    if not scaled:
        rev.scale_status = "not_set"
    elif any(v.source in ("user", "calibration") for v in scaled):
        rev.scale_status = "user"
    else:
        rev.scale_status = "set"
    refresh_warnings(session, rev)


def refresh_warnings(session: Session, rev: SheetRevision) -> None:
    """Recompute the warnings that depend on title fields and scale; keep the others."""
    keep = [
        w
        for w in (rev.warnings or [])
        if w.get("code") not in ("needs_confirmation", "scale_not_set", "scale_mismatch")
    ]
    missing = []
    to_check = []
    title_el = title_field(session, rev.id, "title")
    sheet_title = ((title_el.attributes or {}).get("value") if title_el else None) or None
    for name in REQUIRED_FIELDS:
        f = title_field(session, rev.id, name)
        attrs = (f.attributes or {}) if f else {}
        if not attrs.get("value"):
            if name == "scale" and not_drawn_to_scale(sheet_title):
                continue  # a render, palette or drawing list has no scale to give
            missing.append(name)
        elif attrs.get("to_check"):
            to_check.append(name)
    rev.needs_confirmation = bool(missing or to_check)
    if not rev.needs_confirmation:
        # The AI's "confirm it" and "not used" notes are answered once a person
        # has confirmed or typed every field.
        keep = [w for w in keep if w.get("code") not in ("vision_to_check", "vision_unconfirmed")]
    out = []
    if missing or to_check:
        parts = []
        if missing:
            parts.append(
                "Title block field not found: "
                + ", ".join(m.replace("_", " ") for m in missing)
                + ". Please type the value."
            )
        if to_check:
            parts.append(
                "Read by AI, please confirm: "
                + ", ".join(m.replace("_", " ") for m in to_check)
                + "."
            )
        out.append({"code": "needs_confirmation", "bbox_pt": None, "message": " ".join(parts)})
    if rev.scale_status == "not_set" and not not_drawn_to_scale(sheet_title):
        earlier = next((w for w in (rev.warnings or []) if w.get("code") == "scale_not_set"), None)
        out.append(
            earlier
            or {
                "code": "scale_not_set",
                "bbox_pt": None,
                "message": (
                    "No scale is set, so this sheet has no true size. Measuring is off until "
                    "you calibrate or type a scale."
                ),
            }
        )
    else:
        bad = []
        for d in session.exec(
            select(Element).where(Element.sheet_revision_id == rev.id, Element.type == "dimension")
        ):
            value, measured = (
                (d.attributes or {}).get("value_mm"),
                (d.attributes or {}).get("measured_mm"),
            )
            if value and measured and abs(measured - value) / value > SCALE_MISMATCH_TOLERANCE:
                bad.append(d)
        if bad:
            d = bad[0]
            out.append(
                {
                    "code": "scale_mismatch",
                    "bbox_pt": d.bbox_pt,
                    "message": (
                        f"{len(bad)} dimension(s) disagree with the measured length by more "
                        f"than 2 percent (e.g. {d.attributes['value_mm']} written, "
                        f"{d.attributes['measured_mm']:.0f} mm measured). The scale may be wrong."
                    ),
                }
            )
    rev.warnings = out + keep
    session.add(rev)


def set_title_field(session: Session, rev: SheetRevision, name: str, value: str | None) -> Element:
    """Store a title field typed by the user (source "user"), creating it if needed."""
    el = title_field(session, rev.id, name)
    value = value.strip() if isinstance(value, str) else value
    if el is None:
        # a field the reader did not find: place it on the title block, else the bottom-right corner
        boxes = [
            e.bbox_pt
            for e in session.exec(
                select(Element).where(
                    Element.sheet_revision_id == rev.id, Element.type == "title_field"
                )
            )
            if e.bbox_pt
        ]
        if boxes:
            box = [
                min(b[0] for b in boxes),
                min(b[1] for b in boxes),
                max(b[2] for b in boxes),
                max(b[3] for b in boxes),
            ]
        else:
            box = [rev.width_pt * 0.75, rev.height_pt * 0.8, rev.width_pt, rev.height_pt]
        el = Element(
            project_id=rev.project_id,
            sheet_revision_id=rev.id,
            type="title_field",
            bbox_pt=box,
            attributes={},
        )
    attrs = dict(el.attributes or {})
    attrs.update({"field": name, "value": value or None, "missing": not value, "source": "user"})
    attrs.pop("to_check", None)  # a person typed or confirmed it
    el.attributes = attrs
    el.text = value or None
    el.source = "user"
    el.confidence = 1.0
    session.add(el)
    return el


def update_title_fields(
    session: Session, rev: SheetRevision, fields: dict[str, str | None]
) -> None:
    """Apply title block values typed by the user (R2.7, R3.6).

    A sheet number attaches the revision to that sheet; a revision label
    re-checks which revision is current; a title renames the sheet; a scale
    such as "1:100" sets the main view's scale and recomputes millimetres.

    Raises:
        ValueError: If a scale is given that is not of the form "1:100".
    """
    scale_value = fields.get("scale")
    if scale_value is not None and scale_value.strip():
        if parse_scale(scale_value) is None:
            raise ValueError('Type the scale as "1:100".')
    for name in ("title", "revision", "scale", "sheet_number"):
        if name in fields and fields[name] is not None:
            set_title_field(session, rev, name, fields[name])
    session.flush()
    if fields.get("revision") is not None:
        rev.revision = fields["revision"].strip().upper() or None
    number = (
        title_field(session, rev.id, "sheet_number") or Element(attributes={})
    ).attributes.get("value")
    title_el = title_field(session, rev.id, "title")
    title = (title_el.attributes or {}).get("value") if title_el else None
    if number and (
        fields.get("sheet_number") is not None
        or fields.get("revision") is not None
        or not rev.sheet_id
    ):
        attach_revision(session, rev, number, title)
    elif title and rev.sheet_id and fields.get("title") is not None and rev.is_current:
        sheet = session.get(Sheet, rev.sheet_id)
        if sheet:
            sheet.title = title
            session.add(sheet)
    if scale_value is not None and parse_scale(scale_value):
        views = views_of(session, rev.id)
        main = next((v for v in views if v.source != "user"), None) or _main_view(session, rev)
        main.scale_denominator = parse_scale(scale_value)
        main.source = "user"
        session.add(main)
        session.flush()
    if rev.sheet_id:
        refingerprint(session, rev)
    recompute_world(session, rev)


def _main_view(session: Session, rev: SheetRevision) -> View:
    view = View(
        id=new_id(),
        sheet_revision_id=rev.id,
        name="Main view",
        bbox_pt=[0.0, 0.0, rev.width_pt, rev.height_pt],
        origin_pt=[0.0, 0.0],
        source="title_block",
    )
    session.add(view)
    session.flush()
    return view


def refingerprint(session: Session, rev: SheetRevision) -> None:
    """Recompute fingerprints after the sheet number changed."""
    number = sheet_number_of(session, rev)
    for el in session.exec(select(Element).where(Element.sheet_revision_id == rev.id)):
        el.fingerprint = element_fingerprint(
            el.type, el.tag, number, el.attributes or {}, element_point(el), el.text
        )
        session.add(el)


def calibrate(
    session: Session, rev: SheetRevision, p1: list[float], p2: list[float], distance_mm: float
) -> View:
    """Set the scale of the view containing `p1` from two points and their real distance (R3.3).

    Raises:
        ValueError: If the points are the same or the distance is not positive.
    """
    if distance_mm is None or distance_mm <= 0:
        raise ValueError("Type the real distance between the two points in millimetres.")
    d_pt = math.dist(p1, p2)
    if d_pt < 1.0:
        raise ValueError("Pick two different points to calibrate.")
    views = views_of(session, rev.id) or [_main_view(session, rev)]
    view = view_for_point(views, p1)
    view.scale_denominator = round(distance_mm / (d_pt * MM_PER_PT), 4)
    view.source = "calibration"
    session.add(view)
    session.flush()
    recompute_world(session, rev)
    return view


def add_view(
    session: Session, rev: SheetRevision, bbox_pt: list[float], scale: float, name: str
) -> View:
    """Add a rectangular view with its own scale; elements inside move to it (R3.5).

    Raises:
        ValueError: If the box is empty or the scale is not positive.
    """
    x0, y0, x1, y1 = bbox_pt
    if x1 <= x0 or y1 <= y0:
        raise ValueError("Draw a rectangle around the view.")
    if not scale or scale <= 0:
        raise ValueError("Give the view a scale, e.g. 1:20.")
    view = View(
        sheet_revision_id=rev.id,
        name=name or "View",
        bbox_pt=[x0, y0, x1, y1],
        origin_pt=[x0, y0],
        scale_denominator=float(scale),
        source="user",
    )
    session.add(view)
    session.flush()
    recompute_world(session, rev)
    return view
