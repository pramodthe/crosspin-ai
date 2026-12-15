"""Generate the made-up sample drawing sets A and B.

Writes, for each set, the PDF drawing files (revision A and revision B), an
answer key of planted errors, and hand-checked lists of what the reader should
find on each sheet (`expected/<SHEET>.yaml`). Everything is made up: the
projects, addresses, practice names and sizes are invented for the demo.

Run from the repository root:

    uv run --project apps/api python samples/generate.py

The drawings follow the conventions described in `samples/README.md` (A1
landscape, PDF layers named by discipline, Helvetica text, ruled title block
and schedules, grid bubbles, tick dimensions), so real AutoCAD sets drafted the
same way are read the same way.
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
import yaml

HERE = Path(__file__).resolve().parent
PT_PER_MM = 72 / 25.4  # points per millimetre of paper
MM_PER_PT = 25.4 / 72
PAGE_W, PAGE_H = 2384.0, 1684.0  # A1 landscape, points
BLACK = (0, 0, 0)
DARK = (0.15, 0.15, 0.15)
GREY = (0.5, 0.5, 0.5)
GRID_COLOUR = (0.25, 0.25, 0.25)
FONT = "helv"
FONT_BOLD = "hebo"
CHAIN = "[18 4 3 4] 0"  # chain-dashed gridline
HIDDEN = "[8 4] 0"  # dashed (hidden) line

ARCH_LAYERS = ["A-GRID", "A-WALL", "A-GLAZ", "A-DOOR", "A-ANNO", "A-DIMS", "A-TTLB", "A-NOTE"]
STRUCT_LAYERS = ["S-GRID", "S-BEAM", "S-COLS", "S-ANNO", "S-DIMS", "S-TTLB"]


def mm(v: float) -> float:
    """Return a length in millimetres of paper as points."""
    return v * PT_PER_MM


def world_of(pt: tuple[float, float], scale: float = 100) -> list[float]:
    """Return the reader's world position (mm) of a page point on a scaled sheet.

    The reader puts the automatic view's origin at the page's top-left corner,
    so world = page point x (25.4 / 72) x scale denominator.
    """
    return [round(pt[0] * MM_PER_PT * scale), round(pt[1] * MM_PER_PT * scale)]


# ---------------------------------------------------------------------------
# Drawing primitives
# ---------------------------------------------------------------------------


class Drawing:
    """One A1 page with PDF layers; every primitive goes on a named layer."""

    def __init__(self, doc: pymupdf.Document, layers: dict[str, int]):
        self.page = doc.new_page(width=PAGE_W, height=PAGE_H)
        self.shape = self.page.new_shape()
        self.layers = layers

    def _finish(self, layer, width, color, dashes=None, fill=None, close=False):
        self.shape.finish(
            width=width,
            color=color,
            fill=fill,
            dashes=dashes,
            closePath=close,
            oc=self.layers[layer],
            lineCap=0,
        )

    def line(self, layer, p, q, width=0.25, color=BLACK, dashes=None):
        """Draw one straight line."""
        self.shape.draw_line(p, q)
        self._finish(layer, width, color, dashes)

    def polyline(self, layer, pts, closed=False, width=0.25, color=BLACK, fill=None, dashes=None):
        """Draw a polyline, optionally closed and filled."""
        self.shape.draw_polyline(pts)
        self._finish(layer, width, color, dashes, fill, close=closed)

    def rect(self, layer, r, width=0.25, color=BLACK, fill=None):
        """Draw a rectangle [x0, y0, x1, y1]."""
        self.shape.draw_rect(pymupdf.Rect(*r))
        self._finish(layer, width, color, fill=fill, close=True)

    def circle(self, layer, c, r, width=0.25, color=BLACK, fill=None):
        """Draw a circle."""
        self.shape.draw_circle(c, r)
        self._finish(layer, width, color, fill=fill, close=True)

    def quarter_arc(self, layer, centre, a, b, width=0.18, color=BLACK):
        """Draw a quarter circle around `centre` from point `a` to point `b`."""
        k = 0.5523
        c1 = (a[0] + k * (b[0] - centre[0]), a[1] + k * (b[1] - centre[1]))
        c2 = (b[0] + k * (a[0] - centre[0]), b[1] + k * (a[1] - centre[1]))
        self.shape.draw_bezier(a, c1, c2, b)
        self._finish(layer, width, color)

    def text(self, layer, p, s, size=8.0, align="left", rotate=0, bold=False, color=BLACK):
        """Write one line of real Helvetica text with its baseline at `p`.

        For rotate=90 the text reads bottom to top and `align` applies along
        the vertical direction.
        """
        font = FONT_BOLD if bold else FONT
        width = pymupdf.get_text_length(s, fontname=font, fontsize=size)
        x, y = p
        if rotate == 0:
            if align == "centre":
                x -= width / 2
            elif align == "right":
                x -= width
        elif rotate == 90:
            if align == "centre":
                y += width / 2
            elif align == "right":
                y += width
        self.shape.insert_text(
            (x, y),
            s,
            fontsize=size,
            fontname=font,
            rotate=rotate,
            color=color,
            oc=self.layers[layer],
        )

    def text_mid(self, layer, c, s, size=8.0, bold=False, color=BLACK):
        """Write text centred on point `c` (visually, using the cap height)."""
        self.text(layer, (c[0], c[1] + size * 0.36), s, size, "centre", bold=bold, color=color)

    def commit(self):
        """Write the page's content."""
        self.shape.commit()


def new_doc(layer_names: list[str]) -> tuple[pymupdf.Document, dict[str, int]]:
    """Create an empty PDF with the given optional content groups (layers)."""
    doc = pymupdf.open()
    layers = {name: doc.add_ocg(name, on=True) for name in layer_names}
    return doc, layers


# ---------------------------------------------------------------------------
# Project description
# ---------------------------------------------------------------------------


@dataclass
class Wall:
    """A wall on plan, by its centreline (building mm, grid A/1 at the origin)."""

    name: str
    axis: str  # "h": runs along x at y=at; "v": runs along y at x=at
    at: float
    start: float
    end: float
    thick: float
    external: bool = False
    interior: int = 1  # for external walls: sign of the normal pointing into the building


@dataclass
class Opening:
    """A window or door opening in a wall, with its tag and dimension."""

    tag: str
    kind: str  # "window" | "door"
    wall: str
    centre: float
    width: float
    inside: int  # side of the wall the tag goes on (normal sign); dimension on the other
    hinge: str = "low"
    tag_offset: float = 800.0
    dim_offset: float = 900.0


@dataclass
class SheetInfo:
    """Title block values for one sheet; empty string means left blank on purpose."""

    number: str
    title: str
    revision: str
    scale: str
    date: str


@dataclass
class Style:
    """Drafting variations between the two sets."""

    title_block: str = "a"  # "a": values below labels; "b": values right of labels
    window_tag: str = "rect"  # "rect" | "hex"
    chained_dims: bool = False
    bubble_mm: float = 10.0
    bubbles_both_ends: bool = False
    tag_size: float = 8.0


@dataclass
class Project:
    """Everything needed to draw one made-up project's sheets."""

    key: str
    address: str
    practice: str
    engineer: str
    drawn: str
    grids_v: list[tuple[str, float]]
    grids_h: list[tuple[str, float]]
    walls: list[Wall]
    openings: list[Opening]
    rooms: list[tuple[str, float, float]]
    columns: list[tuple[str, float, float]]
    beams: list[tuple[str, str, tuple[float, float], tuple[float, float]]]
    lintels: dict[str, str]  # architectural mark -> lintel mark
    window_rows: list[dict]
    door_rows: list[dict]
    lintel_rows: list[dict]
    window_headers: list[str]
    door_headers: list[str]
    lintel_headers: list[str]
    elevations: list[dict]
    detail_refs: list[
        dict
    ]  # [{"elevation": 1, "number": "5", "sheet": "A-301", "ex": .., "ez": ..}]
    notes_arch: list[str]
    notes_struct: list[str]
    sheets: dict[str, SheetInfo]
    plan_origin: tuple[float, float]
    style: Style = field(default_factory=Style)
    window_heights: dict[str, tuple[float, float]] = field(
        default_factory=dict
    )  # mark -> (height, sill)

    @property
    def length(self) -> float:
        """Building length along x (grid first to last)."""
        return self.grids_v[-1][1] - self.grids_v[0][1]

    @property
    def depth(self) -> float:
        """Building depth along y (grid first to last)."""
        return self.grids_h[-1][1] - self.grids_h[0][1]


class Frame:
    """Maps building millimetres to page points at a drawing scale."""

    def __init__(self, origin: tuple[float, float], scale: float = 100):
        self.origin = origin
        self.scale = scale

    def p(self, x: float, y: float) -> tuple[float, float]:
        """Return the page point of building point (x, y) in mm."""
        return (
            self.origin[0] + x / self.scale * PT_PER_MM,
            self.origin[1] + y / self.scale * PT_PER_MM,
        )

    def d(self, v: float) -> float:
        """Return a building length in mm as points on the page."""
        return v / self.scale * PT_PER_MM


