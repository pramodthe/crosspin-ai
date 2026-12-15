"""Gridline stage: labelled bubbles, the long lines through them, and intersections.

A grid bubble is a circle 5 to 30 mm across on paper holding one short label
("1", "A", "B2"). Its gridline is the long straight line whose extension
passes through the bubble's centre and that starts at the bubble (a line
running through the circle means the circle is a tag on a line, not a
bubble); dashed lines exported as many short pieces are joined. Bubbles at
both ends of one line give one gridline.
Intersections are computed between every pair of non-parallel gridlines.
"""

from __future__ import annotations

import bisect
import math
import re
from dataclasses import dataclass

from reader.backend import Box
from reader.geometry import box_union, point_seg_distance, seg_len
from reader.page import Circle, ElementDraft, PageContext, Text

GRID_LABEL_RE = re.compile(r"^(?:[A-Z]{1,2}|\d{1,2}|[A-Z]\d{1,2}|\d{1,2}[A-Z]|[A-Z]'|\d{1,2}\.\d)$")
MIN_GRID_LEN = 150.0  # points (53 mm of paper)


@dataclass
class Gridline:
    """A labelled gridline on the page."""

    label: str
    a: tuple[float, float]  # end near the first bubble
    b: tuple[float, float]
    bubbles: list[Circle]
    label_texts: list[Text]
    layer: str | None

    @property
    def orientation(self) -> str:
        """Return "vertical", "horizontal" or "angled"."""
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        ang = abs(math.degrees(math.atan2(dy, dx))) % 180
        if abs(ang - 90) < 2:
            return "vertical"
        if ang < 2 or ang > 178:
            return "horizontal"
        return "angled"


def _bubbles(ctx: PageContext) -> list[tuple[Circle, Text]]:
    found = []
    for c in ctx.circles:
        if not (8.0 <= c.r <= 45.0):
            continue
        inside = [
            t
            for t in ctx.texts
            if t.used is None and math.hypot(t.centre[0] - c.cx, t.centre[1] - c.cy) <= c.r * 0.75
        ]
        if len(inside) != 1:
            continue
        t = inside[0]
        if not GRID_LABEL_RE.match(t.upper) or (t.bbox[2] - t.bbox[0]) > 2 * c.r:
            continue
        found.append((c, t))
    return found


class _AxisLines:
    """Horizontal and vertical segments sorted by their fixed coordinate."""

    def __init__(self, ctx: PageContext):
        self.h: list[tuple[float, int]] = []
        self.v: list[tuple[float, int]] = []
        for i, s in enumerate(ctx.segs):
            if abs(s[3] - s[1]) <= 0.3 and abs(s[2] - s[0]) > 0.3:
                self.h.append(((s[1] + s[3]) / 2, i))
            elif abs(s[2] - s[0]) <= 0.3 and abs(s[3] - s[1]) > 0.3:
                self.v.append(((s[0] + s[2]) / 2, i))
        self.h.sort()
        self.v.sort()

    @staticmethod
    def near(lines: list[tuple[float, int]], value: float, tol: float) -> list[int]:
        lo = bisect.bisect_left(lines, (value - tol, -1))
        hi = bisect.bisect_right(lines, (value + tol, 1 << 60))
        return [i for _, i in lines[lo:hi]]


