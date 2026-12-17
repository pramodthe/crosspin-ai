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
from reader.scale import is_not_to_scale, parse_scale

FIELDS = ("sheet_number", "title", "revision", "scale", "date", "project", "drawn")
REQUIRED_FIELDS = ("sheet_number", "title", "revision", "scale")

_LABELS: list[tuple[str, str]] = [
    ("sheet_number", r"(?:DRAWING|DWG|DRG|SHEET)\.?\s*(?:NO\.?|NUMBER|NUM\.?|#)"),
    ("title", r"(?:DRAWING|DWG|DRG|SHEET)\.?\s*TITLE|TITLE"),
    ("revision", r"REV\.?(?:\s*NO\.?)?|REVISION(?:\s*NO\.?)?|ISSUE"),
    ("scale", r"SCALE(?:\s*@\s*A\d)?|SCALES"),
    ("date", r"DATE"),
    ("project", r"PROJECT(?:\s*(?:NAME|TITLE|ADDRESS|NO\.?|NUMBER))?|JOB(?:\s*(?:NAME|NO\.?))?"),
    ("drawn", r"DRAWN(?:\s*BY)?|DRAFTED(?:\s*BY)?|DRAWN\s*/\s*CHECKED"),
    ("sheet_number", r"SHEET"),
]
_LABEL_RES = [(f, re.compile(rf"^(?:{p})$")) for f, p in _LABELS]
_INLINE_RES = [(f, re.compile(rf"^(?:{p})\s*[:\-]\s*(.+)$")) for f, p in _LABELS]
_INLINE_NO_COLON = [
    ("scale", re.compile(r"^SCALE\s+((?:1\s*:\s*\d+|NTS|N\.T\.S\.?|AS SHOWN|AS INDICATED).*)$")),
    ("revision", re.compile(r"^REV(?:ISION)?\.?\s+([A-Z0-9]{1,3})$")),
]
# "A-101", "A101", "S-501", "A-101.1", and numbers with a stage or project
# prefix in front of the discipline, as many Australian practices use:
# "DD-A2011" (design development, architectural), "CD-S-301", "DA-A-8401".
SHEET_NUMBER_RE = re.compile(
    r"^(?:[A-Z]{1,3}[-.])?[A-Z]{1,4}[-.]?\d{1,4}(?:\.\d{1,3})?[A-Z]?$"
)
# Paper sizes match the sheet number shape ("A3") but never name a drawing.
PAPER_SIZE_RE = re.compile(r"^[AB][0-5]$")


@dataclass
class Label:
    """A title block label found on the page."""

    field: str
    text: Text
    inline_value: str | None = None


