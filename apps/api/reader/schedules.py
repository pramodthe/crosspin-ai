"""Schedule stage: ruled tables found from their lines, rows keyed by mark.

PyMuPDF's `find_tables` finds no table in schedules drawn as separate lines,
which is how CAD exports them (spec review M7), so this stage finds ruled
tables itself:

1. Find a header cell whose text means "mark" (MARK, NO., REF, ...).
2. Take the ruled lines above and below it; the line below sets the table's
   width. Every full-width horizontal line that continues the table (joined
   by vertical lines at both edges) is a row boundary.
3. In each row band, the vertical lines crossing it split it into cells.
4. Header texts map to standard attribute names (synonym map below); each
   row below the header becomes a `schedule_row` keyed by its mark.

A table titled DRAWING LIST / SHEET LIST (or with sheet numbers as marks and
a TITLE column) becomes `sheet_list_entry` elements instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from reader.backend import Box, TableItem
from reader.page import ElementDraft, PageContext, Text
from reader.tags import tag_kind
from reader.titleblock import SHEET_NUMBER_RE

HEADER_SYNONYMS: dict[str, list[str]] = {
    "mark": [
        "MARK",
        "NO",
        "NUMBER",
        "REF",
        "ID",
        "TAG",
        "CODE",
        "ITEM",
        "MARK NO",
        "TYPE MARK",
        "WINDOW NO",
        "DOOR NO",
        "LINTEL NO",
        "BEAM NO",
        "COLUMN NO",
        "WINDOW MARK",
        "DOOR MARK",
        "DWG NO",
        "DRAWING NO",
        "DRAWING NUMBER",
        "SHEET NO",
        "SHEET NUMBER",
        "SHEET",
    ],
    "width_mm": ["WIDTH", "W", "WD", "WIDE", "WIDTH MM", "OVERALL WIDTH", "FRAME WIDTH"],
    "height_mm": ["HEIGHT", "H", "HT", "HIGH", "HEIGHT MM", "OVERALL HEIGHT", "FRAME HEIGHT"],
    "type": ["TYPE", "WINDOW TYPE", "DOOR TYPE", "STYLE", "OPERATION"],
    "size": ["SIZE", "SECTION", "MEMBER", "MEMBER SIZE", "PROFILE", "LINTEL SIZE"],
    "span_mm": ["SPAN", "SPAN MM", "LENGTH", "LINTEL LENGTH", "OVERALL LENGTH"],
    "opening_width_mm": ["OPENING", "OPENING WIDTH", "CLEAR OPENING", "OPENING MM"],
    "location": ["LOCATION", "LOC", "POSITION", "OVER", "LOCATED", "SUPPORTS"],
    "title": ["TITLE", "DRAWING TITLE", "SHEET TITLE"],
    "description": ["DESCRIPTION", "DESC"],
    "revision": ["REV", "REVISION"],
    "sill_height_mm": ["SILL", "SILL HEIGHT", "SILL HT"],
    "head_height_mm": ["HEAD", "HEAD HEIGHT", "HEAD HT"],
    "remarks": ["REMARKS", "NOTES", "COMMENTS", "NOTE"],
    "quantity": ["QTY", "QUANTITY", "NO OFF"],
}
_SYNONYM_LOOKUP = {s: name for name, syns in HEADER_SYNONYMS.items() for s in syns}
_SCHEDULE_KINDS = [
    ("WINDOW", "window"),
    ("DOOR", "door"),
    ("LINTEL", "lintel"),
    ("BEAM", "beam"),
    ("COLUMN", "column"),
    ("FOOTING", "footing"),
]
_SHEET_LIST_TITLE = re.compile(
    r"DRAWING\s+(LIST|REGISTER|SCHEDULE|INDEX)|SHEET\s+(LIST|INDEX)|LIST\s+OF\s+DRAWINGS"
)
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def normalise_header(text: str) -> str:
    """Return header text in a form for the synonym map, e.g. "Width (mm)" -> "WIDTH MM"."""
    s = text.upper().replace("(", " ").replace(")", " ").replace(".", " ").replace(":", " ")
    s = s.replace("_", " ").replace("/", " ")
    return " ".join(s.split())


def merged_header_split(text: str) -> tuple[str, str] | None:
    """Return (left, right) when a header line joins two known headers, e.g. "MARKSIZE".

    Args:
        text: One header text as read, e.g. "MARKITEM".

    Returns:
        ("MARK", "SIZE") for "MARKSIZE"; None when the text is not two known
        headers printed so close that the reader joined them.
    """
    n = normalise_header(text)
    for i in range(2, len(n)):
        left, right = n[:i].strip(), n[i:].strip()
        if left in _SYNONYM_LOOKUP and right in _SYNONYM_LOOKUP:
            return left, right
    return None


def canonical_header(text: str) -> tuple[str, bool]:
    """Return (attribute name, known) for a header text.

    Known headers map through the synonym map, e.g. "NO." -> ("mark", True)
    and "W" -> ("width_mm", True). Unknown headers become a lower-case name,
    e.g. "FRAME COLOUR" -> ("frame_colour", False).
    """
    n = normalise_header(text)
    if n in _SYNONYM_LOOKUP:
        return _SYNONYM_LOOKUP[n], True
    if n.endswith(" MM") and n[:-3] in _SYNONYM_LOOKUP:
        return _SYNONYM_LOOKUP[n[:-3]], True
    # Two headers printed so close that the reader joined them into one line,
    # e.g. "MARK" and "ITEM" as "MARKITEM": the left one names the column.
    split = merged_header_split(text)
    if split is not None:
        return _SYNONYM_LOOKUP[split[0]], True
    slug = re.sub(r"[^a-z0-9]+", "_", n.lower()).strip("_")
    return slug or "column", False


def parse_mm(text: str | None) -> float | int | None:
    """Return the first number in a cell as millimetres, e.g. "1,200 mm" -> 1200; None if none."""
    if not text:
        return None
    m = _NUMBER.search(text)
    if not m:
        return None
    v = float(m.group(0).replace(",", ""))
    return int(v) if v.is_integer() else v


@dataclass
class Band:
    """One row band of a ruled table and its cells (x0, x1, texts)."""

    top: float
    bottom: float
    cells: list[tuple[float, float, list[Text]]] = field(default_factory=list)

    def text_in(self, x0: float, x1: float) -> str:
        """Return the text of the cells overlapping [x0, x1], joined."""
        parts = []
        for c0, c1, texts in self.cells:
            overlap = min(c1, x1) - max(c0, x0)
            if overlap > 0.5 * min(c1 - c0, x1 - x0):
                parts += [
                    t.text for t in sorted(texts, key=lambda t: (round(t.bbox[1]), t.bbox[0]))
                ]
        return " ".join(parts).strip()


@dataclass
class Schedule:
    """A schedule (or sheet list) found on the page."""

    bbox: Box
    name: str
    kind: str | None
    columns: list[str]
    headers: list[str]
    elements: list[ElementDraft]
    is_sheet_list: bool = False


def _lines_covering(lines, value: float, lo: float, hi: float):
    return [ln for ln in lines if ln[1] - 1.5 <= value <= ln[2] + 1.5 and lo <= ln[0] <= hi]


def _table_for_header(ctx: PageContext, t: Text) -> tuple[float, float, list[Band], int] | None:
    cx, cy = t.centre
    above = _lines_covering(ctx.hlines, cx, t.bbox[1] - 45, t.bbox[1] + 1)
    below = _lines_covering(ctx.hlines, cx, t.bbox[3] - 1, t.bbox[3] + 45)
    if not above or not below:
        return None
    top_line = max(above, key=lambda h: h[0])
    bottom_line = min(below, key=lambda h: h[0])
    x0, x1 = bottom_line[1], bottom_line[2]
    if x1 - x0 < 30:
        return None
    width = x1 - x0
    full = sorted(
        {
            round(h[0], 1)
            for h in ctx.hlines
            if min(h[2], x1) - max(h[1], x0) >= 0.9 * width and h[2] - h[1] <= width * 1.15 + 4
        }
    )

    def edges_span(y_a: float, y_b: float) -> bool:
        left = any(
            abs(v[0] - x0) <= 2 and v[1] <= y_a + 1.5 and v[2] >= y_b - 1.5 for v in ctx.vlines
        )
        right = any(
            abs(v[0] - x1) <= 2 and v[1] <= y_a + 1.5 and v[2] >= y_b - 1.5 for v in ctx.vlines
        )
        return left and right

    header_top, header_bottom = top_line[0], bottom_line[0]
    head_h = header_bottom - header_top
    ys = [header_top, header_bottom]
    # downwards
    later = [y for y in full if y > header_bottom + 0.5]
    for y in later:
        if y - ys[-1] > max(4 * head_h, 60) or not edges_span(ys[-1], y):
            break
        ys.append(y)
    # upwards (title rows inside the table)
    earlier = [y for y in reversed(full) if y < header_top - 0.5]
    for y in earlier:
        if ys[0] - y > max(3 * head_h, 50) or not edges_span(y, ys[0]):
            break
        ys.insert(0, y)
    header_index = ys.index(header_top)
    bands: list[Band] = []
    for y_a, y_b in zip(ys, ys[1:], strict=False):
        xs = sorted(
            {
                round(v[0], 1)
                for v in ctx.vlines
                if x0 - 2 <= v[0] <= x1 + 2 and v[1] <= y_a + 1.5 and v[2] >= y_b - 1.5
            }
        )
        if not xs or xs[0] > x0 + 2:
            xs = [x0] + xs
        if xs[-1] < x1 - 2:
            xs = xs + [x1]
        merged = [xs[0]]
        for x in xs[1:]:
            if x - merged[-1] > 2:
                merged.append(x)
        bands.append(Band(y_a, y_b, [(a, b, []) for a, b in zip(merged, merged[1:], strict=False)]))
    for txt in ctx.texts:
        if txt.used is not None:
            continue
        tx, ty = txt.centre
        if not (x0 <= tx <= x1 and ys[0] <= ty <= ys[-1]):
            continue
        for band in bands:
            if band.top <= ty <= band.bottom:
                for c0, c1, texts in band.cells:
                    if c0 <= tx <= c1:
                        texts.append(txt)
                        break
                break
    return x0, x1, bands, header_index


def _text_table_for_header(
    ctx: PageContext, t: Text
) -> tuple[float, float, list[Band], int] | None:
    """Build row bands for a text-aligned table: header labels over, rows lined up in columns.

    CAD schedules are often drawn without rules between rows: a header row
    with a rule under it, and rows of text lined up under the labels. The
    rule under the header gives the table's extent; the labels' positions
    give the column edges (the midpoint between two labels); rows are the
    lines of text below the rule, down to the table's bottom rule or a wide
    gap. Values may sit a little left or right of their label (centred in a
    column), so a text belongs to the column whose edges hold its centre.
    """
    rules = sorted(
        (
            h
            for h in ctx.hlines
            if t.bbox[3] - 1 <= h[0] <= t.bbox[3] + 30
            and h[1] <= t.bbox[0] + 2
            and h[2] >= t.bbox[2] - 2
        ),
        key=lambda h: h[0],
    )
    if not rules:
        return None
    rule_y, x0, x1 = rules[0][0], rules[0][1], rules[0][2]
    if x1 - x0 < 30:
        return None
    header = sorted(
        (
            x
            for x in ctx.texts
            if x.used is None
            and x.horizontal
            and x0 - 2 <= x.bbox[0]
            and x.bbox[2] <= x1 + 2
            and abs(x.centre[1] - t.centre[1]) <= max(x.size, t.size) * 0.7
        ),
        key=lambda x: x.bbox[0],
    )
    if len(header) < 2 or t.i not in {x.i for x in header}:
        return None
    # A header line may hold two labels printed so close that the reader joined
    # them ("MARKSIZE"): split it into two columns, at the width of its halves.
    pieces: list[tuple[float, float, str, Text]] = []
    for x in header:
        split = merged_header_split(x.text)
        if split is None:
            pieces.append((x.bbox[0], x.bbox[2], x.text, x))
            continue
        left, right = split
        xm = x.bbox[0] + (x.bbox[2] - x.bbox[0]) * len(left) / (len(left) + len(right))
        gap = 0.3 * x.size
        pieces.append((x.bbox[0], xm, left, x))
        pieces.append((xm + gap, x.bbox[2], right, x))
    # Column edges sit between one header's right edge and the next one's left
    # edge: a value is centred or left-aligned under its own header, so it
    # falls on its own side of that gap.
    edges = (
        [x0]
        + [(pieces[k][1] + pieces[k + 1][0]) / 2 for k in range(len(pieces) - 1)]
        + [x1]
    )

    def column(text: Text) -> int:
        for k in range(len(edges) - 1):
            if edges[k] <= text.centre[0] < edges[k + 1]:
                return k
        return len(edges) - 2

    bottoms = sorted(
        h[0]
        for h in ctx.hlines
        if h[0] > rule_y + 1
        and h[1] <= x0 + 2
        and h[2] >= x1 - 2
        and h[2] - h[1] <= (x1 - x0) * 1.15 + 4
    )
    bottom_rule = bottoms[0] if bottoms else None
    below = sorted(
        (
            x
            for x in ctx.texts
            if x.used is None
            and x.horizontal
            and x.bbox[0] >= x0 - 2
            and x.centre[0] <= x1
            and x.centre[1] > rule_y + 0.5
            and (bottom_rule is None or x.centre[1] < bottom_rule - 1)
        ),
        key=lambda x: (x.centre[1], x.bbox[0]),
    )
    rows: list[list[Text]] = []
    for x in below:
        if rows and abs(x.centre[1] - rows[-1][0].centre[1]) <= max(x.size, rows[-1][0].size) * 0.6:
            rows[-1].append(x)
        else:
            rows.append([x])
    kept: list[list[Text]] = []
    pitch: float | None = None
    for row in rows:
        y = row[0].centre[1]
        if kept:
            gap = y - kept[-1][0].centre[1]
            if pitch is None:
                pitch = gap
            if gap > max(2.5 * pitch, 24):
                break
        elif y - rule_y > 40:
            return None
        kept.append(row)
    if not kept:
        return None

    head_top = min(t.bbox[1] for t in header) - 2
    bands: list[Band] = []
    head_cells: list[tuple[float, float, list[Text]]] = [
        (edges[k], edges[k + 1], []) for k in range(len(edges) - 1)
    ]
    for start, end, raw, x in pieces:
        piece = replace(x, text=raw, bbox=(start, x.bbox[1], end, x.bbox[3]))
        head_cells[column(piece)][2].append(piece)
    bands.append(Band(head_top, rule_y, head_cells))
    for row in kept:
        cells: list[tuple[float, float, list[Text]]] = [
            (edges[k], edges[k + 1], []) for k in range(len(edges) - 1)
        ]
        for x in row:
            cells[column(x)][2].append(x)
        bands.append(Band(min(x.bbox[1] for x in row) - 1, max(x.bbox[3] for x in row) + 1, cells))
    return x0, x1, bands, 0


_NOT_TAG_SCHEDULES = (
    "FINISH",
    "MATERIAL",
    "EQUIPMENT",
    "FIXTURE",
    "ROOM",
    "ABBREVIATION",
    "LEGEND",
    "SYMBOL",
)


def _kind_from(name: str, marks: list[str]) -> str | None:
    up = name.upper()
    for word, kind in _SCHEDULE_KINDS:
        if word in up:
            return kind
    # A finishes, equipment or room schedule is not a tag schedule, whatever
    # its marks happen to start with (F-00 is a finish code, not a footing).
    if any(w in up for w in _NOT_TAG_SCHEDULES):
        return None
    kinds = [tag_kind(m) for m in marks if tag_kind(m)]
    if kinds and kinds.count(max(set(kinds), key=kinds.count)) >= 0.6 * len(marks):
        return max(set(kinds), key=kinds.count)
    return None


def _title_above(ctx: PageContext, x0: float, x1: float, top: float) -> Text | None:
    best = None
    for t in ctx.texts:
        if t.used is not None or not t.horizontal:
            continue
        gap = top - t.bbox[3]
        if -1 <= gap <= 30 and t.bbox[2] > x0 - 5 and t.bbox[0] < x1 + 5:
            if best is None or gap < best[0]:
                best = (gap, t)
    return best[1] if best else None


def _build(
    ctx: PageContext, x0: float, x1: float, bands: list[Band], header_index: int
) -> Schedule | None:
    header = bands[header_index]
    columns: list[tuple[float, float, str, str]] = []  # x0, x1, name, raw header
    known = 0
    for c0, c1, texts in header.cells:
        raw = " ".join(
            t.text for t in sorted(texts, key=lambda t: (round(t.bbox[1]), t.bbox[0]))
        ).strip()
        if not raw:
            continue
        name, is_known = canonical_header(raw)
        known += is_known
        # Two columns can map to the same name (MARK and ITEM both mean mark):
        # the first keeps it, the next gets a numbered name so neither is lost.
        if any(c[2] == name for c in columns):
            n = 2
            while any(c[2] == f"{name}_{n}" for c in columns):
                n += 1
            name = f"{name}_{n}"
        columns.append((c0, c1, name, raw))
    names = [c[2] for c in columns]
    if "mark" not in names or len(columns) < 2 or known < 2:
        return None
    title_parts = [b.text_in(x0, x1) for b in bands[:header_index]]
    title = " ".join(p for p in title_parts if p).strip()
    title_text = None
    if not title:
        title_text = _title_above(ctx, x0, x1, bands[0].top)
        title = title_text.text if title_text else ""
    rows: list[tuple[Band, dict[str, str]]] = []
    for band in bands[header_index + 1 :]:
        values = {name: band.text_in(c0, c1) for c0, c1, name, _ in columns}
        if not any(values.values()):
            continue
        rows.append((band, values))
    marks = [v.get("mark", "") for _, v in rows if v.get("mark")]
    is_sheet_list = bool(_SHEET_LIST_TITLE.search(title.upper())) or (
        "title" in names
        and marks
        and sum(bool(SHEET_NUMBER_RE.match(m.upper())) for m in marks) >= 0.6 * len(marks)
        and not any(tag_kind(m) and len(m) <= 4 for m in marks)
    )
    kind = None if is_sheet_list else _kind_from(title, marks)
    bbox: Box = (x0, bands[0].top, x1, bands[-1].bottom)
    if title_text is not None:
        bbox = (
            min(x0, title_text.bbox[0]),
            title_text.bbox[1],
            max(x1, title_text.bbox[2]),
            bbox[3],
        )
        title_text.used = "schedule"
    elements: list[ElementDraft] = []
    if not is_sheet_list:
        elements.append(
            ElementDraft(
                type="schedule",
                bbox=bbox,
                tag=None,
                tag_kind=kind,
                text=title or None,
                attributes={
                    "schedule_kind": kind,
                    "name": title or None,
                    "columns": names,
                    "headers": [c[3] for c in columns],
                    "row_count": len(rows),
                },
                confidence=0.9 if title else 0.75,
            )
        )
    for idx, (band, values) in enumerate(rows):
        mark = values.get("mark") or None
        row_box: Box = (x0, band.top, x1, band.bottom)
        cells = {raw: values[name] for _, _, name, raw in columns}
        if is_sheet_list:
            if not mark:
                continue
            elements.append(
                ElementDraft(
                    type="sheet_list_entry",
                    bbox=row_box,
                    text=" ".join(v for v in values.values() if v),
                    attributes={
                        "sheet_number": mark.upper(),
                        "title": values.get("title") or values.get("description") or None,
                        "cells": cells,
                    },
                    confidence=0.85,
                )
            )
            continue
        if not mark:
            continue
        attrs: dict = {"mark": mark}
        for name, value in values.items():
            if name == "mark":
                continue
            attrs[name] = parse_mm(value) if name.endswith("_mm") else (value or None)
        attrs.update(
            {
                "schedule_kind": kind,
                "schedule_name": title or None,
                "row_index": idx,
                "cells": cells,
            }
        )
        elements.append(
            ElementDraft(
                type="schedule_row",
                bbox=row_box,
                tag=mark,
                tag_kind=kind or tag_kind(mark),
                text=" | ".join(values[c[2]] for c in columns),
                attributes=attrs,
                confidence=0.9,
            )
        )
    return Schedule(bbox, title, kind, names, [c[3] for c in columns], elements, is_sheet_list)


def find_schedules(ctx: PageContext) -> list[Schedule]:
    """Find ruled schedules and sheet lists; mark their text as used.

    Args:
        ctx: The page (after the title block stage, so its text is skipped).

    Returns:
        Schedules found, each with its `schedule` element (not for sheet
        lists) and one element per row. Empty when there are none.
    """
    found: list[Schedule] = []
    for t in list(ctx.texts):
        if t.used is not None or not t.horizontal:
            continue
        name, known = canonical_header(t.text)
        if name != "mark" or not known:
            continue
        if any(
            s.bbox[0] <= t.centre[0] <= s.bbox[2] and s.bbox[1] <= t.centre[1] <= s.bbox[3]
            for s in found
        ):
            continue
        table = _table_for_header(ctx, t)
        sched = _build(ctx, *table) if table is not None else None
        if sched is None:
            # No usable ruled table: the table may be text aligned under its header.
            table = _text_table_for_header(ctx, t)
            sched = _build(ctx, *table) if table is not None else None
        if sched is None:
            continue
        found.append(sched)
        for txt in ctx.texts:
            cx, cy = txt.centre
            if (
                txt.used is None
                and sched.bbox[0] <= cx <= sched.bbox[2]
                and sched.bbox[1] <= cy <= sched.bbox[3]
            ):
                txt.used = "schedule"
        ctx.excluded.append(sched.bbox)
    return found


def schedules_from_tables(ctx: PageContext, tables: list[TableItem]) -> list[Schedule]:
    """Turn tables found by the PDF library into schedules (secondary path).

    Used only when the ruled-table finder found nothing but the page has a
    "mark" header; tables whose first row has no mark column are ignored.
    """
    out: list[Schedule] = []
    for table in tables:
        by_row: dict[int, dict[int, str]] = {}
        boxes: dict[int, list[Box]] = {}
        for r, c, box, text in table.cells:
            by_row.setdefault(r, {})[c] = " ".join((text or "").split())
            boxes.setdefault(r, []).append(box)
        if not by_row:
            continue
        rows = [by_row[r] for r in sorted(by_row)]
        header = rows[0]
        columns = {c: canonical_header(h) for c, h in header.items() if h}
        if not any(name == "mark" for name, _ in columns.values()):
            continue
        elements: list[ElementDraft] = []
        marks = []
        for r_index, r in enumerate(sorted(by_row)[1:]):
            values = {columns[c][0]: v for c, v in by_row[r].items() if c in columns}
            mark = values.get("mark")
            if not mark:
                continue
            marks.append(mark)
            attrs: dict = {"mark": mark}
            for name, value in values.items():
                if name != "mark":
                    attrs[name] = parse_mm(value) if name.endswith("_mm") else (value or None)
            bx = boxes[r]
            row_box = (
                min(b[0] for b in bx),
                min(b[1] for b in bx),
                max(b[2] for b in bx),
                max(b[3] for b in bx),
            )
            attrs.update({"schedule_kind": None, "schedule_name": None, "row_index": r_index})
            elements.append(
                ElementDraft(
                    "schedule_row",
                    row_box,
                    tag=mark,
                    tag_kind=tag_kind(mark),
                    text=" | ".join(values.values()),
                    attributes=attrs,
                    confidence=0.7,
                )
            )
        kind = _kind_from("", marks)
        for e in elements:
            e.attributes["schedule_kind"] = kind
            e.tag_kind = kind or e.tag_kind
        names = [n for n, _ in columns.values()]
        elements.insert(
            0,
            ElementDraft(
                "schedule",
                table.bbox,
                tag_kind=kind,
                attributes={
                    "schedule_kind": kind,
                    "name": None,
                    "columns": names,
                    "headers": list(header.values()),
                    "row_count": len(elements),
                },
                confidence=0.6,
            ),
        )
        out.append(Schedule(table.bbox, "", kind, names, list(header.values()), elements))
        ctx.excluded.append(table.bbox)
        for txt in ctx.texts:
            cx, cy = txt.centre
            if (
                txt.used is None
                and table.bbox[0] <= cx <= table.bbox[2]
                and table.bbox[1] <= cy <= table.bbox[3]
            ):
                txt.used = "schedule"
    return out