def _trace(ctx: PageContext, axes: _AxisLines, c: Circle, ux: float, uy: float):
    """Follow collinear pieces from a bubble along direction (ux, uy); return the extent."""
    if abs(uy) < 1e-6:
        cand = axes.near(axes.h, c.cy, 1.5)
    elif abs(ux) < 1e-6:
        cand = axes.near(axes.v, c.cx, 1.5)
    else:
        cand = [
            i
            for i, s in enumerate(ctx.segs)
            if point_seg_distance(
                c.cx, c.cy, (s[0], s[1], s[0] + (s[2] - s[0]) * 1e4, s[1] + (s[3] - s[1]) * 1e4)
            )
            < 1.5
        ]
    pieces = []
    for i in cand:
        s = ctx.segs[i]
        t0 = (s[0] - c.cx) * ux + (s[1] - c.cy) * uy
        t1 = (s[2] - c.cx) * ux + (s[3] - c.cy) * uy
        # distance of both ends from the ray's line
        d0 = abs((s[0] - c.cx) * uy - (s[1] - c.cy) * ux)
        d1 = abs((s[2] - c.cx) * uy - (s[3] - c.cy) * ux)
        if d0 > 1.5 or d1 > 1.5:
            continue
        lo, hi = min(t0, t1), max(t0, t1)
        if lo < -c.r * 0.9 and hi > -(c.r + 60):
            # the line also runs on the far side of the circle: it passes through it,
            # so the circle is a tag sitting on a line, not a bubble at a gridline's end
            return None
        if hi <= c.r * 0.9:
            continue
        pieces.append((max(lo, c.r * 0.9), hi, ctx.seg_layers[i]))
    if not pieces:
        return None
    pieces.sort()
    if pieces[0][0] > c.r + 60:
        return None
    start, end = pieces[0][0], pieces[0][1]
    layers = [pieces[0][2]]
    for lo, hi, layer in pieces[1:]:
        if lo > end + 45:
            break
        end = max(end, hi)
        layers.append(layer)
    if end - start < MIN_GRID_LEN:
        return None
    layer = max(set(layers), key=layers.count)
    return start, end, layer


def find_gridlines(ctx: PageContext) -> list[Gridline]:
    """Find labelled gridlines and mark their label text as used.

    Args:
        ctx: The page.

    Returns:
        Gridlines, one per label (bubbles at both ends are joined). Empty when
        the sheet has no grid.
    """
    axes = _AxisLines(ctx)
    lines: list[Gridline] = []
    for c, t in _bubbles(ctx):
        best = None
        for ux, uy in ((0.0, 1.0), (0.0, -1.0), (1.0, 0.0), (-1.0, 0.0)):
            got = _trace(ctx, axes, c, ux, uy)
            if got and (best is None or got[1] - got[0] > best[0][1] - best[0][0]):
                best = (got, ux, uy)
        if best is None:
            # an angled grid: seed from a segment that points at the bubble
            for i in ctx.segs_near(
                (c.cx - c.r - 60, c.cy - c.r - 60, c.cx + c.r + 60, c.cy + c.r + 60)
            ):
                s = ctx.segs[i]
                if seg_len(s) < 5:
                    continue
                d_a = math.hypot(s[0] - c.cx, s[1] - c.cy)
                d_b = math.hypot(s[2] - c.cx, s[3] - c.cy)
                near, far = (
                    ((s[0], s[1]), (s[2], s[3])) if d_a < d_b else ((s[2], s[3]), (s[0], s[1]))
                )
                if min(d_a, d_b) > c.r + 60:
                    continue
                ln = math.hypot(far[0] - c.cx, far[1] - c.cy)
                ux, uy = (far[0] - c.cx) / ln, (far[1] - c.cy) / ln
                got = _trace(ctx, axes, c, ux, uy)
                if got and (best is None or got[1] - got[0] > best[0][1] - best[0][0]):
                    best = (got, ux, uy)
        if best is None:
            continue
        (start, end, layer), ux, uy = best
        a = (c.cx + ux * start, c.cy + uy * start)
        b = (c.cx + ux * end, c.cy + uy * end)
        label = t.upper
        same = next((g for g in lines if g.label == label and _collinear(g, a, b)), None)
        if same is not None:
            pts = [same.a, same.b, a, b]
            dx, dy = same.b[0] - same.a[0], same.b[1] - same.a[1]
            pts.sort(key=lambda p: p[0] * dx + p[1] * dy)
            same.a, same.b = pts[0], pts[-1]
            same.bubbles.append(c)
            same.label_texts.append(t)
        else:
            lines.append(Gridline(label, a, b, [c], [t], layer))
        t.used = "grid"
    return lines