@dataclass
class FieldValue:
    """One title block field: its value (None when blank) and where it is.

    Attributes:
        field: The field name, e.g. "sheet_number".
        value: The value as printed, e.g. "DD-A2011"; None when blank.
        bbox: Where the value is on the page, in points.
        confidence: How sure the reader is, 0 to 1.
        label_bbox: Where the field's label is, in points.
        source: Where the value came from: "text" (the PDF's text layer),
            "ocr" (recognised from the page image) or "vision" (read by the
            vision model and confirmed on the sheet).
        model: The model that read it, for "vision" values; None otherwise.
        to_check: True for a value the vision model read that the sheet's own
            text does not confirm; the person is asked to confirm it.
    """

    field: str
    value: str | None
    bbox: Box
    confidence: float
    label_bbox: Box
    source: str = "text"
    model: str | None = None
    to_check: bool = False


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
    # A label is never another field's value, whichever group it belongs to:
    # otherwise "Scale" takes "Project No" from its own labels row instead of
    # the "1:100" printed underneath it.
    skip = label_ids | {t.i for t in ctx.texts if match_label(t)} | {lab.text.i}
    if cell is not None:
        right: list[Text] = []
        below: list[Text] = []
        for t in ctx.texts:
            if t.i in skip:
                continue
            cx, cy = t.centre
            if not (cell[0] <= cx <= cell[2] and cell[1] <= cy <= cell[3]):
                continue
            if t.bbox[0] >= lx1 - 2 and abs(cy - lab.text.centre[1]) < max(t.size, lab.text.size):
                right.append(t)
            elif cy >= ly0 - 2 and t.bbox[0] >= lx0 - 30:
                below.append(t)
        below.sort(key=lambda t: (t.bbox[1], t.bbox[0]))
        out = list(right)
        if below:
            # A ruled box can hold several fields stacked, each label above its
            # value with no rule between them: the value is the line right
            # below the label, not everything below it in the box. A title or
            # a project name may run on: further lines of the same size in the
            # same column belong to it until the next label or a line of
            # another size (a date, a sheet number).
            first = below[0]
            out.append(first)
            if lab.field in ("title", "project"):
                prev = first
                for t in below[1:]:
                    gap = t.bbox[1] - prev.bbox[3]
                    same_column = abs(t.bbox[0] - first.bbox[0]) <= 20
                    ratio = t.size / prev.size if prev.size else 1.0
                    same_size = 0.5 <= ratio <= 2.0
                    blocked = any(
                        match_label(x) is not None
                        and prev.bbox[3] - 1 <= x.bbox[1] <= t.bbox[1] + 1
                        for x in ctx.texts
                    )
                    if not (
                        same_column
                        and same_size
                        and not blocked
                        and -1 <= gap <= max(prev.size, t.size) * 1.6
                    ):
                        break
                    out.append(t)
                    prev = t
        return sorted(out, key=lambda t: (round(t.bbox[1]), t.bbox[0]))
    # no ruled cell: nearest text to the right on the same line, else just below
    best = None
    for t in ctx.texts:
        if t.i in skip:
            continue
        cx, cy = t.centre
        if (
            t.bbox[0] >= lx1 - 1
            and abs(cy - lab.text.centre[1]) < lab.text.size
            and t.bbox[0] - lx1 < 160
        ):
            d = t.bbox[0] - lx1
        elif cy > ly1 and cy - ly1 < 40 and lx0 - 20 <= t.bbox[0] <= lx1 + 40:
            # Below means in the label's own column. A long note that starts
            # far to the left and runs under the label is not its value.
            d = (cy - ly1) + 50
        else:
            continue
        if lab.field == "scale" and not (parse_scale(t.text) or is_not_to_scale(t.text)):
            # A scale value has to look like one ("1:100", "NTS"), unless it is
            # the first word of one that OCR split over two lines ("As" /
            # "indicated"): _continuation below joins those back.
            if not _starts_split_scale(t.text):
                d += 1000
        if best is None or d < best[0]:
            best = (d, t)
    if best is None:
        return []
    return [best[1], *_continuation(ctx, lab, best[1], skip)]


_SPLIT_SCALE_START = re.compile(r"^(?:AS|NOT)$")
_MAX_VALUE_LINES = 3


def _starts_split_scale(text: str) -> bool:
    """Return whether a text is the first word of "As indicated" or "Not to scale"."""
    return bool(_SPLIT_SCALE_START.match(" ".join(text.upper().split())))


def _is_other_field_value(t: Text) -> bool:
    """Return whether a line is plainly another cell's value, not more title.

    A lone revision ("B"), a drawing number ("A-501") or a scale ("1:100")
    under a title belongs to its own cell.
    """
    v = t.upper
    return bool(
        re.match(r"^[A-Z0-9]{1,2}$", v)
        or SHEET_NUMBER_RE.match(v)
        or parse_scale(v)
        or is_not_to_scale(v)
    )


