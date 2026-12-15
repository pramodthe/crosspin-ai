"""Dimension stage: numbers written along a dimension line with terminators.

A dimension is numeric text lying parallel to a nearby line that has a
terminator on each side of the text: a short oblique tick, an arrowhead or a
dot (extension lines are used only when no ticks or arrows are found). The
span between the two terminators nearest the text is the measured length,
so chained dimensions on one continuous line are read piece by piece.

`link_to_tags` then ties each window or door tag to the smallest dimension
spanning it (design.md 4.2, stage 13: `dimension_of`).
"""

from __future__ import annotations

import math
import re

from reader.geometry import box_expand, box_union, seg_len
from reader.page import ElementDraft, PageContext, Text
from reader.scale import MM_PER_PT

NUM_RE = re.compile(r"^\d{2,6}(?:\.\d+)?$")
MAX_TAG_DISTANCE_MM = 3000.0  # a tag sits within 3 m of its dimension line
MAX_OPENING_MM = 6000.0  # longer spans are overall or grid dimensions, not one opening


def _unit(dx: float, dy: float) -> tuple[float, float]:
    n = math.hypot(dx, dy)
    return (dx / n, dy / n) if n else (1.0, 0.0)


def _dimension_line(ctx: PageContext, t: Text, u: tuple[float, float]):
    cx, cy = t.centre
    reach = max(2.6 * t.height, 14.0)
    best = None
    for i in ctx.segs_near(box_expand(t.bbox, reach + 4)):
        s = ctx.segs[i]
        ln = seg_len(s)
        if ln < 8:
            continue
        su = _unit(s[2] - s[0], s[3] - s[1])
        if abs(su[0] * u[1] - su[1] * u[0]) > 0.02:
            continue
        if su[0] * u[0] + su[1] * u[1] < 0:
            su = (-su[0], -su[1])
            s = (s[2], s[3], s[0], s[1])
        along = (cx - s[0]) * su[0] + (cy - s[1]) * su[1]
        perp = abs((cx - s[0]) * su[1] - (cy - s[1]) * su[0])
        if not (0.3 < perp <= reach) or not (-2 <= along <= ln + 2):
            continue
        if best is None or perp < best[0] - 0.5 or (abs(perp - best[0]) <= 0.5 and ln > best[2]):
            best = (perp, s, ln, su)
    return best


def _terminators(ctx: PageContext, s, ln: float, su) -> tuple[list[float], list[float]]:
    """Return positions along the line of ticks/arrows/dots, and of extension lines."""
    marks: list[float] = []
    extensions: list[float] = []
    x0, y0 = s[0], s[1]
    box = box_expand((min(s[0], s[2]), min(s[1], s[3]), max(s[0], s[2]), max(s[1], s[3])), 10)
    for i in ctx.segs_near(box):
        o = ctx.segs[i]
        olen = seg_len(o)
        if olen < 1.0:
            continue
        ou = _unit(o[2] - o[0], o[3] - o[1])
        cross = su[0] * ou[1] - su[1] * ou[0]
        if abs(cross) < 0.25:
            continue
        # where the other segment's line crosses ours
        den = su[0] * ou[1] - su[1] * ou[0]
        tx = ((o[0] - x0) * ou[1] - (o[1] - y0) * ou[0]) / den
        tu = ((o[0] - x0) * su[1] - (o[1] - y0) * su[0]) / den
        if not (-3 <= tx <= ln + 3) or not (-0.6 <= tu <= olen + 0.6):
            continue
        mx, my = (o[0] + o[2]) / 2, (o[1] + o[3]) / 2
        mid_off = abs((mx - x0) * su[1] - (my - y0) * su[0])
        if 2.0 <= olen <= 16 and abs(cross) < 0.97 and mid_off <= 1.5:
            marks.append(tx)
        elif abs(cross) >= 0.9 and olen > 4:
            extensions.append(tx)
    for i in ctx.shape_index.query(box):
        sh = ctx.shapes[i]
        w, h = sh.bbox[2] - sh.bbox[0], sh.bbox[3] - sh.bbox[1]
        if not sh.filled or max(w, h) > 14:
            continue
        for vx, vy in sh.vertices or [
            ((sh.bbox[0] + sh.bbox[2]) / 2, (sh.bbox[1] + sh.bbox[3]) / 2)
        ]:
            off = abs((vx - x0) * su[1] - (vy - y0) * su[0])
            if off <= 0.8:
                t = (vx - x0) * su[0] + (vy - y0) * su[1]
                if -3 <= t <= ln + 3:
                    marks.append(t)
    return marks, extensions


