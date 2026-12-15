"""The working state of one page while the reader's stages run.

`build_context` turns the backend's raw text items and paths into what the
stages need: merged text lines, straight segments with a spatial index,
circles and small closed shapes, and merged horizontal and vertical lines.
Each stage marks the text it uses (`Text.used`) so later stages skip it.

`ElementDraft` is what a stage produces: an element before it is stored.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from reader.backend import Box, PathItem, Seg, TextItem
from reader.geometry import SpatialIndex, box_centre, merge_axis_lines, seg_box, seg_len


@dataclass
class Text:
    """A line of text on the page, with the stage that used it (if any)."""

    i: int
    text: str
    bbox: Box
    size: float
    direction: tuple[float, float]
    layer: str | None
    used: str | None = None

    @property
    def centre(self) -> tuple[float, float]:
        """The centre of the text's box."""
        return box_centre(self.bbox)

    @property
    def horizontal(self) -> bool:
        """Whether the text reads left to right."""
        return abs(self.direction[0]) > 0.9

    @property
    def vertical(self) -> bool:
        """Whether the text reads up or down the page."""
        return abs(self.direction[1]) > 0.9

    @property
    def height(self) -> float:
        """The text height across its writing direction, in points."""
        x0, y0, x1, y1 = self.bbox
        return (x1 - x0) if self.vertical else (y1 - y0)

    @property
    def upper(self) -> str:
        """The text in upper case with single spaces."""
        return " ".join(self.text.upper().split())


@dataclass
class Circle:
    """A circle drawn on the page (from curves or a many-sided polygon)."""

    cx: float
    cy: float
    r: float
    layer: str | None
    bbox: Box


@dataclass
class Shape:
    """A small closed shape (rectangle, polygon or circle) that may enclose a tag."""

    bbox: Box
    kind: str  # "rect" | "circle" | "polygon"
    layer: str | None
    filled: bool
    vertices: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class ElementDraft:
    """An element found on the page, before it is stored.

    Attributes:
        type: Element type, e.g. "tag" (see index.models.ELEMENT_TYPES).
        bbox: Where it is on the page, in points.
        tag: Tag or mark, e.g. "W3"; None for untagged elements.
        tag_kind: e.g. "window"; None when not a tag or row.
        text: Display text, e.g. "W3" or a note's full text.
        attributes: Type-specific values (design.md 5.3).
        layer: The PDF layer it came from, if known.
        confidence: 0 to 1.
        position: Its reference point on the page; the box centre when None.
    """

    type: str
    bbox: Box
    tag: str | None = None
    tag_kind: str | None = None
    text: str | None = None
    attributes: dict = field(default_factory=dict)
    layer: str | None = None
    confidence: float = 1.0
    position: tuple[float, float] | None = None

    @property
    def point(self) -> tuple[float, float]:
        """The element's reference point on the page."""
        return self.position if self.position is not None else box_centre(self.bbox)


@dataclass
class PageContext:
    """Everything the stages read and share for one page."""

    width: float
    height: float
    texts: list[Text]
    paths: list[PathItem]
    segs: list[Seg]
    seg_layers: list[str | None]
    seg_index: SpatialIndex
    circles: list[Circle]
    shapes: list[Shape]
    shape_index: SpatialIndex
    hlines: list[tuple[float, float, float]]
    vlines: list[tuple[float, float, float]]
    discipline: str | None = None
    excluded: list[Box] = field(default_factory=list)

    def free_texts(self) -> list[Text]:
        """Return text not used by an earlier stage."""
        return [t for t in self.texts if t.used is None]

    def in_excluded(self, box: Box) -> bool:
        """Return whether a box's centre lies in the title block or a schedule."""
        cx, cy = box_centre(box)
        return any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in self.excluded)

    def segs_near(self, box: Box) -> list[int]:
        """Return indices of segments that may lie within `box`."""
        return self.seg_index.query(box)


