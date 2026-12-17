"""Read one PDF page into element drafts, without touching the database.

`read_page` runs the stages of design.md 4.2 in order and returns a
`PageReading`: the elements, the title block values, the scale, the layers,
the warnings and the snap segments. `reader.pipeline` stores the result; the
reader's golden tests call `read_page` directly.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from reader.backend import Box, ReaderDocument, TextItem
from reader.dimensions import find_dimensions, link_to_tags
from reader.geometry import box_union, seg_len
from reader.grids import find_gridlines, grid_elements
from reader.ocr import region_text_items as ocr_region_text_items
from reader.ocr import text_items as ocr_text_items
from reader.page import ElementDraft, PageContext, Text, build_context
from reader.references import find_references
from reader.scale import is_not_to_scale, not_drawn_to_scale, parse_scale
from reader.schedules import canonical_header, find_schedules, schedules_from_tables
from reader.tags import find_tags
from reader.titleblock import REQUIRED_FIELDS, FieldValue, TitleBlock, read_title_block

SCALE_MISMATCH_TOLERANCE = 0.02  # R3.4: 2 percent
MAX_SNAP_SEGMENTS = 60000
_VIEW_TITLE_SCALE = re.compile(r"^(?:SCALE\s*)?1\s*:\s*\d+(?:\s*@\s*A\d)?$")


@dataclass
class PageReading:
    """Everything the reader found on one page.

    Attributes:
        status: "ready" or "unsupported" (no text layer).
        width_pt: Page width in points.
        height_pt: Page height in points.
        elements: Element drafts in stage order.
        title: The title block (fields and box).
        scale_denominator: The sheet scale, e.g. 100; None when not set.
        scale_text: The scale as written, e.g. "1:100 @ A1" or "NTS".
        layers: Layer names used on the page, sorted.
        warnings: [{"code", "message", "bbox_pt"}] for the sheet.
        segments: Line segments for snapping, page points.
        dimension_links: (dimension index, tag index) pairs into `elements`.
    """

    status: str
    width_pt: float
    height_pt: float
    elements: list[ElementDraft] = field(default_factory=list)
    title: TitleBlock | None = None
    scale_denominator: float | None = None
    scale_text: str | None = None
    layers: list[str] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    segments: list[list[float]] = field(default_factory=list)
    dimension_links: list[tuple[int, int]] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        """Return the number of elements of each type."""
        out: dict[str, int] = {}
        for e in self.elements:
            out[e.type] = out.get(e.type, 0) + 1
        return out

    def of_type(self, kind: str) -> list[ElementDraft]:
        """Return the elements of one type."""
        return [e for e in self.elements if e.type == kind]


def _notes(ctx: PageContext) -> list[ElementDraft]:
    """Group the remaining text into notes: blocks of nearby lines, or single labels."""
    free = sorted(
        (t for t in ctx.free_texts() if not ctx.in_excluded(t.bbox)),
        key=lambda t: (round(t.bbox[1], 1), t.bbox[0]),
    )
    blocks: list[list[Text]] = []
    for t in free:
        placed = False
        for block in blocks:
            last = block[-1]
            if last.direction != t.direction:
                continue
            gap = t.bbox[1] - last.bbox[3]
            aligned = abs(t.bbox[0] - block[0].bbox[0]) <= 12 or abs(t.bbox[0] - last.bbox[0]) <= 12
            if t.horizontal and -0.5 <= gap <= max(last.size, t.size) * 1.1 and aligned:
                block.append(t)
                placed = True
                break
        if not placed:
            blocks.append([t])
    out = []
    for block in blocks:
        text = "\n".join(t.text for t in block)
        if len(text.strip()) < 2:
            continue
        heading = block[0].text if "NOTE" in block[0].upper else None
        kind = "notes" if heading or len(block) >= 3 else "label"
        out.append(
            ElementDraft(
                type="note",
                bbox=box_union([t.bbox for t in block]),
                text=text,
                attributes={
                    "text": text,
                    "kind": kind,
                    "heading": heading,
                    "line_count": len(block),
                },
                layer=block[0].layer,
                confidence=0.8 if kind == "notes" else 0.6,
            )
        )
        for t in block:
            t.used = "note"
    return out


_SCALE_STATEMENT = re.compile(r"^SCALE\s*[:=]?\s*(.+)$", re.IGNORECASE)


def _scale_statement(ctx: PageContext) -> tuple[str, Box] | None:
    r"""Return the text and box of a "SCALE: ..." line printed on the sheet, if any.

    Takes the first free text line that starts with SCALE and whose rest is a
    scale this reader understands, e.g. 'SCALE: 1/4" = 1\'-0"' or
    "SCALE: 1:100". "NOT TO SCALE" does not start with SCALE, so it is not one.
    """
    for t in ctx.texts:
        if t.used is not None or not t.horizontal:
            continue
        m = _SCALE_STATEMENT.match(t.text.strip())
        if not m:
            continue
        rest = m.group(1).strip()
        if parse_scale(rest) is not None:
            return rest, t.bbox
    return None


def _view_scale(ctx: PageContext) -> float | None:
    """Return the scale written in view titles when they all agree ("NORTH ELEVATION 1:100")."""
    scales = {
        parse_scale(t.text)
        for t in ctx.texts
        if t.used is None and _VIEW_TITLE_SCALE.match(t.upper) and parse_scale(t.text)
    }
    return scales.pop() if len(scales) == 1 else None


def _snap_segments(ctx: PageContext) -> list[list[float]]:
    seen = set()
    out = []
    order = sorted(range(len(ctx.segs)), key=lambda i: -seg_len(ctx.segs[i]))
    for i in order:
        s = ctx.segs[i]
        if seg_len(s) < 0.5:
            continue
        key = tuple(round(v, 1) for v in s)
        if key in seen or (key[2], key[3], key[0], key[1]) in seen:
            continue
        seen.add(key)
        out.append([round(v, 2) for v in s])
        if len(out) >= MAX_SNAP_SEGMENTS:
            break
    return out


def _drop_grid_labels_read_as_tags(reading: PageReading) -> None:
    """Remove tags that are a gridline's label on the same page ("D1" for grid "D-1").

    OCR reads a grid bubble's "D-1" as a door tag D1 when it cannot see the
    bubble is on a gridline; once the gridlines are known, such a tag is a
    grid label. Links from dimensions to removed tags are dropped with them.
    """
    labels = {_key(e.tag) for e in reading.elements if e.type == "gridline" and e.tag}
    if not labels:
        return
    keep = [
        i
        for i, e in enumerate(reading.elements)
        if not (e.type == "tag" and _key(e.tag) in labels)
    ]
    if len(keep) == len(reading.elements):
        return
    new_index = {old: new for new, old in enumerate(keep)}
    reading.elements = [reading.elements[i] for i in keep]
    reading.dimension_links = [
        (new_index[a], new_index[b])
        for a, b in reading.dimension_links
        if a in new_index and b in new_index
    ]


def _key(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def _has(title: TitleBlock, name: str) -> bool:
    """Return whether the title block has a value for a field."""
    f = title.fields.get(name)
    return bool(f and f.value)


def _pad(box: Box, width: float, height: float, margin: float = 40.0) -> Box:
    """Grow a box by a margin, kept on the page."""
    x0, y0, x1, y1 = box
    return (
        max(0.0, x0 - margin),
        max(0.0, y0 - margin),
        min(width, x1 + margin),
        min(height, y1 + margin),
    )


def _inside(inner: Box, outer: Box) -> bool:
    """Return whether a box's centre lies inside another box."""
    cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3]


