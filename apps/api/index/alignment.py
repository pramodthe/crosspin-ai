"""Alignment of two sheets for overlay (R6.1 to R6.7) and grid-position links.

The transform maps a point on the OTHER sheet's page (points) to the BASE
sheet's page (points), in canvas 2D order [a, b, c, d, e, f]:

    x_base = a * x + c * y + e
    y_base = b * x + d * y + f

It is a similarity (move, rotation, uniform scale), fitted by least squares
to grid intersections with the same label on both sheets (design.md 3).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

from sqlmodel import Session, select

from index.models import Element, SheetRevision
from index.sheets import element_point, views_of
from reader.scale import MM_PER_PT

MISMATCH_WARNING_MM = 20.0  # R6.6
SCALE_WARNING = 0.02


@dataclass
class Alignment:
    """The result of aligning one sheet revision onto another.

    Attributes:
        transform: [a, b, c, d, e, f], other-page points to base-page points.
        method: "grid" (matched grid intersections), "manual" (two picked
            point pairs) or "sheet_position" (two revisions of one sheet).
        matched_labels: Grid intersections used, e.g. ["A/1", "C/4"].
        max_mismatch_mm: Largest remaining distance between matched points,
            in base-sheet world millimetres; None when not measurable.
        scale_factor: Uniform scale in the transform; far from 1.0 means a
            wrong sheet scale.
        warning: A message for the user, e.g. "Sheets may not share a grid
            (mismatch 35 mm)"; None when all is well.
        needs_manual_points: True when fewer than two intersections matched
            and the user must pick two point pairs (R6.5).
    """

    transform: list[float] = field(default_factory=lambda: [1, 0, 0, 1, 0, 0])
    method: str = "grid"
    matched_labels: list[str] = field(default_factory=list)
    max_mismatch_mm: float | None = None
    scale_factor: float = 1.0
    warning: str | None = None
    needs_manual_points: bool = False

    def to_dict(self) -> dict:
        """Return the alignment as plain JSON-ready data."""
        return asdict(self)


def transform_point(t: list[float], p: tuple[float, float] | list[float]) -> tuple[float, float]:
    """Apply an alignment transform [a, b, c, d, e, f] to a page point."""
    a, b, c, d, e, f = t
    return (a * p[0] + c * p[1] + e, b * p[0] + d * p[1] + f)


def fit_similarity(src: list[tuple[float, float]], dst: list[tuple[float, float]]) -> list[float]:
    """Return the similarity transform that best maps `src` points onto `dst` points.

    Least squares over all pairs (two pairs fit exactly).

    Args:
        src: Points on the other sheet, e.g. [(x, y), ...].
        dst: The matching points on the base sheet, in the same order.

    Returns:
        [a, b, c, d, e, f] as in the module docstring.

    Raises:
        ValueError: If fewer than two pairs are given or the source points coincide.
    """
    if len(src) < 2 or len(src) != len(dst):
        raise ValueError("Need at least two matching point pairs.")
    zs = [complex(*p) for p in src]
    zd = [complex(*p) for p in dst]
    ms, md = sum(zs) / len(zs), sum(zd) / len(zd)
    den = sum(abs(z - ms) ** 2 for z in zs)
    if den < 1e-9:
        raise ValueError("The picked points on the other sheet are all in the same place.")
    k = sum((d - md) * (s - ms).conjugate() for s, d in zip(zs, zd, strict=True)) / den
    off = md - k * ms
    return [k.real, k.imag, -k.imag, k.real, off.real, off.imag]


def grid_points(session: Session, rev_id: str) -> dict[str, tuple[float, float]]:
    """Return a revision's grid intersections by label, e.g. {"A/1": (560.0, 450.0)}."""
    out = {}
    for el in session.exec(
        select(Element).where(
            Element.sheet_revision_id == rev_id, Element.type == "grid_intersection"
        )
    ):
        if el.tag:
            out[el.tag.upper()] = element_point(el)
    return out


def _main_scale(session: Session, rev_id: str) -> float | None:
    views = [v for v in views_of(session, rev_id) if v.scale_denominator]
    if not views:
        return None
    return max(
        views, key=lambda v: (v.bbox_pt[2] - v.bbox_pt[0]) * (v.bbox_pt[3] - v.bbox_pt[1])
    ).scale_denominator