def _same_column(lab: Label, first: Text, t: Text) -> bool:
    """Return whether a line below starts in the value's column.

    A title's lines share a left edge. A split scale is looser: OCR can place
    a short first word ("As") off the cell's left edge while the next word
    ("indicated") starts at it, so anything starting inside the label's
    column counts.
    """
    if lab.field == "scale":
        return lab.text.bbox[0] - 12 <= t.bbox[0] <= max(lab.text.bbox[2], first.bbox[2]) + 12
    return abs(t.bbox[0] - first.bbox[0]) <= 12


def _continuation(ctx: PageContext, lab: Label, first: Text, skip: set[int]) -> list[Text]:
    """Return the lines that continue a value directly below it, in reading order.

    A drawing title often runs over two lines ("BUILDING SEC. K - LEVEL 1" /
    "FLOOR PLAN"), and OCR splits "As indicated" the same way. A line counts
    when it starts in the same column, sits within about one line height of
    the one above, and is printed at a similar size, so a small note underneath
    is not swallowed. Only titles and split scales continue: a sheet number or
    a revision is one token.

    Args:
        ctx: The page.
        lab: The label the value belongs to.
        first: The value's first line.
        skip: Text ids that are labels, never values.

    Returns:
        The extra lines, top to bottom; empty when the value is one line.
    """
    if lab.field == "scale":
        if not _starts_split_scale(first.text):
            return []
    elif lab.field != "title":
        return []
    out: list[Text] = []
    prev = first
    for _ in range(_MAX_VALUE_LINES - 1):
        step = max(prev.height, 6.0) * 2.2
        below = [
            t
            for t in ctx.texts
            if t.i not in skip
            and t.i != prev.i
            and t not in out
            and 0 < t.bbox[1] - prev.bbox[1] <= step
            and _same_column(lab, first, t)
            and (lab.field == "scale" or 0.6 <= t.size / max(first.size, 0.1) <= 1.6)
            and (lab.field == "scale" or not _is_other_field_value(t))
        ]
        if not below:
            break
        nxt = min(below, key=lambda t: t.bbox[1])
        out.append(nxt)
        prev = nxt
        if lab.field == "scale":
            break  # "As" + "indicated": one more line at most
    return out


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
    if name == "scale":
        # A scale cell says "1:100", "1:100 @ A1", "NTS" or "As indicated".
        # A plot note like "Half Scale @ A3" is not a scale: leave the field
        # blank so the person is asked, rather than show a value that is wrong.
        if not (parse_scale(v) or is_not_to_scale(v)):
            return None, 0.0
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


def _number_from_merged_line(ctx: PageContext, group: list[Label], fields: dict[str, FieldValue]):
    """Fill a blank sheet number from a line where OCR merged it with a neighbour.

    OCR can read two cells as one line, "240815 DD-A2060" (project number and
    drawing number) or "DD-A2000 C" (drawing number and issue). The drawing
    number label then finds no value of its own. A token shaped like a sheet
    number, in a line near the "Drawing No" label, is taken at lower
    confidence; a token of the project number is never taken.
    """
    number = next((lab for lab in group if lab.field == "sheet_number"), None)
    current = fields.get("sheet_number")
    # A value with no digit ("I", a stray OCR mark) is not a drawing number;
    # look for a real one rather than keep it.
    if number is None or (current and current.value and any(c.isdigit() for c in current.value)):
        return
    project = fields.get("project")
    project_value = (project.value or "").upper() if project else ""
    lx0, ly0, lx1, ly1 = number.text.bbox
    best = None
    for t in ctx.texts:
        cx, cy = t.centre
        dy = cy - ly1
        if not (0 < dy < 60 and lx0 - 140 <= cx <= lx1 + 140):
            continue
        for token in t.upper.replace(",", " ").split():
            if token == project_value or not SHEET_NUMBER_RE.match(token):
                continue
            if PAPER_SIZE_RE.match(token):
                continue  # "Half Scale @ A3" names a paper size, not a drawing
            if not any(ch.isalpha() for ch in token) or not any(ch.isdigit() for ch in token):
                continue
            if best is None or dy < best[0]:
                best = (dy, token, t)
    if best is None:
        return
    _, token, t = best
    fields["sheet_number"] = FieldValue("sheet_number", token, t.bbox, 0.6, number.text.bbox)
    # "240815 DD-A2060" was read as the project; keep only the project's own token.
    if project and project.value and token in project.value.upper().split():
        rest = [w for w in project.value.split() if w.upper() != token]
        fields["project"] = FieldValue(
            "project", " ".join(rest) or None, project.bbox, project.confidence, project.label_bbox
        )