def _span(points: list[float], tc: float) -> tuple[float, float] | None:
    left = [p for p in points if p < tc - 0.5]
    right = [p for p in points if p > tc + 0.5]
    if not left or not right:
        return None
    return max(left), min(right)


def find_dimensions(ctx: PageContext, scale: float | None) -> list[ElementDraft]:
    """Find dimensions in unused numeric text; mark that text as used.

    Args:
        ctx: The page (after title block, schedules and references).
        scale: The sheet's scale denominator, for `measured_mm`; None if not set.

    Returns:
        One `dimension` element per dimension with `value_mm`, `end_points_pt`,
        and `measured_mm` (None without a scale). Empty when none.
    """
    out: list[ElementDraft] = []
    for t in ctx.free_texts():
        if not NUM_RE.match(t.text.strip()) or ctx.in_excluded(t.bbox):
            continue
        if t.horizontal:
            u = (1.0, 0.0)
        elif t.vertical:
            u = (0.0, 1.0)
        else:
            u = _unit(*t.direction)
        found = _dimension_line(ctx, t, u)
        if found is None:
            continue
        _, s, ln, su = found
        cx, cy = t.centre
        tc = (cx - s[0]) * su[0] + (cy - s[1]) * su[1]
        marks, extensions = _terminators(ctx, s, ln, su)
        span = _span(marks, tc) or _span(extensions + marks, tc)
        if span is None:
            continue
        a, b = span
        if b - a < 4:
            continue
        e1 = (s[0] + su[0] * a, s[1] + su[1] * a)
        e2 = (s[0] + su[0] * b, s[1] + su[1] * b)
        value = float(t.text)
        span_pt = b - a
        measured = span_pt * MM_PER_PT * scale if scale else None
        line_box = (
            min(e1[0], e2[0]) - 1,
            min(e1[1], e2[1]) - 1,
            max(e1[0], e2[0]) + 1,
            max(e1[1], e2[1]) + 1,
        )
        out.append(
            ElementDraft(
                type="dimension",
                bbox=box_union([t.bbox, line_box]),
                text=t.text.strip(),
                attributes={
                    "value_mm": int(value) if value.is_integer() else value,
                    "end_points_pt": [
                        [round(e1[0], 3), round(e1[1], 3)],
                        [round(e2[0], 3), round(e2[1], 3)],
                    ],
                    "span_pt": round(span_pt, 3),
                    "measured_mm": round(measured, 1) if measured is not None else None,
                    "orientation": "horizontal"
                    if abs(su[0]) > 0.99
                    else ("vertical" if abs(su[1]) > 0.99 else "angled"),
                    "related_tag": None,
                },
                layer=t.layer,
                confidence=0.9 if span == _span(marks, tc) else 0.7,
                position=t.centre,
            )
        )
        t.used = "dimension"
    return out


def link_to_tags(
    dims: list[ElementDraft], tags: list[ElementDraft], scale: float | None
) -> list[tuple[int, int]]:
    """Tie each window or door tag to the smallest dimension spanning it.

    A dimension spans a tag when the tag's position, projected onto the
    dimension line, falls between its end points and the tag is within 3 m
    of the line. Spans over 6 m are skipped (grid or overall dimensions).
    Each dimension and each tag is used at most once. Sets the dimension's
    `related_tag` attribute.

    Args:
        dims: Dimension elements from `find_dimensions`.
        tags: Tag elements on the same page.
        scale: The sheet's scale denominator; None uses page distances only.

    Returns:
        (dimension index, tag index) pairs.
    """
    max_perp = MAX_TAG_DISTANCE_MM / (MM_PER_PT * scale) if scale else 90.0
    max_span = MAX_OPENING_MM / (MM_PER_PT * scale) if scale else None
    cands = []
    for j, t in enumerate(tags):
        if t.tag_kind not in ("window", "door"):
            continue
        px, py = t.point
        for i, d in enumerate(dims):
            (x1, y1), (x2, y2) = d.attributes["end_points_pt"]
            span = math.hypot(x2 - x1, y2 - y1)
            if span <= 0 or (max_span is not None and span > max_span):
                continue
            ux, uy = (x2 - x1) / span, (y2 - y1) / span
            along = (px - x1) * ux + (py - y1) * uy
            perp = abs((px - x1) * uy - (py - y1) * ux)
            if -0.05 * span <= along <= 1.05 * span and perp <= max_perp:
                cands.append((span, perp, i, j))
    cands.sort()
    used_d: set[int] = set()
    used_t: set[int] = set()
    pairs = []
    for _, _, i, j in cands:
        if i in used_d or j in used_t:
            continue
        used_d.add(i)
        used_t.add(j)
        dims[i].attributes["related_tag"] = tags[j].tag
        pairs.append((i, j))
    return pairs