def _residual_mm(t, src, dst, base_scale, other_scale, scale_factor) -> float | None:
    worst = max(math.dist(transform_point(t, s), d) for s, d in zip(src, dst, strict=True))
    if base_scale:
        return round(worst * MM_PER_PT * base_scale, 1)
    if other_scale and scale_factor:
        return round(worst / scale_factor * MM_PER_PT * other_scale, 1)
    return None


def compute_alignment(
    session: Session,
    base_revision_id: str,
    other_revision_id: str,
    manual_points: dict | None = None,
) -> Alignment:
    """Find the similarity transform that stacks one sheet revision on another.

    Args:
        session: Open database session.
        base_revision_id: The sheet revision that stays put, e.g. A-101 rev A.
        other_revision_id: The sheet revision moved onto it, e.g. S-101.
        manual_points: Optional {"base": [[x, y], [x, y]], "other": [[x, y], [x, y]]}
            in page points, used instead of gridlines (R6.5).

    Returns:
        The alignment. When fewer than two grid intersections match and no
        manual points are given, `needs_manual_points` is True and the
        transform is the identity.

    Raises:
        LookupError: If either revision does not exist.
        ValueError: If manual points are given but are not two or more pairs.
    """
    base = session.get(SheetRevision, base_revision_id)
    other = session.get(SheetRevision, other_revision_id)
    if base is None or other is None:
        raise LookupError("No sheet revision with that id.")
    base_scale = _main_scale(session, base.id)
    other_scale = _main_scale(session, other.id)

    if manual_points:
        src = [tuple(p) for p in manual_points.get("other") or []]
        dst = [tuple(p) for p in manual_points.get("base") or []]
        if len(src) < 2 or len(src) != len(dst):
            raise ValueError("Pick two matching points on each sheet.")
        t = fit_similarity(src, dst)
        s = math.hypot(t[0], t[1])
        mismatch = _residual_mm(t, src, dst, base_scale, other_scale, s) if len(src) > 2 else None
        return Alignment(
            transform=t,
            method="manual",
            max_mismatch_mm=mismatch,
            scale_factor=round(s, 6),
            warning=_scale_warning(s, base_scale, other_scale),
        )

    if base.sheet_id and base.sheet_id == other.sheet_id:
        sx = base.width_pt / other.width_pt if other.width_pt else 1.0
        return Alignment(transform=[sx, 0, 0, sx, 0, 0], method="sheet_position", scale_factor=sx)

    gb, go = grid_points(session, base.id), grid_points(session, other.id)
    labels = sorted(set(gb) & set(go))
    if len(labels) < 2:
        return Alignment(
            method="grid",
            matched_labels=labels,
            needs_manual_points=True,
            warning="Fewer than two grid intersections match on both sheets. "
            "Pick two matching points on each sheet to align them.",
        )
    src = [go[label] for label in labels]
    dst = [gb[label] for label in labels]
    t = fit_similarity(src, dst)
    s = math.hypot(t[0], t[1])
    mismatch = _residual_mm(t, src, dst, base_scale, other_scale, s)
    warnings = []
    if mismatch is not None and mismatch > MISMATCH_WARNING_MM:
        warnings.append(f"Sheets may not share a grid (mismatch {mismatch:.0f} mm).")
    scale_warning = _scale_warning(s, base_scale, other_scale)
    if scale_warning:
        warnings.append(scale_warning)
    return Alignment(
        transform=[round(v, 9) for v in t],
        method="grid",
        matched_labels=labels,
        max_mismatch_mm=mismatch,
        scale_factor=round(s, 6),
        warning=" ".join(warnings) or None,
    )


def _scale_warning(s: float, base_scale: float | None, other_scale: float | None) -> str | None:
    if not (base_scale and other_scale and s):
        return None
    expected = other_scale / base_scale
    if abs(s / expected - 1) > SCALE_WARNING:
        pct = (s / expected - 1) * 100
        return (
            f"The grid spacing differs by {abs(pct):.0f} percent between the sheets; "
            "one of them may have the wrong scale."
        )
    return None