TitleReader = Callable[
    [ReaderDocument, int, TitleBlock, list[TextItem], float, float],
    tuple[TitleBlock, list[dict]],
]
"""Reads a title block another way, e.g. `reader.vision.VisionTitleReader`."""

SheetReader = Callable[
    [ReaderDocument, int, list[TextItem], list, float, float, list[ElementDraft]],
    tuple[list[ElementDraft], list[dict]],
]
"""Reads the drawing another way, e.g. `reader.vision_sheet.VisionSheetReader`."""


def read_page(
    doc: ReaderDocument,
    page: int,
    discipline: str | None = None,
    title_reader: TitleReader | None = None,
    sheet_reader: SheetReader | None = None,
) -> PageReading:
    """Read one page of an opened PDF into elements.

    Args:
        doc: The opened document.
        page: 0-based page index.
        discipline: "architectural" or "structural"; chooses the tag letters
            (W/D or L/B/C/F). None looks for all of them.
        title_reader: A second reader for the title block of a page with no
            text layer, given the OCR reading and returning a better one with
            the warnings to show; None reads it by OCR only. Never used on a
            page with a text layer, whose title block is exact already.
        sheet_reader: A second reader for the drawing of a page with no text
            layer (gridlines, callouts, tags, drawing lists, schedules), given
            the OCR text, paths and what was found so far, returning more
            elements and the warnings to show; None reads it by OCR only.
            Never used on a page with a text layer.

    Returns:
        The page reading. Its status is "unsupported" when the page has no
        text and OCR recovers none either; then it has no elements. A page
        read by OCR carries an "ocr" warning. Each title field records where
        its value came from ("text", "ocr" or "vision").
    """
    width, height = doc.page_size(page)
    texts = doc.text_items(page)
    paths = doc.paths(page)
    ocr_used = False
    prefetched = None
    if not texts and sheet_reader is not None and hasattr(sheet_reader, "prefetch"):
        # The model reads the tiles while the page is OCR'd below.
        prefetched = sheet_reader.prefetch(doc, page, width, height)
    if not texts:
        # No text layer means nothing can be read natively, however many paths
        # the page has: a flattened or "stapled" export turns the letters into
        # outlines. Try OCR before giving up, so such a sheet is still read.
        texts = ocr_text_items(doc, page)
        ocr_used = bool(texts)
    if not texts:
        return PageReading(
            status="unsupported",
            width_pt=width,
            height_pt=height,
            warnings=[
                {
                    "code": "unsupported",
                    "message": "Not supported: no text layer. The page is scanned, or its text "
                    "was flattened to outlines. It is shown, but nothing on it can be checked.",
                    "bbox_pt": None,
                }
            ],
        )
    ctx = build_context(texts, paths, width, height, discipline)
    reading = PageReading(status="ready", width_pt=width, height_pt=height)
    reading.layers = sorted(
        {t.layer for t in texts if t.layer} | {p.layer for p in paths if p.layer}
    )

    # 4. title block
    title = read_title_block(ctx)
    if ocr_used and title.bbox is not None and not _has(title, "sheet_number"):
        # The page-wide OCR pass can miss the drawing number in a small cell.
        # Read just the title block again, sharper; keep that text only if it
        # finds the number, otherwise the first reading stands.
        box = _pad(title.bbox, width, height)
        sharp = ocr_region_text_items(doc, page, box)
        if sharp:
            sharper = [t for t in texts if not _inside(t.bbox, box)] + sharp
            retry_ctx = build_context(sharper, paths, width, height, discipline)
            retry = read_title_block(retry_ctx)
            if _has(retry, "sheet_number"):
                texts, ctx, title = sharper, retry_ctx, retry
    extra_warnings: list[dict] = []
    if ocr_used:
        for fv in title.fields.values():
            fv.source = "ocr"
        if title_reader is not None:
            title, extra_warnings = title_reader(doc, page, title, texts, width, height)
    reading.title = title
    for name, fv in title.fields.items():
        attributes = {
            "field": name,
            "value": fv.value,
            "missing": fv.value is None,
            "label_bbox_pt": [round(v, 2) for v in fv.label_bbox],
            "source": fv.source,
        }
        if fv.model:
            attributes["model"] = fv.model
        if fv.to_check:
            attributes["to_check"] = True
        reading.elements.append(
            ElementDraft(
                type="title_field",
                bbox=fv.bbox,
                text=fv.value,
                attributes=attributes,
                confidence=fv.confidence if fv.value else 0.5,
            )
        )

    # 5. scale and views
    scale_text = title.value("scale")
    scale = parse_scale(scale_text)
    if scale is None and not is_not_to_scale(scale_text):
        # A sheet may state its scale outside the title block, e.g. a
        # "SCALE: 1/4" = 1'-0"" line under the drawing. That is the sheet's
        # own scale, so it counts as the scale field of the title block.
        statement = _scale_statement(ctx)
        if statement is not None:
            scale_text, box = statement
            scale = parse_scale(scale_text)
            title.fields["scale"] = FieldValue(
                "scale", scale_text, box, 0.85, box, source="statement"
            )
            reading.elements.append(
                ElementDraft(
                    type="title_field",
                    bbox=box,
                    text=scale_text,
                    attributes={
                        "field": "scale",
                        "value": scale_text,
                        "missing": False,
                        "label_bbox_pt": [round(v, 2) for v in box],
                        "source": "statement",
                    },
                    confidence=0.85,
                )
            )
    if scale is None and not is_not_to_scale(scale_text):
        scale = _view_scale(ctx)
    reading.scale_denominator = scale
    reading.scale_text = scale_text

    # 6. gridlines
    gridlines = find_gridlines(ctx)
    reading.elements += grid_elements(gridlines)

    # 7. schedules (and sheet lists)
    schedules = find_schedules(ctx)
    if not schedules and any(canonical_header(t.text) == ("mark", True) for t in ctx.free_texts()):
        schedules = schedules_from_tables(ctx, doc.tables(page))
    for s in schedules:
        reading.elements += s.elements

    # 9. references (before tags and dimensions, so "5" over "A-301" is not a dimension)
    reading.elements += find_references(ctx)

    # 8. tags
    tags = find_tags(ctx)
    reading.elements += tags

    # 10. dimensions, and 13. links from dimensions to the tags they span
    dims = find_dimensions(ctx, scale)
    pairs = link_to_tags(dims, tags, scale)
    base = len(reading.elements)
    reading.elements += dims
    tag_pos = {id(t): k for k, t in enumerate(reading.elements)}
    reading.dimension_links = [(base + i, tag_pos[id(tags[j])]) for i, j in pairs]

    # 11. notes
    reading.elements += _notes(ctx)

    # 12. the drawing read another way, on a page with no text layer
    if ocr_used and sheet_reader is not None:
        if prefetched is not None:
            found, notes = sheet_reader(
                doc, page, texts, paths, width, height, reading.elements, prefetched=prefetched
            )
        else:
            found, notes = sheet_reader(doc, page, texts, paths, width, height, reading.elements)
        reading.elements += found
        extra_warnings += notes
        _drop_grid_labels_read_as_tags(reading)

    # 14. snap geometry
    reading.segments = _snap_segments(ctx)

    reading.warnings = sheet_warnings(
        reading,
        gridlines_found=bool(gridlines) or bool(reading.of_type("gridline")),
        schedules=schedules or reading.of_type("schedule"),
    )
    if ocr_used:
        reading.warnings.insert(
            0,
            {
                "code": "ocr",
                "message": "Read by OCR: this page has no text layer, so the words were "
                "recognised from the image. Check values against the sheet.",
                "bbox_pt": None,
            },
        )
        reading.warnings[1:1] = extra_warnings
    return reading


