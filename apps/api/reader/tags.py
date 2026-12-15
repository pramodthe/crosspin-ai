"""Tag stage: window, door, lintel, beam, column and footing marks on the drawing.

A tag is a whole text line matching a pattern for the sheet's discipline
(window `W3`, door `D4`, lintel `L3`, beam `B1`, column `C2`, footing `F1`).
Text inside a schedule or the title block is excluded. A small enclosing
rectangle, circle or polygon raises confidence.
"""

from __future__ import annotations

import re

from reader.geometry import box_contains_box
from reader.page import ElementDraft, PageContext, Shape, Text

TAG_KINDS = {
    "W": "window",
    "D": "door",
    "L": "lintel",
    "B": "beam",
    "C": "column",
    "F": "footing",
}
DISCIPLINE_PREFIXES = {
    "architectural": "WD",
    "structural": "LBCF",
}
TAG_RE = re.compile(r"^([A-Z])\s?-?(\d{1,3}[A-Z]?)$")


def normalise_mark(mark: str | None) -> str:
    """Return a mark in a form for matching, e.g. "w-03" -> "W3"."""
    if not mark:
        return ""
    m = re.match(r"^\s*([A-Za-z]{1,3})\s*[-.]?\s*0*(\d+)([A-Za-z]?)\s*$", mark)
    if not m:
        return mark.strip().upper()
    return f"{m.group(1).upper()}{m.group(2)}{m.group(3).upper()}"


def tag_kind(mark: str | None) -> str | None:
    """Return the kind a mark's letter means, e.g. "W3" -> "window"; None if unknown."""
    if not mark:
        return None
    return TAG_KINDS.get(mark.strip()[:1].upper())


def _enclosing(ctx: PageContext, t: Text) -> Shape | None:
    x0, y0, x1, y1 = t.bbox
    best = None
    for i in ctx.shape_index.query((x0 - 2, y0 - 2, x1 + 2, y1 + 2)):
        s = ctx.shapes[i]
        if s.filled and s.kind == "rect":
            continue
        if not box_contains_box(s.bbox, t.bbox, pad=1.0):
            continue
        w, h = s.bbox[2] - s.bbox[0], s.bbox[3] - s.bbox[1]
        if w > (x1 - x0) + 40 or h > (y1 - y0) + 40:
            continue
        if best is None or w * h < (best.bbox[2] - best.bbox[0]) * (best.bbox[3] - best.bbox[1]):
            best = s
    return best


def find_tags(ctx: PageContext) -> list[ElementDraft]:
    """Find tags in text not used by earlier stages and mark them as used.

    Args:
        ctx: The page; `ctx.discipline` chooses the tag letters.

    Returns:
        One element per tag on the page, in reading order. Empty when none.
    """
    prefixes = DISCIPLINE_PREFIXES.get(ctx.discipline or "", "".join(TAG_KINDS))
    out: list[ElementDraft] = []
    for t in sorted(ctx.free_texts(), key=lambda t: (round(t.bbox[1]), t.bbox[0])):
        m = TAG_RE.match(t.upper)
        if not m or m.group(1) not in prefixes:
            continue
        if ctx.in_excluded(t.bbox):
            continue
        mark = f"{m.group(1)}{m.group(2)}"
        shape = _enclosing(ctx, t)
        bbox = shape.bbox if shape else t.bbox
        out.append(
            ElementDraft(
                type="tag",
                bbox=bbox,
                tag=mark,
                tag_kind=TAG_KINDS[m.group(1)],
                text=mark,
                attributes={
                    "tag_kind": TAG_KINDS[m.group(1)],
                    "enclosing_shape": shape.kind if shape else None,
                    "text_bbox_pt": [round(v, 2) for v in t.bbox],
                },
                layer=t.layer,
                confidence=0.95 if shape else 0.75,
            )
        )
        t.used = "tag"
    return out