def _collinear(g: Gridline, a, b) -> bool:
    seg = (g.a[0], g.a[1], g.b[0], g.b[1])
    far = (
        g.a[0] + (g.b[0] - g.a[0]) * 100,
        g.a[1] + (g.b[1] - g.a[1]) * 100,
        g.b[0] - (g.b[0] - g.a[0]) * 100,
        g.b[1] - (g.b[1] - g.a[1]) * 100,
    )
    return (
        point_seg_distance(a[0], a[1], far) < 3
        and point_seg_distance(b[0], b[1], far) < 3
        or (point_seg_distance(a[0], a[1], seg) < 3 and point_seg_distance(b[0], b[1], seg) < 3)
    )


def intersection_label(g1: Gridline, g2: Gridline) -> str:
    """Return the label of two crossing gridlines, letters first, e.g. "B/2"."""
    a, b = g1.label, g2.label
    a_alpha, b_alpha = a[0].isalpha(), b[0].isalpha()
    if a_alpha != b_alpha:
        return f"{a}/{b}" if a_alpha else f"{b}/{a}"
    if g1.orientation == "horizontal" and g2.orientation != "horizontal":
        return f"{a}/{b}"
    if g2.orientation == "horizontal" and g1.orientation != "horizontal":
        return f"{b}/{a}"
    return f"{a}/{b}" if a <= b else f"{b}/{a}"


def grid_elements(lines: list[Gridline]) -> list[ElementDraft]:
    """Return gridline and grid intersection elements for the gridlines found."""
    out: list[ElementDraft] = []
    for g in lines:
        bubble_boxes: list[Box] = [c.bbox for c in g.bubbles]
        line_box = (
            min(g.a[0], g.b[0]) - 0.5,
            min(g.a[1], g.b[1]) - 0.5,
            max(g.a[0], g.b[0]) + 0.5,
            max(g.a[1], g.b[1]) + 0.5,
        )
        out.append(
            ElementDraft(
                type="gridline",
                bbox=box_union([line_box, *bubble_boxes]),
                tag=g.label,
                text=g.label,
                attributes={
                    "label": g.label,
                    "orientation": g.orientation,
                    "line_pt": [
                        [round(g.a[0], 3), round(g.a[1], 3)],
                        [round(g.b[0], 3), round(g.b[1], 3)],
                    ],
                    "bubbles_pt": [[round(c.cx, 2), round(c.cy, 2)] for c in g.bubbles],
                },
                layer=g.layer,
                confidence=0.95 if g.layer and "GRID" in g.layer.upper() else 0.85,
                position=((g.a[0] + g.b[0]) / 2, (g.a[1] + g.b[1]) / 2),
            )
        )
    seen = set()
    for i, g1 in enumerate(lines):
        for g2 in lines[i + 1 :]:
            d1 = (g1.b[0] - g1.a[0], g1.b[1] - g1.a[1])
            d2 = (g2.b[0] - g2.a[0], g2.b[1] - g2.a[1])
            n1, n2 = math.hypot(*d1), math.hypot(*d2)
            if n1 == 0 or n2 == 0:
                continue
            sin = abs(d1[0] * d2[1] - d1[1] * d2[0]) / (n1 * n2)
            if sin < math.sin(math.radians(10)):
                continue
            den = d1[0] * d2[1] - d1[1] * d2[0]
            t = ((g2.a[0] - g1.a[0]) * d2[1] - (g2.a[1] - g1.a[1]) * d2[0]) / den
            u = ((g2.a[0] - g1.a[0]) * d1[1] - (g2.a[1] - g1.a[1]) * d1[0]) / den
            margin1, margin2 = 40 / n1, 40 / n2
            if not (-margin1 <= t <= 1 + margin1 and -margin2 <= u <= 1 + margin2):
                continue
            x, y = g1.a[0] + t * d1[0], g1.a[1] + t * d1[1]
            label = intersection_label(g1, g2)
            if label in seen:
                continue
            seen.add(label)
            first, second = label.split("/", 1)
            out.append(
                ElementDraft(
                    type="grid_intersection",
                    bbox=(x - 1, y - 1, x + 1, y + 1),
                    tag=label,
                    text=label,
                    attributes={
                        "labels": [first, second],
                        "position_pt": [round(x, 3), round(y, 3)],
                    },
                    confidence=0.9,
                    position=(x, y),
                )
            )
    return out
