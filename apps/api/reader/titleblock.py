"""Title block stage: find the labelled boxes and read each field's value.

Labels such as DRAWING NO, TITLE, REV, SCALE, DATE and PROJECT are matched as
whole text lines (or "LABEL: value" in one line). The labels that sit closest
together form the title block. A value is the text in the same ruled cell as
its label, to the right of or below it; without ruled cells, the nearest text
to the right or below is used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from reader.backend import Box
from reader.geometry import box_centre, box_union
from reader.page import PageContext, Text

FIELDS = ("sheet_number", "title", "revision", "scale", "date", "project", "drawn")
REQUIRED_FIELDS = ("sheet_number", "title", "revision", "scale")

_LABELS: list[tuple[str, str]] = [
    ("sheet_number", r"(?:DRAWING|DWG|DRG|SHEET)\.?\s*(?:NO\.?|NUMBER|NUM\.?|#)"),
    ("title", r"(?:DRAWING|DWG|DRG|SHEET)\.?\s*TITLE|TITLE"),
    ("revision", r"REV\.?(?:\s*NO\.?)?|REVISION(?:\s*NO\.?)?|ISSUE"),
    ("scale", r"SCALE(?:\s*@\s*A\d)?|SCALES"),
    ("date", r"DATE"),
    ("project", r"PROJECT(?:\s*(?:NAME|TITLE|ADDRESS))?|JOB(?:\s*NAME)?"),
    ("drawn", r"DRAWN(?:\s*BY)?|DRAFTED(?:\s*BY)?|DRAWN\s*/\s*CHECKED"),
    ("sheet_number", r"SHEET"),
]
_LABEL_RES = [(f, re.compile(rf"^(?:{p})$")) for f, p in _LABELS]
_INLINE_RES = [(f, re.compile(rf"^(?:{p})\s*[:\-]\s*(.+)$")) for f, p in _LABELS]
_INLINE_NO_COLON = [
    ("scale", re.compile(r"^SCALE\s+((?:1\s*:\s*\d+|NTS|N\.T\.S\.?|AS SHOWN|AS INDICATED).*)$")),
    ("revision", re.compile(r"^REV(?:ISION)?\.?\s+([A-Z0-9]{1,3})$")),
]
SHEET_NUMBER_RE = re.compile(r"^[A-Z]{1,4}[-.]?\d{1,4}(?:\.\d{1,3})?[A-Z]?$")


@dataclass
class Label:
    """A title block label found on the page."""

    field: str
    text: Text
    inline_value: str | None = None


@dataclass
class FieldValue:
    """One title block field: its value (None when blank) and where it is."""

    field: str
    value: str | None
    bbox: Box
    confidence: float
    label_bbox: Box


@dataclass
class TitleBlock:
    """What the title block stage found."""

    bbox: Box | None
    fields: dict[str, FieldValue] = field(default_factory=dict)

    def value(self, name: str) -> str | None:
        """Return a field's value, or None when missing or blank."""
        f = self.fields.get(name)
        return f.value if f and f.value else None


def match_label(t: Text) -> Label | None:
    """Return the label a text line is, with its inline value if it has one."""
    s = t.upper.rstrip(":").strip()
    for name, rx in _LABEL_RES:
        if rx.match(s):
            return Label(name, t)
    for name, rx in _INLINE_RES:
        m = rx.match(t.upper)
        if m and m.group(1).strip():
            return Label(name, t, t.text[len(t.text) - len(m.group(1)) :].strip())
    for name, rx in _INLINE_NO_COLON:
        m = rx.match(t.upper)
        if m:
            return Label(name, t, m.group(1).strip())
    return None


def _clusters(labels: list[Label], gap: float = 260.0) -> list[list[Label]]:
    groups: list[list[Label]] = []
    for lab in labels:
        cx, cy = lab.text.centre
        joined = [
            g
            for g in groups
            if any(
                abs(cx - o.text.centre[0]) <= gap and abs(cy - o.text.centre[1]) <= gap for o in g
            )
        ]
        merged = [lab]
        for g in joined:
            merged += g
            groups.remove(g)
        groups.append(merged)
    return groups


def _score(group: list[Label], ctx: PageContext) -> float:
    names = {lab.field for lab in group}
    score = len(names) + sum(1 for n in names if n in REQUIRED_FIELDS)
    cx = sum(lab.text.centre[0] for lab in group) / len(group)
    cy = sum(lab.text.centre[1] for lab in group) / len(group)
    # title blocks sit against the right or bottom edge
    score += 1.0 * (cx / ctx.width) + 1.0 * (cy / ctx.height)
    return score


def _cell(ctx: PageContext, box: Box) -> Box | None:
    """Return the ruled cell around a label: the nearest lines on each side."""
    x0, y0, x1, y1 = box
    cx, cy = box_centre(box)
    reach = 420.0
    lefts = [
        v[0] for v in ctx.vlines if x0 - reach <= v[0] <= x0 + 1 and v[1] - 1 <= cy <= v[2] + 1
    ]
    rights = [
        v[0]
        for v in ctx.vlines
        if x1 - 1 <= v[0] <= x1 + reach * 1.5 and v[1] - 1 <= cy <= v[2] + 1
    ]
    tops = [h[0] for h in ctx.hlines if y0 - reach <= h[0] <= y0 + 1 and h[1] - 1 <= cx <= h[2] + 1]
    bottoms = [
        h[0] for h in ctx.hlines if y1 - 1 <= h[0] <= y1 + reach and h[1] - 1 <= cx <= h[2] + 1
    ]
    if not (lefts and rights and tops and bottoms):
        return None
    return (max(lefts), max(tops), min(rights), min(bottoms))