def _revision_from_number(ctx: PageContext, fields: dict[str, FieldValue], label_ids: set[int]):
    """Fill a blank revision from the letter OCR merged onto the drawing number.

    OCR can read neighbouring cells as one line, "DD-A2022 A", so the drawing
    number keeps "DD-A2022" and the revision cell looks empty. The trailing
    one- or two-character token is the revision, at lower confidence.
    """
    rev = fields.get("revision")
    number = fields.get("sheet_number")
    if rev is None or rev.value or number is None or not number.value:
        return
    for t in ctx.texts:
        if t.i in label_ids:
            continue
        tokens = t.upper.split()
        if (
            len(tokens) == 2
            and tokens[0] == number.value
            and re.match(r"^[A-Z0-9]{1,2}$", tokens[1])
        ):
            fields["revision"] = FieldValue("revision", tokens[1], rev.bbox, 0.6, rev.label_bbox)
            return


def read_title_block(ctx: PageContext) -> TitleBlock:
    """Find the title block and read its fields; mark its text as used.

    The best-placed group of at least two different labels that yields at
    least one value is the title block (a header row such as "DWG NO. |
    TITLE" in a drawing list yields none, so it is skipped). A wide title
    block can fall into two groups, e.g. "Drawing Title" well to the left of
    "Scale | Drawing No"; a field the main group lacks is then taken from a
    group just beside it.

    Args:
        ctx: The page.

    Returns:
        The title block. `bbox` is None and `fields` empty when no title
        block is found.
    """
    labels = [lab for t in ctx.texts if (lab := match_label(t))]
    clusters = _clusters(labels)
    groups = [g for g in clusters if len({lab.field for lab in g}) >= 2]
    ranked = sorted(groups, key=lambda g: -_score(g, ctx))
    for group in ranked:
        fields, boxes, used = _read_group(ctx, group)
        if not any(f.value for f in fields.values()):
            continue
        main = box_union([lab.text.bbox for lab in group])
        # Any group beside it may complete it, even a lone "Drawing Title".
        for other in clusters:
            if other is group:
                continue
            if not _beside(main, box_union([lab.text.bbox for lab in other]), ctx):
                continue
            more, more_boxes, more_used = _read_group(ctx, other)
            added = False
            for name, f in more.items():
                if f.value and not (name in fields and fields[name].value):
                    fields[name] = f
                    added = True
            if added:
                boxes += more_boxes
                used += more_used
        # Only now, once the group has qualified on values of its own, repair
        # what OCR merged. Run earlier, it would find "A-101" under a drawing
        # list's "DWG NO. | TITLE" header and take the list for a title block.
        _number_from_merged_line(ctx, group, fields)
        _revision_from_number(ctx, fields, {lab.text.i for lab in group})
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


def _beside(main: Box, other: Box, ctx: PageContext) -> bool:
    """Return whether another label group belongs to the same title block.

    It must overlap the main group's rows (a title block is one strip) and
    sit within a fifth of the page width of it, so a revision table at the
    far left of the sheet is not mistaken for part of the title block.
    """
    rows_overlap = other[1] <= main[3] + 80 and other[3] >= main[1] - 160
    gap = max(other[0] - main[2], main[0] - other[2], 0.0)
    return rows_overlap and gap <= ctx.width * 0.2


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