def merge_text_items(items: list[TextItem]) -> list[TextItem]:
    """Join text pieces on the same baseline that touch, e.g. words exported one by one.

    Pieces join when they have the same direction and size, share a baseline
    (within a fifth of the size) and the gap between them is under a third of
    the size, which is less than a typical gap between separate labels.
    """
    horizontal = [t for t in items if abs(t.direction[0]) > 0.9 and t.direction[0] > 0]
    others = [t for t in items if not (abs(t.direction[0]) > 0.9 and t.direction[0] > 0)]
    horizontal.sort(key=lambda t: (round(t.bbox[3]), t.bbox[0]))
    merged: list[TextItem] = []
    for t in horizontal:
        joined = False
        for m in reversed(merged[-6:]):
            if abs(m.size - t.size) > 0.5 or abs(m.bbox[3] - t.bbox[3]) > t.size * 0.2:
                continue
            gap = t.bbox[0] - m.bbox[2]
            if -0.5 <= gap <= t.size * 0.33:
                sep = " " if gap > t.size * 0.12 else ""
                m.text = f"{m.text}{sep}{t.text}"
                m.bbox = (
                    m.bbox[0],
                    min(m.bbox[1], t.bbox[1]),
                    t.bbox[2],
                    max(m.bbox[3], t.bbox[3]),
                )
                joined = True
                break
        if not joined:
            merged.append(TextItem(t.text, t.bbox, t.size, t.direction, t.font, t.layer))
    return merged + others


def _circle_from_path(p: PathItem) -> Circle | None:
    x0, y0, x1, y1 = p.bbox
    w, h = x1 - x0, y1 - y0
    if w < 2 or h < 2 or abs(w - h) > 0.08 * max(w, h):
        return None
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    r = (w + h) / 4
    if p.curve_count >= 2 and p.line_count <= 1:
        return Circle(cx, cy, r, p.layer, p.bbox)
    if p.closed and p.line_count >= 8 and p.curve_count == 0:
        pts = [(s[0], s[1]) for s in p.segments]
        if all(abs(math.hypot(x - cx, y - cy) - r) < 0.08 * r for x, y in pts):
            return Circle(cx, cy, r, p.layer, p.bbox)
    return None


def build_context(
    texts: list[TextItem],
    paths: list[PathItem],
    width: float,
    height: float,
    discipline: str | None,
) -> PageContext:
    """Prepare one page's text and geometry for the stages.

    Args:
        texts: Text items from the backend.
        paths: Paths from the backend.
        width: Page width in points.
        height: Page height in points.
        discipline: "architectural", "structural" or None; chooses tag patterns.

    Returns:
        The page context.
    """
    lines = [
        Text(i, t.text, t.bbox, t.size, t.direction, t.layer)
        for i, t in enumerate(merge_text_items(texts))
        if t.text.strip()
    ]
    segs: list[Seg] = []
    seg_layers: list[str | None] = []
    index = SpatialIndex(40.0)
    circles: list[Circle] = []
    shapes: list[Shape] = []
    shape_index = SpatialIndex(40.0)
    for p in paths:
        c = _circle_from_path(p)
        if c is not None:
            circles.append(c)
        x0, y0, x1, y1 = p.bbox
        small = (x1 - x0) <= 120 and (y1 - y0) <= 80
        if p.closed and small and (x1 - x0) > 3 and (y1 - y0) > 3:
            kind = (
                "circle"
                if c is not None
                else ("rect" if p.line_count == 4 and p.curve_count == 0 else "polygon")
            )
            shapes.append(
                Shape(p.bbox, kind, p.layer, p.filled, [(s[0], s[1]) for s in p.segments])
            )
            shape_index.add(p.bbox)
        for s in p.segments:
            if seg_len(s) < 0.05:
                continue
            segs.append(s)
            seg_layers.append(p.layer)
            index.add(seg_box(s))
    hlines, vlines = merge_axis_lines(segs)
    return PageContext(
        width=width,
        height=height,
        texts=lines,
        paths=paths,
        segs=segs,
        seg_layers=seg_layers,
        seg_index=index,
        circles=circles,
        shapes=shapes,
        shape_index=shape_index,
        hlines=hlines,
        vlines=vlines,
        discipline=discipline,
    )