def _value_texts(ctx: PageContext, lab: Label, cell: Box | None, label_ids: set[int]) -> list[Text]:
    lx0, ly0, lx1, ly1 = lab.text.bbox
    if cell is not None:
        out = []
        for t in ctx.texts:
            if t.i in label_ids or t.i == lab.text.i:
                continue
            cx, cy = t.centre
            if cell[0] <= cx <= cell[2] and cell[1] <= cy <= cell[3]:
                below = cy >= ly0 - 2 and t.bbox[0] >= lx0 - 30
                right = t.bbox[0] >= lx1 - 2 and abs(cy - lab.text.centre[1]) < max(
                    t.size, lab.text.size
                )
                if below or right:
                    out.append(t)
        return sorted(out, key=lambda t: (round(t.bbox[1]), t.bbox[0]))
    # no ruled cell: nearest text to the right on the same line, else just below
    best = None
    for t in ctx.texts:
        if t.i in label_ids or t.i == lab.text.i:
            continue
        cx, cy = t.centre
        if (
            t.bbox[0] >= lx1 - 1
            and abs(cy - lab.text.centre[1]) < lab.text.size
            and t.bbox[0] - lx1 < 160
        ):
            d = t.bbox[0] - lx1
        elif cy > ly1 and cy - ly1 < 40 and t.bbox[0] < lx1 + 20 and t.bbox[2] > lx0 - 20:
            d = (cy - ly1) + 50
        else:
            continue
        if best is None or d < best[0]:
            best = (d, t)
    return [best[1]] if best else []


def _clean(name: str, value: str) -> tuple[str | None, float]:
    v = " ".join(value.split())
    if not v:
        return None, 0.0
    if name == "sheet_number":
        for token in v.upper().replace(",", " ").split():
            if SHEET_NUMBER_RE.match(token):
                return token, 0.95
        return v, 0.5
    if name == "revision":
        v2 = re.sub(r"^(REV(ISION)?\.?\s*)", "", v, flags=re.IGNORECASE).strip()
        token = v2.split()[0] if v2 else ""
        if re.match(r"^[A-Z]{1,2}\d{0,2}$|^\d{1,3}$|^[A-Z]\d{1,2}$", token.upper()):
            return token.upper(), 0.95
        return (v2 or None), 0.5
    return v, 0.9


def _read_group(ctx: PageContext, group: list[Label]):
    """Read the fields of one group of labels without marking any text."""
    label_ids = {lab.text.i for lab in group}
    fields: dict[str, FieldValue] = {}
    boxes: list[Box] = []
    used: list[Text] = []
    for lab in sorted(
        group, key=lambda lab: lab.field != "sheet_number" or lab.text.upper == "SHEET"
    ):
        if lab.field in fields and fields[lab.field].value:
            continue
        cell = _cell(ctx, lab.text.bbox)
        if lab.inline_value is not None:
            value, conf = _clean(lab.field, lab.inline_value)
            box = lab.text.bbox
            values = []
        else:
            values = _value_texts(ctx, lab, cell, label_ids)
            value, conf = _clean(lab.field, " ".join(t.text for t in values))
            box = box_union([t.bbox for t in values]) or cell or lab.text.bbox
        fields[lab.field] = FieldValue(lab.field, value, cell or box, conf, lab.text.bbox)
        boxes += [lab.text.bbox, box] + ([cell] if cell else [])
        used += values + [lab.text]
    return fields, boxes, used


def read_title_block(ctx: PageContext) -> TitleBlock:
    """Find the title block and read its fields; mark its text as used.

    The best-placed group of at least two different labels that yields at
    least one value is the title block (a header row such as "DWG NO. |
    TITLE" in a drawing list yields none, so it is skipped).

    Args:
        ctx: The page.

    Returns:
        The title block. `bbox` is None and `fields` empty when no title
        block is found.
    """
    labels = [lab for t in ctx.texts if (lab := match_label(t))]
    groups = [g for g in _clusters(labels) if len({lab.field for lab in g}) >= 2]
    for group in sorted(groups, key=lambda g: -_score(g, ctx)):
        fields, boxes, used = _read_group(ctx, group)
        if not any(f.value for f in fields.values()):
            continue
        for t in used:
            t.used = "title_block"
        bbox = _grow_to_frame(ctx, box_union(boxes))
        for t in ctx.texts:
            cx, cy = t.centre
            if t.used is None and bbox[0] <= cx <= bbox[2] and bbox[1] <= cy <= bbox[3]:
                t.used = "title_block"
        ctx.excluded.append(bbox)
        return TitleBlock(bbox, fields)
    return TitleBlock(None)


def _grow_to_frame(ctx: PageContext, bbox: Box) -> Box:
    """Grow the box to the title block's frame: the vertical line along its left edge."""
    x0, y0, x1, y1 = bbox
    cy = (y0 + y1) / 2
    for v in ctx.vlines:
        if abs(v[0] - x0) <= 3 and v[1] - 1 <= cy <= v[2] + 1 and (v[2] - v[1]) < ctx.height * 0.9:
            y0, y1 = min(y0, v[1]), max(y1, v[2])
    tops = [h for h in ctx.hlines if abs(h[1] - x0) <= 3 and h[2] >= x1 - 3 and h[0] <= y0 + 1]
    if tops:
        y0 = min(y0, max(h[0] for h in tops))
    return (x0, y0, x1, y1)
