"""Small geometry helpers for the reader: segments, boxes and a spatial index.

All values are PDF points. A segment is (x0, y0, x1, y1); a box is
(x0, y0, x1, y1) with x0 <= x1 and y0 <= y1.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable

from reader.backend import Box, Seg


def seg_len(s: Seg) -> float:
    """Return the length of a segment."""
    return math.hypot(s[2] - s[0], s[3] - s[1])


def seg_box(s: Seg) -> Box:
    """Return the box around a segment."""
    return (min(s[0], s[2]), min(s[1], s[3]), max(s[0], s[2]), max(s[1], s[3]))


def is_horizontal(s: Seg, tol: float = 0.5) -> bool:
    """Return whether a segment is horizontal within `tol` points of rise."""
    return abs(s[3] - s[1]) <= tol and abs(s[2] - s[0]) > tol


def is_vertical(s: Seg, tol: float = 0.5) -> bool:
    """Return whether a segment is vertical within `tol` points of run."""
    return abs(s[2] - s[0]) <= tol and abs(s[3] - s[1]) > tol


def point_seg_distance(px: float, py: float, s: Seg) -> float:
    """Return the shortest distance from a point to a segment."""
    x0, y0, x1, y1 = s
    dx, dy = x1 - x0, y1 - y0
    d2 = dx * dx + dy * dy
    if d2 == 0:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / d2))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def box_centre(b: Box) -> tuple[float, float]:
    """Return the centre of a box."""
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def box_union(boxes: Iterable[Box]) -> Box | None:
    """Return the box around all boxes, or None when there are none."""
    boxes = list(boxes)
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def box_expand(b: Box, d: float) -> Box:
    """Return a box grown by `d` on every side."""
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def box_contains_point(b: Box, x: float, y: float, pad: float = 0.0) -> bool:
    """Return whether a point lies inside a box (grown by `pad`)."""
    return b[0] - pad <= x <= b[2] + pad and b[1] - pad <= y <= b[3] + pad


def box_contains_box(outer: Box, inner: Box, pad: float = 0.0) -> bool:
    """Return whether `inner` lies inside `outer` (grown by `pad`)."""
    return (
        outer[0] - pad <= inner[0]
        and outer[1] - pad <= inner[1]
        and inner[2] <= outer[2] + pad
        and inner[3] <= outer[3] + pad
    )


def boxes_overlap(a: Box, b: Box, pad: float = 0.0) -> bool:
    """Return whether two boxes overlap (each grown by `pad`)."""
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])


def box_distance(a: Box, b: Box) -> float:
    """Return the gap between two boxes; 0 when they touch or overlap."""
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


class SpatialIndex:
    """A uniform grid over boxes, for finding nearby items quickly."""

    def __init__(self, cell: float = 50.0):
        self.cell = cell
        self._cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        self.boxes: list[Box] = []

    def add(self, box: Box) -> int:
        """Add a box; return its index."""
        i = len(self.boxes)
        self.boxes.append(box)
        c = self.cell
        for gx in range(int(box[0] // c), int(box[2] // c) + 1):
            for gy in range(int(box[1] // c), int(box[3] // c) + 1):
                self._cells[(gx, gy)].append(i)
        return i

    def query(self, box: Box) -> list[int]:
        """Return the indices of boxes that may overlap `box` (a superset)."""
        c = self.cell
        found: set[int] = set()
        for gx in range(int(box[0] // c), int(box[2] // c) + 1):
            for gy in range(int(box[1] // c), int(box[3] // c) + 1):
                found.update(self._cells.get((gx, gy), ()))
        return sorted(found)


def merge_axis_lines(segs: Iterable[Seg], min_len: float = 2.0, gap: float = 1.5):
    """Merge horizontal and vertical segments into the longest straight lines.

    Collinear pieces that overlap or nearly touch become one line, so a table
    border drawn as many short pieces is still one line.

    Args:
        segs: Segments to merge; slanted ones are ignored.
        min_len: Shortest piece to keep, in points.
        gap: Largest gap between collinear pieces that still joins them.

    Returns:
        (horizontals, verticals): lists of (y, x0, x1) and (x, y0, y1).
    """
    hs: dict[float, list[tuple[float, float]]] = defaultdict(list)
    vs: dict[float, list[tuple[float, float]]] = defaultdict(list)
    for s in segs:
        if seg_len(s) < min_len:
            continue
        if is_horizontal(s):
            hs[round((s[1] + s[3]) / 2 * 2) / 2].append((min(s[0], s[2]), max(s[0], s[2])))
        elif is_vertical(s):
            vs[round((s[0] + s[2]) / 2 * 2) / 2].append((min(s[1], s[3]), max(s[1], s[3])))
    return _merge(hs, gap), _merge(vs, gap)


def _merge(
    groups: dict[float, list[tuple[float, float]]], gap: float
) -> list[tuple[float, float, float]]:
    out = []
    keys = sorted(groups)
    # join groups whose fixed coordinate differs by at most 0.6 pt
    clustered: list[tuple[float, list[tuple[float, float]]]] = []
    for k in keys:
        if clustered and k - clustered[-1][0] <= 0.6:
            clustered[-1][1].extend(groups[k])
        else:
            clustered.append((k, list(groups[k])))
    for k, spans in clustered:
        spans.sort()
        a, b = spans[0]
        for s0, s1 in spans[1:]:
            if s0 <= b + gap:
                b = max(b, s1)
            else:
                out.append((k, a, b))
                a, b = s0, s1
        out.append((k, a, b))
    return out


def line_intersection(a: Seg, b: Seg) -> tuple[float, float] | None:
    """Return where the infinite lines through two segments cross, or None if parallel."""
    x1, y1, x2, y2 = a
    x3, y3, x4, y4 = b
    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-9:
        return None
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
    return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