def scale_mismatches(reading: PageReading) -> list[ElementDraft]:
    """Return dimensions whose text differs from their measured length by more than 2 percent."""
    out = []
    for d in reading.of_type("dimension"):
        value = d.attributes.get("value_mm")
        measured = d.attributes.get("measured_mm")
        if value and measured and abs(measured - value) / value > SCALE_MISMATCH_TOLERANCE:
            out.append(d)
    return out


def sheet_warnings(reading: PageReading, gridlines_found: bool, schedules: list) -> list[dict]:
    """Return the sheet's warnings (contract 3.1): missing fields, scale, grid, schedules.

    `no_gridlines` is given only for sheets drawn at a scale (where overlay
    by grid would apply), and `no_schedules` only for sheets whose title
    says they hold a schedule.
    """
    warnings: list[dict] = []
    title = reading.title or TitleBlock(None)
    if title.bbox is None:
        warnings.append(
            {
                "code": "no_title_block",
                "bbox_pt": None,
                "message": (
                    "No title block found: sheet number, title, revision and scale must be "
                    "typed in."
                ),
            }
        )
    missing = [
        f
        for f in REQUIRED_FIELDS
        if not title.value(f) and not (f == "scale" and not_drawn_to_scale(title.value("title")))
    ]
    if missing:
        names = ", ".join(f.replace("_", " ") for f in missing)
        warnings.append(
            {
                "code": "needs_confirmation",
                "bbox_pt": list(title.bbox) if title.bbox else None,
                "message": f"Title block field not found: {names}. Please type the value.",
            }
        )
    if reading.scale_denominator is None:
        said = reading.scale_text
        why = f'The scale is "{said}"' if said else "No scale was found"
        warnings.append(
            {
                "code": "scale_not_set",
                "bbox_pt": None,
                "message": (
                    f"{why}, so this sheet has no true size. Measuring is off until you "
                    "calibrate or type a scale."
                ),
            }
        )
    else:
        bad = scale_mismatches(reading)
        if bad:
            d = bad[0]
            warnings.append(
                {
                    "code": "scale_mismatch",
                    "bbox_pt": list(d.bbox),
                    "message": (
                        f"{len(bad)} dimension(s) disagree with the measured length by more "
                        f"than 2 percent (e.g. {d.attributes['value_mm']} written, "
                        f"{d.attributes['measured_mm']:.0f} mm measured at "
                        f"1:{reading.scale_denominator:g}). The scale may be wrong."
                    ),
                }
            )
        if not gridlines_found:
            warnings.append(
                {
                    "code": "no_gridlines",
                    "bbox_pt": None,
                    "message": (
                        "No gridlines found: overlay by grid needs two picked point pairs on "
                        "this sheet."
                    ),
                }
            )
    title_text = (title.value("title") or "").upper()
    if "SCHEDULE" in title_text and not schedules:
        warnings.append(
            {
                "code": "no_schedules",
                "bbox_pt": None,
                "message": (
                    "The title mentions a schedule but no ruled table was found; schedule "
                    "checks are off for this sheet."
                ),
            }
        )
    return warnings


def bbox_of(elements: list[ElementDraft]) -> Box | None:
    """Return the box around some elements, or None when there are none."""
    return box_union([e.bbox for e in elements])
