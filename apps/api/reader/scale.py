"""Sheet-to-world transforms and scale parsing (design.md section 3).

This is the one server-side module that converts between page points and
real-world millimetres. For a view drawn at 1 : s with origin o (points):

    world_mm = (sheet_pt - o) * (25.4 / 72) * s

A view with no scale (NTS, or not found) has no world frame; the functions
return None for it.
"""

from __future__ import annotations

import re

from reader.backend import Box

MM_PER_PT = 25.4 / 72  # millimetres of paper per point

_SCALE = re.compile(r"\b1\s*:\s*(\d{1,5}(?:\.\d+)?)\b")
_NOT_SET = re.compile(
    r"\b(N\.?T\.?S\.?|NOT\s+TO\s+SCALE|AS\s+SHOWN|AS\s+INDICATED|VARIES)\b", re.IGNORECASE
)


def parse_scale(text: str | None) -> float | None:
    """Return the scale denominator written in a text, or None when there is none.

    Takes the first "1:n" form, so "1:100 @ A1, 1:200 @ A3" gives 100 (sheets
    are read at their full size). "NTS", "AS SHOWN" and empty text give None.

    Args:
        text: Text from a title block or a view title, e.g. "1:100 @ A1".

    Returns:
        The denominator, e.g. 100.0; None when the text gives no usable scale.
    """
    if not text:
        return None
    if _NOT_SET.search(text) and not _SCALE.search(text):
        return None
    m = _SCALE.search(text)
    if not m:
        return None
    value = float(m.group(1))
    return value if value > 0 else None


def is_not_to_scale(text: str | None) -> bool:
    """Return whether a scale text says the drawing is not to scale ("NTS", "AS SHOWN")."""
    return bool(text and _NOT_SET.search(text))


def sheet_to_world(
    pt: tuple[float, float] | list[float],
    origin_pt: list[float] | tuple[float, float],
    scale: float | None,
) -> list[float] | None:
    """Return the world position (mm) of a page point, or None when the view has no scale.

    Args:
        pt: The page point [x, y] in points.
        origin_pt: The view's origin [x, y] in points.
        scale: The view's scale denominator, e.g. 100; None when not set.

    Returns:
        [x, y] in millimetres, rounded to 0.001 mm; None when `scale` is None.
    """
    if not scale:
        return None
    k = MM_PER_PT * scale
    return [round((pt[0] - origin_pt[0]) * k, 3), round((pt[1] - origin_pt[1]) * k, 3)]


def world_to_sheet(
    mm: tuple[float, float] | list[float],
    origin_pt: list[float] | tuple[float, float],
    scale: float,
) -> list[float]:
    """Return the page point of a world position (mm); the inverse of `sheet_to_world`.

    Args:
        mm: The world position [x, y] in millimetres.
        origin_pt: The view's origin [x, y] in points.
        scale: The view's scale denominator, e.g. 100.

    Returns:
        [x, y] in points.

    Raises:
        ValueError: If `scale` is not positive.
    """
    if not scale or scale <= 0:
        raise ValueError("A view needs a positive scale to convert millimetres to points.")
    k = MM_PER_PT * scale
    return [mm[0] / k + origin_pt[0], mm[1] / k + origin_pt[1]]


def box_to_world(box: Box | list[float], origin_pt, scale: float | None) -> list[float] | None:
    """Return a page box [x0, y0, x1, y1] in world millimetres, or None without a scale."""
    if not scale:
        return None
    a = sheet_to_world((box[0], box[1]), origin_pt, scale)
    b = sheet_to_world((box[2], box[3]), origin_pt, scale)
    return [a[0], a[1], b[0], b[1]]


def pt_length_to_mm(length_pt: float, scale: float | None) -> float | None:
    """Return a length on the page (points) as real millimetres, or None without a scale."""
    if not scale:
        return None
    return length_pt * MM_PER_PT * scale


def mm_length_to_pt(length_mm: float, scale: float) -> float:
    """Return a real length (mm) as points on a page drawn at 1 : `scale`."""
    return length_mm / (MM_PER_PT * scale)


NOT_DRAWN_TO_SCALE = re.compile(
    r"\b(RENDERS?|RENDERINGS?|PERSPECTIVES?|AXONOMETRICS?|ISOMETRICS?|3D VIEWS?|PHOTOS?|"
    r"PAL+ET+E?S?|DRAWING (LIST|SCHEDULE|REGISTER|INDEX)|COVER( SHEET)?|TITLE SHEET)\b"
)
"""Titles of sheets that are not drawn to scale: renders, palettes, drawing lists."""


def not_drawn_to_scale(title: str | None) -> bool:
    """Return whether a sheet's title says it is not drawn to scale, so needs no scale.

    Args:
        title: The drawing title, e.g. "RENDERS PRIMARY SCHOOL" or "LEVEL 1 PLAN".

    Returns:
        True for renders, perspectives, axonometrics, palettes, drawing lists
        and cover sheets.
    """
    t = " ".join((title or "").upper().split())
    return bool(t and NOT_DRAWN_TO_SCALE.search(t))