def axis_point(wall: Wall, along: float, across: float) -> tuple[float, float]:
    """Return building (x, y) for a position along a wall and across it."""
    return (along, across) if wall.axis == "h" else (across, along)


def subtract(
    extent: tuple[float, float], gaps: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    """Return the parts of `extent` not covered by any gap."""
    parts = [extent]
    for g0, g1 in sorted(gaps):
        nxt = []
        for a, b in parts:
            if g1 <= a or g0 >= b:
                nxt.append((a, b))
                continue
            if g0 > a:
                nxt.append((a, g0))
            if g1 < b:
                nxt.append((g1, b))
        parts = nxt
    return [(a, b) for a, b in parts if b - a > 1]


# ---------------------------------------------------------------------------
# Sheet furniture: border, title block, notes, tables, grids, dimensions
# ---------------------------------------------------------------------------


def border(d: Drawing, layer: str):
    """Draw the sheet border with a binding margin on the left."""
    d.rect(layer, (mm(20), mm(10), PAGE_W - mm(10), PAGE_H - mm(10)), width=0.8)


def title_block(d: Drawing, layer: str, proj: Project, info: SheetInfo, structural: bool) -> dict:
    """Draw the ruled title block at the bottom right; return cell centres by field."""
    right, bottom = PAGE_W - mm(10), PAGE_H - mm(10)
    left = right - mm(180)
    heights = [20, 24, 18, 16, 20]
    top = bottom - mm(sum(heights))
    ys = [top]
    for h in heights:
        ys.append(ys[-1] + mm(h))
    # outer frame (left edge and top edge; right and bottom are the border)
    d.line(layer, (left, top), (left, bottom), width=0.6)
    d.line(layer, (left, top), (right, top), width=0.6)
    for y in ys[1:-1]:
        d.line(layer, (left, y), (right, y), width=0.35)
    practice = proj.engineer if structural else proj.practice
    d.text(layer, (left + mm(4), ys[0] + mm(9)), practice, 14, bold=True)
    d.text(layer, (left + mm(4), ys[0] + mm(15)), "MADE-UP PRACTICE FOR DEMONSTRATION ONLY", 7)
    centres: dict[str, list[float]] = {}
    lab = 6.0

    if proj.style.title_block == "a":
        # PROJECT
        d.text(layer, (left + mm(2), ys[1] + mm(3)), "PROJECT", lab)
        d.text(layer, (left + mm(4), ys[1] + mm(10)), proj.address, 10)
        d.text(layer, (left + mm(4), ys[1] + mm(16)), "MADE-UP SAMPLE PROJECT", 10)
        centres["project"] = [left + mm(90), ys[1] + mm(12)]
        # DRAWING TITLE
        d.text(layer, (left + mm(2), ys[2] + mm(3)), "DRAWING TITLE", lab)
        d.text(layer, (left + mm(4), ys[2] + mm(12)), info.title, 14, bold=True)
        centres["title"] = [left + mm(90), ys[2] + mm(9)]
        # DRAWN | DATE | SCALE
        x1, x2 = left + mm(40), left + mm(90)
        d.line(layer, (x1, ys[3]), (x1, ys[4]), width=0.35)
        d.line(layer, (x2, ys[3]), (x2, ys[4]), width=0.35)
        for x, label, value, key in (
            (left, "DRAWN", proj.drawn, "drawn"),
            (x1, "DATE", info.date, "date"),
            (x2, "SCALE", info.scale, "scale"),
        ):
            d.text(layer, (x + mm(2), ys[3] + mm(3)), label, lab)
            if value:
                d.text(layer, (x + mm(4), ys[3] + mm(11)), value, 10)
            centres[key] = [x + mm(20), ys[3] + mm(8)]
        # DRAWING NO | REV
        x3 = left + mm(130)
        d.line(layer, (x3, ys[4]), (x3, ys[5]), width=0.35)
        d.text(layer, (left + mm(2), ys[4] + mm(3)), "DRAWING NO", lab)
        d.text(layer, (left + mm(6), ys[4] + mm(15)), info.number, 20, bold=True)
        centres["sheet_number"] = [left + mm(65), ys[4] + mm(10)]
        d.text(layer, (x3 + mm(2), ys[4] + mm(3)), "REV", lab)
        if info.revision:
            d.text(layer, (x3 + mm(20), ys[4] + mm(15)), info.revision, 20, bold=True)
        centres["revision"] = [x3 + mm(25), ys[4] + mm(10)]
    else:
        # Variant B: labels at the left of each cell, values to the right on the same line.
        d.text(layer, (left + mm(2), ys[1] + mm(8)), "PROJECT", 7, bold=True)
        d.text(layer, (left + mm(30), ys[1] + mm(8)), proj.address, 10)
        d.text(layer, (left + mm(30), ys[1] + mm(15)), "MADE-UP SAMPLE PROJECT", 10)
        centres["project"] = [left + mm(90), ys[1] + mm(12)]
        d.text(layer, (left + mm(2), ys[2] + mm(10)), "TITLE", 7, bold=True)
        if info.title:
            d.text(layer, (left + mm(30), ys[2] + mm(11)), info.title, 13, bold=True)
        centres["title"] = [left + mm(90), ys[2] + mm(9)]
        x1 = left + mm(110)
        d.line(layer, (x1, ys[3]), (x1, ys[4]), width=0.35)
        d.text(layer, (left + mm(2), ys[3] + mm(10)), "DWG NO.", 7, bold=True)
        d.text(layer, (left + mm(30), ys[3] + mm(11.5)), info.number, 16, bold=True)
        centres["sheet_number"] = [left + mm(55), ys[3] + mm(8)]
        d.text(layer, (x1 + mm(2), ys[3] + mm(10)), "REVISION", 7, bold=True)
        if info.revision:
            d.text(layer, (x1 + mm(30), ys[3] + mm(11.5)), info.revision, 16, bold=True)
        centres["revision"] = [x1 + mm(35), ys[3] + mm(8)]
        xa, xb = left + mm(60), left + mm(120)
        d.line(layer, (xa, ys[4]), (xa, ys[5]), width=0.35)
        d.line(layer, (xb, ys[4]), (xb, ys[5]), width=0.35)
        for x, label, value, key in (
            (left, "SCALE", info.scale, "scale"),
            (xa, "DATE", info.date, "date"),
            (xb, "DRAWN BY", proj.drawn, "drawn"),
        ):
            d.text(layer, (x + mm(2), ys[4] + mm(11)), label, 7, bold=True)
            if value:
                d.text(layer, (x + mm(22), ys[4] + mm(11)), value, 10)
            centres[key] = [x + mm(30), ys[4] + mm(10)]
    return centres


def notes_block(
    d: Drawing, layer: str, x: float, y: float, heading: str, lines: list[str]
) -> list[float]:
    """Write a notes block (heading plus numbered lines); return its centre."""
    d.text(layer, (x, y), heading, 10, bold=True)
    d.line(
        layer, (x, y + 3), (x + pymupdf.get_text_length(heading, FONT_BOLD, 10), y + 3), width=0.4
    )
    yy = y + 18
    widest = 0.0
    for i, s in enumerate(lines, start=1):
        txt = f"{i}. {s}"
        d.text(layer, (x, yy), txt, 8)
        widest = max(widest, pymupdf.get_text_length(txt, FONT, 8))
        yy += 12
    return [x + widest / 2, (y + yy) / 2]


def ruled_table(
    d: Drawing,
    layer: str,
    x: float,
    y: float,
    title: str,
    headers: list[str],
    widths_mm: list[float],
    rows: list[list[str]],
    row_mm: float = 8.0,
) -> list[list[float]]:
    """Draw a schedule as separate ruled lines (as CAD exports it); return row centres."""
    d.text(layer, (x, y - mm(3)), title, 12, bold=True)
    xs = [x]
    for w in widths_mm:
        xs.append(xs[-1] + mm(w))
    n = len(rows) + 1
    ys = [y + mm(row_mm) * i for i in range(n + 1)]
    for i, yy in enumerate(ys):
        d.line(layer, (xs[0], yy), (xs[-1], yy), width=0.6 if i in (0, 1, n) else 0.25)
    for i, xx in enumerate(xs):
        d.line(layer, (xx, ys[0]), (xx, ys[-1]), width=0.6 if i in (0, len(xs) - 1) else 0.25)
    for j, h in enumerate(headers):
        d.text_mid(layer, ((xs[j] + xs[j + 1]) / 2, (ys[0] + ys[1]) / 2), h, 8, bold=True)
    centres = []
    for i, row in enumerate(rows, start=1):
        for j, cell in enumerate(row):
            if cell:
                d.text_mid(layer, ((xs[j] + xs[j + 1]) / 2, (ys[i] + ys[i + 1]) / 2), cell, 8)
        centres.append([(xs[0] + xs[-1]) / 2, (ys[i] + ys[i + 1]) / 2])
    return centres


def grid(d: Drawing, layer: str, f: Frame, proj: Project, x_ext, y_ext):
    """Draw chain-dashed gridlines with labelled bubbles (top and left)."""
    r = mm(proj.style.bubble_mm) / 2
    for label, gx in proj.grids_v:
        top = f.p(gx, y_ext[0])
        bot = f.p(gx, y_ext[1])
        d.line(layer, top, bot, width=0.25, color=GRID_COLOUR, dashes=CHAIN)
        c = (top[0], top[1] - r)
        d.circle(layer, c, r, width=0.35)
        d.text_mid(layer, c, label, 11)
        if proj.style.bubbles_both_ends:
            c2 = (bot[0], bot[1] + r)
            d.circle(layer, c2, r, width=0.35)
            d.text_mid(layer, c2, label, 11)
    for label, gy in proj.grids_h:
        lft = f.p(x_ext[0], gy)
        rgt = f.p(x_ext[1], gy)
        d.line(layer, lft, rgt, width=0.25, color=GRID_COLOUR, dashes=CHAIN)
        c = (lft[0] - r, lft[1])
        d.circle(layer, c, r, width=0.35)
        d.text_mid(layer, c, label, 11)
        if proj.style.bubbles_both_ends:
            c2 = (rgt[0] + r, rgt[1])
            d.circle(layer, c2, r, width=0.35)
            d.text_mid(layer, c2, label, 11)


def dim_chain(
    d: Drawing,
    layer: str,
    a_pts: list[tuple[float, float]],
    normal,
    offset_pt: float,
    texts: list[str],
):
    """Draw a chained dimension on one line through the object points `a_pts`.

    `a_pts` are page points on the object, in order along the line; `normal`
    is the unit vector from the object to the dimension line. One text per
    gap between consecutive points. Ticks at every point, extension lines from
    the object to just past the dimension line.
    """
    nx, ny = normal
    q = [(p[0] + nx * offset_pt, p[1] + ny * offset_pt) for p in a_pts]
    ux, uy = q[-1][0] - q[0][0], q[-1][1] - q[0][1]
    ln = math.hypot(ux, uy)
    ux, uy = ux / ln, uy / ln
    over = mm(1.5)
    d.line(
        layer,
        (q[0][0] - ux * over, q[0][1] - uy * over),
        (q[-1][0] + ux * over, q[-1][1] + uy * over),
        width=0.18,
    )
    # tick direction: halfway between u and the "up" (or "left") perpendicular, like "/"
    vx, vy = (0.0, -1.0) if abs(ux) > abs(uy) else (-1.0, 0.0)
    tx, ty = (ux + vx) / math.sqrt(2), (uy + vy) / math.sqrt(2)
    h = mm(1.25)
    for p, qq in zip(a_pts, q, strict=True):
        d.line(
            layer,
            (p[0] + nx * mm(1.0), p[1] + ny * mm(1.0)),
            (qq[0] + nx * over, qq[1] + ny * over),
            width=0.18,
        )
        d.line(
            layer, (qq[0] - tx * h, qq[1] - ty * h), (qq[0] + tx * h, qq[1] + ty * h), width=0.35
        )
    for i, s in enumerate(texts):
        mx, my = (q[i][0] + q[i + 1][0]) / 2, (q[i][1] + q[i + 1][1]) / 2
        if abs(ux) > abs(uy):
            d.text(layer, (mx, my - mm(1.0)), s, 7, "centre")
        else:
            d.text(layer, (mx - mm(1.0), my), s, 7, "centre", rotate=90)


def dim(d: Drawing, layer: str, a1, a2, normal, offset_pt: float, text: str):
    """Draw a single tick dimension between object points `a1` and `a2`."""
    dim_chain(d, layer, [a1, a2], normal, offset_pt, [text])


def tag_shape(d: Drawing, layer: str, c, text: str, shape: str, size: float):
    """Draw a tag: the text inside a small rectangle, hexagon or circle."""
    w = max(pymupdf.get_text_length(text, FONT, size) + 9, 22)
    h = size + 7
    if shape == "rect":
        d.rect(layer, (c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2), width=0.3)
    elif shape == "hex":
        k = h / 2
        pts = [
            (c[0] - w / 2, c[1]),
            (c[0] - w / 2 + k, c[1] - h / 2),
            (c[0] + w / 2 - k, c[1] - h / 2),
            (c[0] + w / 2, c[1]),
            (c[0] + w / 2 - k, c[1] + h / 2),
            (c[0] - w / 2 + k, c[1] + h / 2),
        ]
        d.polyline(layer, pts, closed=True, width=0.3)
    else:
        d.circle(layer, c, max(w, h) / 2 - 1, width=0.3)
    d.text_mid(layer, c, text, size)


def ref_bubble(d: Drawing, layer: str, c, number: str, sheet: str, pointer=None):
    """Draw a detail or elevation reference: a split circle, number over sheet number."""
    r = mm(6)
    d.circle(layer, c, r, width=0.35)
    d.line(layer, (c[0] - r, c[1]), (c[0] + r, c[1]), width=0.25)
    d.text_mid(layer, (c[0], c[1] - r * 0.45), number, 9, bold=True)
    d.text_mid(layer, (c[0], c[1] + r * 0.45), sheet, 6.5)
    if pointer is not None:
        # a solid triangle pointing in direction `pointer` (unit vector)
        px, py = pointer
        tip = (c[0] + px * r * 1.7, c[1] + py * r * 1.7)
        side = (-py, px)
        b1 = (c[0] + px * r * 0.95 + side[0] * r * 0.6, c[1] + py * r * 0.95 + side[1] * r * 0.6)
        b2 = (c[0] + px * r * 0.95 - side[0] * r * 0.6, c[1] + py * r * 0.95 - side[1] * r * 0.6)
        d.polyline(layer, [tip, b1, b2], closed=True, width=0.25, fill=BLACK)


def north_point(d: Drawing, layer: str, c):
    """Draw a simple north point."""
    r = mm(8)
    d.circle(layer, c, r, width=0.3)
    d.polyline(
        layer,
        [(c[0], c[1] - r), (c[0] + r * 0.35, c[1] + r * 0.6), (c[0], c[1] + r * 0.3)],
        closed=True,
        width=0.3,
        fill=BLACK,
    )
    d.polyline(
        layer,
        [(c[0], c[1] - r), (c[0] - r * 0.35, c[1] + r * 0.6), (c[0], c[1] + r * 0.3)],
        closed=True,
        width=0.3,
    )
    d.text_mid(layer, (c[0], c[1] - r - 10), "N", 12, bold=True)


def view_title(d: Drawing, layer: str, c, name: str, scale: str):
    """Write a view title with its scale, underlined."""
    w = pymupdf.get_text_length(name, FONT_BOLD, 14)
    d.text(layer, (c[0] - w / 2, c[1]), name, 14, bold=True)
    d.line(layer, (c[0] - w / 2, c[1] + 4), (c[0] + w / 2, c[1] + 4), width=0.8)
    d.line(layer, (c[0] - w / 2, c[1] + 6.5), (c[0] + w / 2, c[1] + 6.5), width=0.25)
    if scale:
        d.text(layer, (c[0] + w / 2 + 10, c[1]), scale, 9)


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------


def wall_faces(walls: list[Wall], openings: list[Opening]):
    """Return (wall, side, [(a, b), ...]) for each wall face, broken at openings and junctions."""
    out = []
    for w in walls:
        for side in (-1, 1):
            if w.external:
                outer = side != w.interior
                ext = (
                    (w.start - w.thick / 2, w.end + w.thick / 2)
                    if outer
                    else (w.start + w.thick / 2, w.end - w.thick / 2)
                )
            else:
                ext = (w.start, w.end)
            gaps = [
                (o.centre - o.width / 2, o.centre + o.width / 2)
                for o in openings
                if o.wall == w.name
            ]
            face_at = w.at + side * w.thick / 2
            for v in walls:
                if v is w or v.external or v.axis == w.axis:
                    continue
                for endpoint in (v.start, v.end):
                    if abs(endpoint - face_at) < 1 and w.start - 1 <= v.at <= w.end + 1:
                        gaps.append((v.at - v.thick / 2, v.at + v.thick / 2))
            out.append((w, side, subtract(ext, gaps)))
    return out


def draw_walls_and_openings(
    d: Drawing,
    f: Frame,
    proj: Project,
    openings: list[Opening],
    wall_layer: str,
    glaz_layer: str | None,
    door_layer: str | None,
    colour=BLACK,
    width=0.5,
):
    """Draw walls as double lines with window and door openings."""
    walls = {w.name: w for w in proj.walls}
    for w, side, parts in wall_faces(proj.walls, openings):
        at = w.at + side * w.thick / 2
        for a, b in parts:
            d.line(
                wall_layer,
                f.p(*axis_point(w, a, at)),
                f.p(*axis_point(w, b, at)),
                width=width,
                color=colour,
            )
    for o in openings:
        w = walls[o.wall]
        lo, hi = o.centre - o.width / 2, o.centre + o.width / 2
        for e in (lo, hi):  # jambs
            d.line(
                wall_layer,
                f.p(*axis_point(w, e, w.at - w.thick / 2)),
                f.p(*axis_point(w, e, w.at + w.thick / 2)),
                width=width,
                color=colour,
            )
        if o.kind == "window" and glaz_layer:
            for off in (-w.thick / 2, -20, 20, w.thick / 2):
                d.line(
                    glaz_layer,
                    f.p(*axis_point(w, lo, w.at + off)),
                    f.p(*axis_point(w, hi, w.at + off)),
                    width=0.18 if abs(off) > 30 else 0.25,
                )
        if o.kind == "door" and door_layer:
            face = w.at + o.inside * w.thick / 2
            hinge_along, far_along = (lo, hi) if o.hinge == "low" else (hi, lo)
            hinge = axis_point(w, hinge_along, face)
            tip = axis_point(w, hinge_along, face + o.inside * o.width)
            far = axis_point(w, far_along, face)
            step = 40 if far_along > hinge_along else -40
            leaf = [
                axis_point(w, hinge_along, face),
                axis_point(w, hinge_along, face + o.inside * o.width),
                axis_point(w, hinge_along + step, face + o.inside * o.width),
                axis_point(w, hinge_along + step, face),
            ]
            d.polyline(door_layer, [f.p(*p) for p in leaf], closed=True, width=0.3)
            d.quarter_arc(door_layer, f.p(*hinge), f.p(*tip), f.p(*far), width=0.18)


def tag_position(proj: Project, o: Opening) -> tuple[float, float]:
    """Return the building position of an opening's tag."""
    w = next(w for w in proj.walls if w.name == o.wall)
    return axis_point(w, o.centre, w.at + o.inside * (w.thick / 2 + o.tag_offset))


def opening_dims(d: Drawing, f: Frame, proj: Project, openings: list[Opening], layer: str):
    """Dimension every opening: one tick dimension each, or chained per wall."""
    walls = {w.name: w for w in proj.walls}
    if not proj.style.chained_dims:
        for o in openings:
            w = walls[o.wall]
            out = -o.inside
            face = w.at + out * w.thick / 2
            a1 = f.p(*axis_point(w, o.centre - o.width / 2, face))
            a2 = f.p(*axis_point(w, o.centre + o.width / 2, face))
            n = (0.0, float(out)) if w.axis == "h" else (float(out), 0.0)
            dim(d, layer, a1, a2, n, f.d(o.dim_offset), f"{o.width:.0f}")
        return
    # chained: per external wall, corner to corner through every opening edge
    for w in proj.walls:
        ops = sorted((o for o in openings if o.wall == w.name), key=lambda o: o.centre)
        if not ops:
            continue
        if not w.external:
            for o in ops:
                out = -o.inside
                face = w.at + out * w.thick / 2
                a1 = f.p(*axis_point(w, o.centre - o.width / 2, face))
                a2 = f.p(*axis_point(w, o.centre + o.width / 2, face))
                n = (0.0, float(out)) if w.axis == "h" else (float(out), 0.0)
                dim(d, layer, a1, a2, n, f.d(o.dim_offset), f"{o.width:.0f}")
            continue
        out = -w.interior
        face = w.at + out * w.thick / 2
        stations = [w.start - w.thick / 2]
        for o in ops:
            stations += [o.centre - o.width / 2, o.centre + o.width / 2]
        stations.append(w.end + w.thick / 2)
        pts = [f.p(*axis_point(w, s, face)) for s in stations]
        texts = [f"{b - a:.0f}" for a, b in zip(stations, stations[1:], strict=False)]
        n = (0.0, float(out)) if w.axis == "h" else (float(out), 0.0)
        dim_chain(d, layer, pts, n, f.d(ops[0].dim_offset), texts)


def grid_dims(d: Drawing, f: Frame, proj: Project, layer: str, offset_mm: float):
    """Dimension grid to grid along the top and the left of the plan."""
    t = max(w.thick for w in proj.walls) / 2
    top = [f.p(gx, proj.grids_h[0][1] - t) for _, gx in proj.grids_v]
    texts = [f"{b[1] - a[1]:.0f}" for a, b in zip(proj.grids_v, proj.grids_v[1:], strict=False)]
    dim_chain(d, layer, top, (0.0, -1.0), f.d(offset_mm), texts)
    left = [f.p(proj.grids_v[0][1] - t, gy) for _, gy in proj.grids_h]
    texts = [f"{b[1] - a[1]:.0f}" for a, b in zip(proj.grids_h, proj.grids_h[1:], strict=False)]
    dim_chain(d, layer, left, (-1.0, 0.0), f.d(offset_mm), texts)


def plan_extents(proj: Project) -> tuple[tuple[float, float], tuple[float, float]]:
    """Return the gridline extents (x from-to, y from-to) in building mm."""
    x0, x1 = proj.grids_v[0][1], proj.grids_v[-1][1]
    y0, y1 = proj.grids_h[0][1], proj.grids_h[-1][1]
    return (x0 - 4000, x1 + 2500), (y0 - 4000, y1 + 2500)


def arch_plan(doc, layers, proj: Project, info: SheetInfo, openings: list[Opening]) -> dict:
    """Draw the architectural floor plan; return what the reader should find."""
    d = Drawing(doc, layers)
    f = Frame(proj.plan_origin)
    border(d, "A-TTLB")
    x_ext, y_ext = plan_extents(proj)
    grid(d, "A-GRID", f, proj, x_ext, y_ext)
    draw_walls_and_openings(d, f, proj, openings, "A-WALL", "A-GLAZ", "A-DOOR")
    tags = []
    for o in openings:
        c = f.p(*tag_position(proj, o))
        shape = proj.style.window_tag if o.kind == "window" else "circle"
        tag_shape(d, "A-ANNO", c, o.tag, shape, proj.style.tag_size)
        tags.append({"tag": o.tag, "near_mm": world_of(c)})
    for name, x, y in proj.rooms:
        d.text_mid(layer="A-ANNO", c=f.p(x, y), s=name, size=10)
    opening_dims(d, f, proj, openings, "A-DIMS")
    grid_dims(d, f, proj, "A-DIMS", 2000)
    # elevation markers referring to A-201-type sheet
    refs = []
    elev_sheet = proj.sheets["elev"].number
    mid = (proj.grids_v[1][1] + proj.grids_v[2][1]) / 2  # between two grids, clear of bubbles
    for number, y, pointer in (
        ("1", y_ext[0] - 2200, (0.0, 1.0)),
        ("2", y_ext[1] + 2200, (0.0, -1.0)),
    ):
        ref_bubble(d, "A-ANNO", f.p(mid, y), number, elev_sheet, pointer)
        refs.append(f"{number}/{elev_sheet}")
    for note in proj.notes_arch:  # "REFER TO A-501" in a note is a reference without a detail
        m = re.search(r"REFER TO ([A-Z]{1,3}-\d{2,4})", note)
        if m:
            refs.append(m.group(1))
    north_point(d, "A-ANNO", f.p(x_ext[1] + 2500, y_ext[0] + 1000))
    gx = proj.grids_v[0][1] + proj.length / 2
    view_title(d, "A-ANNO", f.p(gx, y_ext[1] + 4000), "FLOOR PLAN", "1:100")
    notes_c = notes_block(d, "A-NOTE", 1750, 170, "GENERAL NOTES", proj.notes_arch)
    centres = title_block(d, "A-TTLB", proj, info, structural=False)
    d.commit()
    return {
        "tags": tags,
        "references": refs,
        "notes_centre": world_of(notes_c),
        "title_centres": centres,
    }


def struct_plan(doc, layers, proj: Project, info: SheetInfo) -> dict:
    """Draw the structural plan: grid, columns, beams, lintels, notes."""
    d = Drawing(doc, layers)
    f = Frame(proj.plan_origin)
    border(d, "S-TTLB")
    x_ext, y_ext = plan_extents(proj)
    grid(d, "S-GRID", f, proj, x_ext, y_ext)
    # building outline (external wall outer faces), thin grey, for orientation
    t = max(w.thick for w in proj.walls if w.external) / 2
    x0, x1 = proj.grids_v[0][1] - t, proj.grids_v[-1][1] + t
    y0, y1 = proj.grids_h[0][1] - t, proj.grids_h[-1][1] + t
    d.polyline(
        "S-ANNO",
        [f.p(x0, y0), f.p(x1, y0), f.p(x1, y1), f.p(x0, y1)],
        closed=True,
        width=0.25,
        color=GREY,
    )
    tags = []
    for tag, x, y in proj.columns:
        c = f.p(x, y)
        s = f.d(300) / 2
        d.rect("S-COLS", (c[0] - s, c[1] - s, c[0] + s, c[1] + s), width=0.4, fill=DARK)
        tc = (c[0] + 22, c[1] + 22)
        tag_shape(d, "S-ANNO", tc, tag, "circle", proj.style.tag_size)
        tags.append({"tag": tag, "near_mm": world_of(tc)})
    for tag, size, p0, p1 in proj.beams:
        a, b = f.p(*p0), f.p(*p1)
        d.line("S-BEAM", a, b, width=1.2, dashes=HIDDEN)
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        horizontal = abs(b[0] - a[0]) > abs(b[1] - a[1])
        tc = (mx, my - 18) if horizontal else (mx + 26, my)
        tag_shape(d, "S-ANNO", tc, tag, "rect", proj.style.tag_size)
        d.text(
            "S-ANNO", (tc[0] + 16, tc[1] + 3) if horizontal else (tc[0] - 14, tc[1] + 22), size, 7
        )
        tags.append({"tag": tag, "near_mm": world_of(tc)})
    walls = {w.name: w for w in proj.walls}
    for o in proj.openings:
        mark = proj.lintels.get(o.tag)
        if not mark:
            continue
        w = walls[o.wall]
        span = o.width + 300
        a = f.p(*axis_point(w, o.centre - span / 2, w.at))
        b = f.p(*axis_point(w, o.centre + span / 2, w.at))
        d.line("S-BEAM", a, b, width=1.6)
        c = f.p(*tag_position(proj, o))
        tag_shape(d, "S-ANNO", c, mark, "rect", proj.style.tag_size)
        tags.append({"tag": mark, "near_mm": world_of(c)})
    grid_dims(d, f, proj, "S-DIMS", 1200)
    gx = proj.grids_v[0][1] + proj.length / 2
    view_title(d, "S-ANNO", f.p(gx, y_ext[1] + 4000), "STRUCTURAL PLAN", "1:100")
    notes_block(d, "S-ANNO", 1750, 170, "STRUCTURAL NOTES", proj.notes_struct)
    centres = title_block(d, "S-TTLB", proj, info, structural=True)
    d.commit()
    return {"tags": tags, "references": [], "title_centres": centres}


# ---------------------------------------------------------------------------
# Elevations and schedules
# ---------------------------------------------------------------------------


def elevations_sheet(doc, layers, proj: Project, info: SheetInfo) -> dict:
    """Draw two elevations with window tags, levels and detail references."""
    d = Drawing(doc, layers)
    border(d, "A-TTLB")
    tags, refs = [], []
    wall_h, ridge_h, eave = 2700.0, 5200.0, 600.0
    length = proj.length + 270
    for idx, ev in enumerate(proj.elevations, start=1):
        base_y = 560 + (idx - 1) * 560  # page y of ground line
        ox = proj.plan_origin[0]  # page x of the building's start
        s = PT_PER_MM / 100

        def p(ex, ez, _ox=ox, _base=base_y, _s=s):
            return (_ox + ex * _s, _base - ez * _s)

        d.line("A-WALL", p(-2000, 0), p(length + 2000, 0), width=0.8)
        d.polyline("A-WALL", [p(0, 0), p(0, wall_h), p(length, wall_h), p(length, 0)], width=0.5)
        roof = [
            p(-eave, wall_h),
            p(length * 0.27, ridge_h),
            p(length * 0.73, ridge_h),
            p(length + eave, wall_h),
        ]
        d.polyline("A-WALL", roof, closed=True, width=0.5)
        for w in ev["windows"]:
            x0, x1 = w["ex"] - w["width"] / 2, w["ex"] + w["width"] / 2
            z0, z1 = w["sill"], w["sill"] + w["height"]
            d.rect("A-GLAZ", (*p(x0, z1), *p(x1, z0)), width=0.4)
            d.rect("A-GLAZ", (*p(x0 + 60, z1 - 60), *p(x1 - 60, z0 + 60)), width=0.2)
            if w["width"] >= 1500:
                d.line("A-GLAZ", p(w["ex"], z0 + 60), p(w["ex"], z1 - 60), width=0.2)
            c = p(w["ex"], z0 - 450)
            tag_shape(d, "A-ANNO", c, w["tag"], proj.style.window_tag, proj.style.tag_size)
            tags.append({"tag": w["tag"], "near_mm": world_of(c)})
        # levels at the right
        for z, label in (
            (0, "FFL RL 10.000"),
            (wall_h, "CEILING RL 12.700"),
            (ridge_h, "RIDGE RL 15.200"),
        ):
            a = p(length + 1200, z)
            d.line("A-ANNO", a, (a[0] + 60, a[1]), width=0.25)
            d.polyline(
                "A-ANNO",
                [a, (a[0] - 4, a[1] - 6), (a[0] + 4, a[1] - 6)],
                closed=True,
                width=0.25,
                fill=BLACK,
            )
            d.text("A-ANNO", (a[0] + 8, a[1] - 3), label, 7)
        for ref in proj.detail_refs:
            if ref["elevation"] != idx:
                continue
            target = p(ref["ex"], ref["ez"])
            c = (target[0] + 60, target[1] - 55)
            d.line("A-ANNO", target, (c[0] - mm(4.2), c[1] + mm(4.2)), width=0.25)
            ref_bubble(d, "A-ANNO", c, ref["number"], ref["sheet"])
            refs.append({"ref": f"{ref['number']}/{ref['sheet']}", "near_mm": world_of(c)})
        view_title(d, "A-ANNO", p(length / 2, -1500), ev["name"], "1:100")
    notes_block(
        d,
        "A-NOTE",
        1750,
        170,
        "NOTES",
        [
            "WINDOW SIZES AND TYPES ARE SHOWN IN THE WINDOW SCHEDULE.",
            "ROOF SHEETING AND FLASHINGS TO MANUFACTURER'S DETAILS.",
        ],
    )
    centres = title_block(d, "A-TTLB", proj, info, structural=False)
    d.commit()
    return {
        "tags": tags,
        "references": [r["ref"] for r in refs],
        "reference_positions": refs,
        "title_centres": centres,
    }


def schedule_rows_text(rows: list[dict], columns: list[str]) -> list[list[str]]:
    """Return table cell strings for rows, in column order."""
    out = []
    for r in rows:
        out.append([str(r.get(c, "")) if r.get(c) is not None else "" for c in columns])
    return out


ATTR_COLUMNS_WINDOW = ["mark", "width_mm", "height_mm", "type"]
ATTR_COLUMNS_LINTEL = ["mark", "size", "span_mm", "opening_width_mm", "location"]


def arch_schedule_sheet(
    doc, layers, proj: Project, info: SheetInfo, window_rows, door_rows
) -> dict:
    """Draw the window and door schedule sheet."""
    d = Drawing(doc, layers)
    border(d, "A-TTLB")
    ruled_table(
        d,
        "A-ANNO",
        300,
        300,
        "WINDOW SCHEDULE",
        proj.window_headers,
        [22, 26, 26, 50],
        schedule_rows_text(window_rows, ATTR_COLUMNS_WINDOW),
    )
    ruled_table(
        d,
        "A-ANNO",
        300,
        300 + mm(8) * (len(window_rows) + 1) + 110,
        "DOOR SCHEDULE",
        proj.door_headers,
        [22, 26, 26, 50],
        schedule_rows_text(door_rows, ATTR_COLUMNS_WINDOW),
    )
    notes_block(
        d,
        "A-NOTE",
        1100,
        300,
        "SCHEDULE NOTES",
        [
            "ALL SIZES ARE NOMINAL OPENING SIZES IN MILLIMETRES.",
            "GLAZING TO BE CLEAR UNLESS NOTED AS OBSCURE.",
            "CONFIRM ALL OPENING SIZES ON SITE BEFORE ORDERING.",
        ],
    )
    centres = title_block(d, "A-TTLB", proj, info, structural=False)
    d.commit()
    return {"tags": [], "references": [], "title_centres": centres}


def struct_schedule_sheet(doc, layers, proj: Project, info: SheetInfo) -> dict:
    """Draw the lintel schedule sheet."""
    d = Drawing(doc, layers)
    border(d, "S-TTLB")
    ruled_table(
        d,
        "S-ANNO",
        300,
        300,
        "LINTEL SCHEDULE",
        proj.lintel_headers,
        [22, 40, 24, 28, 30],
        schedule_rows_text(proj.lintel_rows, ATTR_COLUMNS_LINTEL),
    )
    notes_block(
        d,
        "S-ANNO",
        1100,
        300,
        "LINTEL NOTES",
        [
            "SPAN INCLUDES 150 MM BEARING EACH END.",
            "OPENING IS THE ARCHITECTURAL OPENING WIDTH.",
            "ALL LINTELS HOT-DIP GALVANISED.",
        ],
    )
    centres = title_block(d, "S-TTLB", proj, info, structural=True)
    d.commit()
    return {"tags": [], "references": [], "title_centres": centres}


# ---------------------------------------------------------------------------
# Expected lists and answer keys
# ---------------------------------------------------------------------------


def expected_rows(rows: list[dict], kind: str) -> list[dict]:
    """Return schedule rows as the reader should report them."""
    out = []
    for r in rows:
        item = {"mark": r["mark"]}
        for k, v in r.items():
            if k != "mark" and v not in (None, ""):
                item[k] = v
        item["schedule_kind"] = kind
        out.append(item)
    return out


def expected_sheet(
    info: SheetInfo, gridlines: list[str], tags: list[dict], refs: list[str], rows: list[dict]
) -> dict:
    """Return the hand-checked list for one sheet."""
    return {
        "sheet": info.number,
        "title_fields": {
            "sheet_number": info.number,
            "title": info.title or None,
            "revision": info.revision or None,
            "scale": info.scale or None,
            "date": info.date or None,
        },
        "gridlines": sorted(gridlines),
        "tags": sorted(t["tag"] for t in tags),
        "references": sorted(refs),
        "schedule_rows": rows,
    }


def write_yaml(path: Path, data) -> None:
    """Write YAML with a header line saying the data is made up."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "# Made-up sample data written by samples/generate.py. Do not edit by hand.\n"
    text += yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(text)


def save(doc: pymupdf.Document, path: Path, title: str) -> None:
    """Save a PDF with metadata saying it is made up."""
    doc.set_metadata(
        {
            "title": title,
            "author": "Crosspin AI sample generator",
            "subject": "Made-up sample drawing set for demonstration",
            "creator": "samples/generate.py",
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path, garbage=3, deflate=True)
    doc.close()


def build_set(proj: Project, out_dir: Path, rev_b: dict) -> dict:
    """Draw every sheet of one set (revisions A and B); return per-sheet results."""
    results: dict[str, dict] = {}
    labels = [g[0] for g in proj.grids_v] + [g[0] for g in proj.grids_h]
    s = proj.sheets

    doc, layers = new_doc(ARCH_LAYERS)
    plan = arch_plan(doc, layers, proj, s["plan"], proj.openings)
    elev = elevations_sheet(doc, layers, proj, s["elev"])
    arch_schedule_sheet(doc, layers, proj, s["sched"], proj.window_rows, proj.door_rows)
    save(
        doc, out_dir / f"{proj.key}-rev-a-architectural.pdf", f"{proj.key} architectural revision A"
    )
    results[s["plan"].number] = {
        "expected": expected_sheet(s["plan"], labels, plan["tags"], plan["references"], []),
        "draw": plan,
    }
    results[s["elev"].number] = {
        "expected": expected_sheet(s["elev"], [], elev["tags"], elev["references"], []),
        "draw": elev,
    }
    results[s["sched"].number] = {
        "expected": expected_sheet(
            s["sched"],
            [],
            [],
            [],
            expected_rows(proj.window_rows, "window") + expected_rows(proj.door_rows, "door"),
        ),
        "draw": {"title_centres": {}},
    }

    doc, layers = new_doc(STRUCT_LAYERS)
    splan = struct_plan(doc, layers, proj, s["splan"])
    struct_schedule_sheet(doc, layers, proj, s["ssched"])
    save(doc, out_dir / f"{proj.key}-rev-a-structural.pdf", f"{proj.key} structural revision A")
    results[s["splan"].number] = {
        "expected": expected_sheet(s["splan"], labels, splan["tags"], [], []),
        "draw": splan,
    }
    results[s["ssched"].number] = {
        "expected": expected_sheet(
            s["ssched"], [], [], [], expected_rows(proj.lintel_rows, "lintel")
        ),
        "draw": {},
    }

    # Revision B: the plan and the schedule with one opening widened.
    doc, layers = new_doc(ARCH_LAYERS)
    openings_b = copy.deepcopy(proj.openings)
    for o in openings_b:
        if o.tag == rev_b["tag"]:
            o.width = rev_b["to"]
    info_plan_b = copy.copy(s["plan"])
    info_plan_b.revision, info_plan_b.date = "B", rev_b["date"]
    info_sched_b = copy.copy(s["sched"])
    info_sched_b.revision = "B"
    windows_b = copy.deepcopy(proj.window_rows)
    for r in windows_b:
        if r["mark"] == rev_b["tag"]:
            r["width_mm"] = rev_b["to"]
    plan_b = arch_plan(doc, layers, proj, info_plan_b, openings_b)
    arch_schedule_sheet(doc, layers, proj, info_sched_b, windows_b, proj.door_rows)
    save(
        doc, out_dir / f"{proj.key}-rev-b-architectural.pdf", f"{proj.key} architectural revision B"
    )
    results[f"{s['plan'].number}@B"] = {
        "expected": expected_sheet(info_plan_b, labels, plan_b["tags"], plan_b["references"], []),
        "draw": plan_b,
    }
    results[f"{s['sched'].number}@B"] = {
        "expected": expected_sheet(
            info_sched_b,
            [],
            [],
            [],
            expected_rows(windows_b, "window") + expected_rows(proj.door_rows, "door"),
        ),
        "draw": {},
    }
    for key, res in results.items():
        name = key.replace("@B", "-rev-B")
        write_yaml(out_dir / "expected" / f"{name}.yaml", res["expected"])
    return results


def tag_near(results: dict, sheet: str, tag: str) -> list[float]:
    """Return the world position of the first tag with this text on a sheet."""
    return next(t["near_mm"] for t in results[sheet]["draw"]["tags"] if t["tag"] == tag)


# ---------------------------------------------------------------------------
# Set A: 12 Example Street, Sampleton
# ---------------------------------------------------------------------------


def project_a() -> Project:
    """Return the made-up project for set A (contract section 7)."""
    ext = 270.0
    inn = 110.0
    walls = [
        Wall("A", "h", 0, 0, 24000, ext, True, 1),
        Wall("C", "h", 13000, 0, 24000, ext, True, -1),
        Wall("1", "v", 0, 0, 13000, ext, True, 1),
        Wall("4", "v", 24000, 0, 13000, ext, True, -1),
        Wall("B", "h", 6000, ext / 2, 24000 - ext / 2, inn),
        Wall("2n", "v", 8000, ext / 2, 6000 - inn / 2, inn),
        Wall("bath", "v", 12000, ext / 2, 6000 - inn / 2, inn),
        Wall("3n", "v", 16000, ext / 2, 6000 - inn / 2, inn),
    ]
    openings = [
        Opening("W2", "window", "A", 4000, 1500, 1),
        Opening("W4", "window", "A", 10000, 600, 1),
        Opening("W1", "window", "A", 20000, 2400, 1),
        Opening("W1", "window", "C", 4000, 2400, -1),
        Opening("W3", "window", "C", 12000, 1200, -1),
        Opening("W1", "window", "4", 9500, 2400, -1),
        Opening("D1", "door", "1", 9500, 920, 1, hinge="low", tag_offset=1300),
        Opening("D2", "door", "B", 6500, 870, -1, hinge="high", tag_offset=1300, dim_offset=700),
        Opening("D3", "door", "B", 9300, 820, -1, hinge="low", tag_offset=1300, dim_offset=700),
        Opening("D4", "door", "B", 14000, 720, -1, hinge="low", tag_offset=1300, dim_offset=700),
        Opening("D3", "door", "B", 17500, 820, -1, hinge="high", tag_offset=1300, dim_offset=700),
    ]
    sheets = {
        "plan": SheetInfo("A-101", "GROUND FLOOR PLAN", "A", "1:100 @ A1", "12.03.2025"),
        "elev": SheetInfo("A-201", "ELEVATIONS", "", "1:100 @ A1", "12.03.2025"),  # e5: no revision
        "sched": SheetInfo("A-501", "WINDOW AND DOOR SCHEDULE", "A", "NTS", ""),  # c1: no date
        "splan": SheetInfo("S-101", "STRUCTURAL PLAN", "A", "", "12.03.2025"),  # e8: no scale
        "ssched": SheetInfo("S-501", "LINTEL SCHEDULE", "A", "NTS", "12.03.2025"),
    }
    length = 24270.0
    return Project(
        key="set-a",
        address="12 EXAMPLE STREET, SAMPLETON",
        practice="SAMPLE DESIGN STUDIO",
        engineer="EXAMPLE STRUCTURES",
        drawn="PT",
        grids_v=[("1", 0), ("2", 8000), ("3", 16000), ("4", 24000)],
        grids_h=[("A", 0), ("B", 6000), ("C", 13000)],
        walls=walls,
        openings=openings,
        rooms=[
            ("BED 1", 4000, 3000),
            ("BATH", 10000, 3000),
            ("LAUNDRY", 14000, 3000),
            ("BED 2", 20000, 3000),
            ("LIVING", 4000, 9500),
            ("KITCHEN", 12000, 9500),
            ("FAMILY", 19500, 9500),
        ],
        columns=[("C1", 8000, 0), ("C2", 16000, 0), ("C3", 8000, 13000), ("C4", 16000, 13000)],
        beams=[
            ("B1", "250UB31", (0, 6000), (24000, 6000)),
            ("B2", "310UB40", (8000, 0), (8000, 13000)),
            ("B3", "310UB40", (16000, 0), (16000, 13000)),
        ],
        lintels={"W1": "L1", "W2": "L2", "W3": "L3", "W4": "L4", "D1": "L5"},
        window_rows=[
            {"mark": "W1", "width_mm": 2400, "height_mm": 1500, "type": "SLIDING"},
            {
                "mark": "W2",
                "width_mm": 900,
                "height_mm": 1200,
                "type": "AWNING",
            },  # e4: plan says 1500
            {"mark": "W3", "width_mm": 1200, "height_mm": 1500, "type": "SLIDING"},
            {"mark": "W4", "width_mm": 600, "height_mm": 900, "type": "AWNING OBSCURE"},
            {"mark": "W5", "width_mm": 1800, "height_mm": 1500, "type": "FIXED"},  # e2: no tag
        ],
        door_rows=[
            {"mark": "D1", "width_mm": 920, "height_mm": 2040, "type": "HINGED ENTRY"},
            {
                "mark": "D2",
                "width_mm": 820,
                "height_mm": 2040,
                "type": "HINGED",
            },  # e6: plan says 870
            {"mark": "D3", "width_mm": 820, "height_mm": 2040, "type": "HINGED"},
            {
                "mark": "D5",
                "width_mm": 720,
                "height_mm": 2040,
                "type": "CAVITY SLIDING",
            },  # e9: no tag
        ],
        lintel_rows=[
            {
                "mark": "L1",
                "size": "150 PFC",
                "span_mm": 2700,
                "opening_width_mm": 2400,
                "location": "W1",
            },
            {
                "mark": "L2",
                "size": "100x100x6 EA",
                "span_mm": 1200,
                "opening_width_mm": 900,
                "location": "W2",
            },
            {
                "mark": "L3",
                "size": "100x100x6 EA",
                "span_mm": 1500,
                "opening_width_mm": 1200,
                "location": "W3",
            },
            {
                "mark": "L4",
                "size": "90x90x6 EA",
                "span_mm": 900,
                "opening_width_mm": 600,
                "location": "W4",
            },
            {
                "mark": "L5",
                "size": "100x100x6 EA",
                "span_mm": 1220,
                "opening_width_mm": 920,
                "location": "D1",
            },
        ],
        window_headers=["MARK", "WIDTH", "HEIGHT", "TYPE"],
        door_headers=["MARK", "WIDTH", "HEIGHT", "TYPE"],
        lintel_headers=["MARK", "SIZE", "SPAN", "OPENING", "LOCATION"],
        elevations=[
            {
                "name": "NORTH ELEVATION",
                "windows": [
                    {"tag": "W2", "ex": length - 4135, "width": 1500, "height": 1200, "sill": 900},
                    {"tag": "W4", "ex": length - 10135, "width": 600, "height": 900, "sill": 1200},
                    {"tag": "W1", "ex": length - 20135, "width": 2400, "height": 1500, "sill": 600},
                ],
            },
            {
                "name": "SOUTH ELEVATION",
                "windows": [
                    {"tag": "W1", "ex": 4135, "width": 2400, "height": 1500, "sill": 600},
                    {"tag": "W3", "ex": 12135, "width": 1200, "height": 1500, "sill": 600},
                    {
                        "tag": "W6",
                        "ex": 20135,
                        "width": 1800,
                        "height": 450,
                        "sill": 1650,
                    },  # e7: no row
                ],
            },
        ],
        detail_refs=[
            {"elevation": 2, "number": "5", "sheet": "A-301", "ex": -600, "ez": 2700}
        ],  # e3
        notes_arch=[
            "ALL DIMENSIONS ARE IN MILLIMETRES.",
            "DO NOT SCALE FROM THIS DRAWING. USE FIGURED DIMENSIONS ONLY.",
            "CHECK ALL DIMENSIONS ON SITE BEFORE STARTING WORK.",
            "WINDOW AND DOOR SIZES ARE OPENING SIZES. REFER TO A-501.",
            "READ WITH THE STRUCTURAL DRAWINGS.",
        ],  # c2: no waterproofing note
        notes_struct=[
            "READ WITH THE ARCHITECTURAL DRAWINGS.",
            "ALL LINTELS HOT-DIP GALVANISED.",
            "MINIMUM LINTEL BEARING 150 MM EACH END.",
            "CHECK OPENING SIZES WITH THE ARCHITECT BEFORE FABRICATION.",
        ],
        sheets=sheets,
        plan_origin=(560.0, 450.0),
    )


def answer_key_a(res: dict) -> list[dict]:
    """Return the planted errors of set A (contract section 7)."""
    elev_ref = res["A-201"]["draw"]["reference_positions"][0]["near_mm"]
    a201_rev = world_of(res["A-201"]["draw"]["title_centres"]["revision"])
    return [
        {
            "id": "e1",
            "kind": "tag-without-schedule-row",
            "sheet": "A-101",
            "element": "D4",
            "near_mm": tag_near(res, "A-101", "D4"),
        },
        {"id": "e2", "kind": "schedule-row-without-tag", "sheet": "A-501", "element": "W5"},
        {
            "id": "e3",
            "kind": "reference-unresolved",
            "sheet": "A-201",
            "element": "5/A-301",
            "near_mm": elev_ref,
        },
        {
            "id": "e4",
            "kind": "size-mismatch",
            "sheet": "A-101",
            "element": "W2",
            "near_mm": tag_near(res, "A-101", "W2"),
            "detail": "schedule width 900, dimension 1500",
        },
        {
            "id": "e5",
            "kind": "title-field-missing",
            "sheet": "A-201",
            "element": "revision",
            "near_mm": a201_rev,
        },
        {
            "id": "e6",
            "kind": "size-mismatch",
            "sheet": "A-101",
            "element": "D2",
            "near_mm": tag_near(res, "A-101", "D2"),
            "detail": "schedule width 820, dimension 870",
        },
        {
            "id": "e7",
            "kind": "tag-without-schedule-row",
            "sheet": "A-201",
            "element": "W6",
            "near_mm": tag_near(res, "A-201", "W6"),
        },
        {
            "id": "e8",
            "kind": "title-field-missing",
            "sheet": "S-101",
            "element": "scale",
            "near_mm": world_of(res["S-101"]["draw"]["title_centres"]["scale"]),
            "detail": "the title block has no scale (the view title still says 1:100)",
        },
        {"id": "e9", "kind": "schedule-row-without-tag", "sheet": "A-501", "element": "D5"},
        {
            "id": "e10",
            "kind": "cross-discipline-mismatch",
            "trigger": {
                "sheet": "A-101",
                "from_revision": "A",
                "to_revision": "B",
                "element": "W3",
                "also": {"sheet": "A-501", "element": "W3", "width_mm": [1200, 1800]},
            },
            "affected": {"sheet": "S-501", "element": "L3", "opening_width_mm": 1200},
        },
        {
            "id": "c1",
            "kind": "company-checklist",
            "sheet": "A-501",
            "element": "date",
            "detail": "checklist: every sheet shows the drawing date in the title block",
        },
        {
            "id": "c2",
            "kind": "company-checklist",
            "sheet": "A-101",
            "element": "GENERAL NOTES",
            "near_mm": res["A-101"]["draw"]["notes_centre"],
            "detail": "checklist: general notes include a waterproofing note for wet areas",
        },
    ]


CHECKLIST = """# Practice QA checklist (made-up)

Sample Design Studio, a made-up practice. Drawing checks before issue.
This checklist is invented for the Crosspin AI demo.

1. Every sheet shall show the drawing number, title and revision in the title block.
2. Every sheet shall show the drawing date in the title block.
3. Every window and door tag must have a matching row in the schedule.
4. All detail and section references shall point to sheets that are in the set.
5. General notes shall include a waterproofing note for all wet areas.
6. Dimensions must be shown for every window and door opening.
7. Scales shall be stated for every drawing at scale.
8. Structural lintel schedules must match the architectural opening widths.
9. Revision clouds and the revision letter shall be updated together.
"""


# ---------------------------------------------------------------------------
# Set B: 7 Sample Lane, Exampleville (held out)
# ---------------------------------------------------------------------------


def project_b() -> Project:
    """Return the held-out project for set B: a different house and drafting variations."""
    ext = 250.0
    inn = 90.0
    walls = [
        Wall("A", "h", 0, 0, 16800, ext, True, 1),
        Wall("D", "h", 10800, 0, 16800, ext, True, -1),
        Wall("1", "v", 0, 0, 10800, ext, True, 1),
        Wall("5", "v", 16800, 0, 10800, ext, True, -1),
        Wall("C", "h", 7200, ext / 2, 16800 - ext / 2, inn),
        Wall("3c", "v", 8400, 7200 + inn / 2, 10800 - ext / 2, inn),
        Wall("2a", "v", 4200, ext / 2, 7200 - inn / 2, inn),
    ]
    openings = [
        Opening("W11", "window", "A", 2100, 1800, 1),
        Opening("D21", "door", "A", 6300, 920, 1, hinge="low", tag_offset=1250),
        Opening("W12", "window", "A", 10500, 1500, 1),
        Opening("W13", "window", "D", 4200, 1800, -1),  # b4: schedule says 1500
        Opening("W14", "window", "D", 12600, 900, -1),
        Opening("W11", "window", "5", 3600, 1800, -1),
        Opening(
            "D22", "door", "2a", 5400, 820, -1, hinge="low", tag_offset=1250, dim_offset=650
        ),  # b6
        Opening("D23", "door", "C", 2100, 820, 1, hinge="low", tag_offset=1250, dim_offset=650),
        Opening(
            "D24", "door", "C", 12600, 820, 1, hinge="high", tag_offset=1250, dim_offset=650
        ),  # b1
    ]
    sheets = {
        "plan": SheetInfo("A-110", "FLOOR PLAN", "A", "1:100 @ A1", "21.02.2025"),
        "elev": SheetInfo("A-210", "ELEVATIONS", "A", "1:100 @ A1", "21.02.2025"),
        "sched": SheetInfo("A-510", "WINDOW AND DOOR SCHEDULES", "A", "NTS", "21.02.2025"),
        "splan": SheetInfo("S-110", "FRAMING PLAN", "A", "1:100 @ A1", "21.02.2025"),
        "ssched": SheetInfo("S-510", "", "A", "NTS", "21.02.2025"),  # b5: no title
    }
    length = 16800 + 250.0
    return Project(
        key="set-b",
        address="7 SAMPLE LANE, EXAMPLEVILLE",
        practice="EXAMPLE ARCHITECTURE CO",
        engineer="SAMPLE ENGINEERS",
        drawn="JK",
        grids_v=[("1", 0), ("2", 4200), ("3", 8400), ("4", 12600), ("5", 16800)],
        grids_h=[("A", 0), ("B", 3600), ("C", 7200), ("D", 10800)],
        walls=walls,
        openings=openings,
        rooms=[
            ("BEDROOM 1", 2100, 3600),
            ("LIVING / DINING", 10500, 3600),
            ("BEDROOM 2", 5600, 9000),
            ("KITCHEN", 14800, 9200),
        ],
        columns=[("C11", 8400, 0), ("C12", 8400, 10800)],
        beams=[("B11", "200UB25", (0, 7200), (16800, 7200))],
        lintels={"W11": "L11", "W12": "L12", "W13": "L13", "W14": "L14"},
        window_rows=[
            {"mark": "W11", "width_mm": 1800, "height_mm": 1200, "type": "SLIDING"},
            {"mark": "W12", "width_mm": 1500, "height_mm": 1200, "type": "SLIDING"},
            {"mark": "W13", "width_mm": 1500, "height_mm": 1500, "type": "DOUBLE HUNG"},
            {"mark": "W14", "width_mm": 900, "height_mm": 600, "type": "AWNING OBSCURE"},
            {"mark": "W15", "width_mm": 600, "height_mm": 600, "type": "FIXED"},  # b2: no tag
        ],
        door_rows=[
            {"mark": "D21", "width_mm": 920, "height_mm": 2040, "type": "PIVOT ENTRY"},
            {"mark": "D22", "width_mm": 870, "height_mm": 2040, "type": "HINGED"},  # b6: plan 820
            {"mark": "D23", "width_mm": 820, "height_mm": 2040, "type": "HINGED"},
        ],
        lintel_rows=[
            {
                "mark": "L11",
                "size": "125 PFC",
                "span_mm": 2100,
                "opening_width_mm": 1800,
                "location": "W11",
            },
            {
                "mark": "L12",
                "size": "100x100x8 EA",
                "span_mm": 1800,
                "opening_width_mm": 1500,
                "location": "W12",
            },
            {
                "mark": "L13",
                "size": "125 PFC",
                "span_mm": 2100,
                "opening_width_mm": 1800,
                "location": "W13",
            },
            {
                "mark": "L14",
                "size": "90x90x6 EA",
                "span_mm": 1200,
                "opening_width_mm": 900,
                "location": "W14",
            },
        ],
        window_headers=["NO.", "W", "H", "TYPE"],
        door_headers=["NO.", "W", "H", "TYPE"],
        lintel_headers=["NO.", "SIZE", "SPAN", "OPENING", "LOCATION"],
        elevations=[
            {
                "name": "NORTH ELEVATION",
                "windows": [
                    {
                        "tag": "W12",
                        "ex": length - 10625,
                        "width": 1500,
                        "height": 1200,
                        "sill": 900,
                    },
                    {"tag": "W11", "ex": length - 2225, "width": 1800, "height": 1200, "sill": 900},
                ],
            },
            {
                "name": "SOUTH ELEVATION",
                "windows": [
                    {"tag": "W13", "ex": 4325, "width": 1800, "height": 1500, "sill": 600},
                    {"tag": "W14", "ex": 12725, "width": 900, "height": 600, "sill": 1500},
                ],
            },
        ],
        detail_refs=[
            {"elevation": 1, "number": "4", "sheet": "A-350", "ex": length + 600, "ez": 2700},  # b3
            {"elevation": 2, "number": "2", "sheet": "A-510", "ex": 4325, "ez": 2100},
        ],
        notes_arch=[
            "ALL DIMENSIONS IN MILLIMETRES UNLESS NOTED.",
            "FIGURED DIMENSIONS TAKE PRECEDENCE OVER SCALED DIMENSIONS.",
            "WET AREAS TO BE WATERPROOFED TO THE PROJECT SPECIFICATION.",
            "SMOKE ALARMS TO BE HARD-WIRED AND INTERCONNECTED.",
            "REFER TO A-510 FOR WINDOW AND DOOR SIZES.",
            "READ WITH THE STRUCTURAL DRAWINGS.",
        ],
        notes_struct=[
            "READ WITH THE ARCHITECTURAL DRAWINGS.",
            "LINTELS HOT-DIP GALVANISED.",
            "MINIMUM BEARING 150 MM EACH END.",
        ],
        sheets=sheets,
        plan_origin=(620.0, 480.0),
        style=Style(
            title_block="b",
            window_tag="hex",
            chained_dims=True,
            bubble_mm=12.0,
            bubbles_both_ends=True,
            tag_size=9.0,
        ),
    )


def answer_key_b(res: dict) -> list[dict]:
    """Return the planted errors of held-out set B."""
    ref = next(r for r in res["A-210"]["draw"]["reference_positions"] if r["ref"] == "4/A-350")
    return [
        {
            "id": "b1",
            "kind": "tag-without-schedule-row",
            "sheet": "A-110",
            "element": "D24",
            "near_mm": tag_near(res, "A-110", "D24"),
        },
        {"id": "b2", "kind": "schedule-row-without-tag", "sheet": "A-510", "element": "W15"},
        {
            "id": "b3",
            "kind": "reference-unresolved",
            "sheet": "A-210",
            "element": "4/A-350",
            "near_mm": ref["near_mm"],
        },
        {
            "id": "b4",
            "kind": "size-mismatch",
            "sheet": "A-110",
            "element": "W13",
            "near_mm": tag_near(res, "A-110", "W13"),
            "detail": "schedule width 1500, dimension 1800",
        },
        {"id": "b5", "kind": "title-field-missing", "sheet": "S-510", "element": "title"},
        {
            "id": "b6",
            "kind": "size-mismatch",
            "sheet": "A-110",
            "element": "D22",
            "near_mm": tag_near(res, "A-110", "D22"),
            "detail": "schedule width 870, dimension 820",
        },
        {
            "id": "b7",
            "kind": "cross-discipline-mismatch",
            "trigger": {
                "sheet": "A-110",
                "from_revision": "A",
                "to_revision": "B",
                "element": "W12",
                "also": {"sheet": "A-510", "element": "W12", "width_mm": [1500, 2100]},
            },
            "affected": {"sheet": "S-510", "element": "L12", "opening_width_mm": 1500},
        },
    ]


def main() -> None:
    """Generate both sets into samples/set-a and samples/set-b."""
    a = project_a()
    res_a = build_set(a, HERE / "set-a", {"tag": "W3", "to": 1800, "date": "19.03.2025"})
    write_yaml(HERE / "set-a" / "answer-key.yaml", answer_key_a(res_a))
    (HERE / "set-a" / "practice-qa-checklist.md").write_text(CHECKLIST)

    b = project_b()
    res_b = build_set(b, HERE / "set-b", {"tag": "W12", "to": 2100, "date": "28.02.2025"})
    write_yaml(HERE / "set-b" / "answer-key.yaml", answer_key_b(res_b))
    for out in sorted((HERE / "set-a").glob("*.pdf")) + sorted((HERE / "set-b").glob("*.pdf")):
        print("wrote", out.relative_to(HERE.parent))


if __name__ == "__main__":
    main()
