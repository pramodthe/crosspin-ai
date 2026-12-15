"""Reference stage: detail, section and sheet references such as `5/A-301`.

Three forms are read:

- A reference bubble: a detail number written directly above a sheet number
  (usually in a circle split by a line), e.g. "5" over "A-301".
- Inline text: "5/A-301" anywhere in a line.
- A note that says "REFER TO A-501" or "SEE A-501": a sheet reference with
  no detail number.
"""

from __future__ import annotations

import math
import re

from reader.geometry import box_union
from reader.page import ElementDraft, PageContext

_SHEET = r"[A-Z]{1,3}-\d{2,4}[A-Z]?|[A-Z]{1,3}\d?\.\d{2,3}"
SHEET_REF_RE = re.compile(rf"^(?:{_SHEET})$")
DETAIL_RE = re.compile(r"^\d{1,3}[A-Z]?$")
INLINE_RE = re.compile(rf"(?<![\w/])(\d{{1,3}}[A-Z]?)\s*/\s*({_SHEET})(?![\w/])")
REFER_RE = re.compile(
    rf"\b(?:REFER(?:\s+TO)?|SEE)\s+(?:DRAWING\s+|DWG\.?\s+|SHEET\s+|DETAIL\s+)?({_SHEET})\b"
)


def find_references(ctx: PageContext) -> list[ElementDraft]:
    """Find references; mark bubble text as used (inline text stays for notes).

    Args:
        ctx: The page (after title block and schedules).

    Returns:
        One `reference` element per reference, with `detail_number` (None for
        a plain sheet reference) and `target_sheet`. Empty when none.
    """
    out: list[ElementDraft] = []
    free = [t for t in ctx.free_texts() if not ctx.in_excluded(t.bbox)]
    sheet_texts = [t for t in free if SHEET_REF_RE.match(t.upper)]
    for s in sheet_texts:
        sx, sy = s.centre
        best = None
        for d in free:
            if d is s or d.used is not None or not DETAIL_RE.match(d.upper):
                continue
            dx, dy = d.centre
            gap = sy - dy
            if (
                0 < gap <= max(s.size, d.size) * 2.6
                and abs(dx - sx) <= max(s.bbox[2] - s.bbox[0], 12) * 0.6
            ):
                if best is None or gap < best[0]:
                    best = (gap, d)
        if best is None:
            continue
        d = best[1]
        circle = next(
            (
                c
                for c in ctx.circles
                if math.hypot(c.cx - (sx + d.centre[0]) / 2, c.cy - (sy + d.centre[1]) / 2)
                <= c.r * 0.6
                and c.r <= 40
            ),
            None,
        )
        bbox = circle.bbox if circle else box_union([s.bbox, d.bbox])
        target = s.upper
        out.append(
            ElementDraft(
                type="reference",
                bbox=bbox,
                text=f"{d.upper}/{target}",
                attributes={"detail_number": d.upper, "target_sheet": target, "style": "bubble"},
                layer=s.layer,
                confidence=0.9 if circle else 0.7,
            )
        )
        s.used = "reference"
        d.used = "reference"
    for t in ctx.free_texts():
        if ctx.in_excluded(t.bbox):
            continue
        for m in INLINE_RE.finditer(t.upper):
            out.append(
                ElementDraft(
                    type="reference",
                    bbox=t.bbox,
                    text=f"{m.group(1)}/{m.group(2)}",
                    attributes={
                        "detail_number": m.group(1),
                        "target_sheet": m.group(2),
                        "style": "inline",
                    },
                    layer=t.layer,
                    confidence=0.8,
                )
            )
        for m in REFER_RE.finditer(t.upper):
            out.append(
                ElementDraft(
                    type="reference",
                    bbox=t.bbox,
                    text=m.group(1),
                    attributes={"detail_number": None, "target_sheet": m.group(1), "style": "note"},
                    layer=t.layer,
                    confidence=0.7,
                )
            )
    return out
