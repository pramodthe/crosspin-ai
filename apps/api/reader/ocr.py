"""Recover text from a page that has no text layer, using OCR on this machine.

A scanned or flattened export (Bluebeam "Stapler", a raster plot, text exploded
to outlines) has no text items at all, so the reader finds nothing. Rendering
the page and running Tesseract over the image recovers lines of text with their
positions, which is enough for the title block, tags and schedules to be read by
the usual stages.

Nothing leaves the machine: Tesseract is a local binary, called through its CLI
with the rendered PNG on stdin, so no Python OCR dependency is needed. OCR is
slower and less exact than a real text layer, so a page read this way carries a
warning and its values should be checked against the sheet.
"""

from __future__ import annotations

import csv
import io
import logging
import shutil
import statistics
import subprocess

from reader.backend import Box, ReaderDocument, TextItem

log = logging.getLogger("drc.ocr")

DEFAULT_DPI = 200
"""Resolution for the OCR render. A1 sheets carry small title block text."""
REGION_DPI = 400
"""Resolution for a second, sharper pass over one region such as the title block."""
MIN_CONFIDENCE = 40.0
"""Tesseract word confidence below this is dropped as noise."""
OCR_TIMEOUT_S = 180
"""One page can take a while at 200 dpi; do not hang the ingest forever."""


def available() -> bool:
    """Return whether the Tesseract binary is installed and on PATH."""
    return shutil.which("tesseract") is not None


def text_items(doc: ReaderDocument, page: int, dpi: int = DEFAULT_DPI) -> list[TextItem]:
    """OCR one page into lines of text, positioned in page points.

    Args:
        doc: The opened document.
        page: 0-based page index.
        dpi: Render resolution, e.g. 200. Higher reads smaller text, slower.

    Returns:
        Lines of text in reading order, empty when Tesseract is not installed,
        fails, or finds nothing on the page.
    """
    if not available():
        return []
    width, height = doc.page_size(page)
    return _ocr(doc, page, (0.0, 0.0, width, height), dpi)


def region_text_items(
    doc: ReaderDocument, page: int, box: Box, dpi: int = REGION_DPI
) -> list[TextItem]:
    """OCR one region of a page, sharper than the page pass, in page points.

    Used for the title block, whose small cells the page-wide pass can miss.

    Args:
        doc: The opened document.
        page: 0-based page index.
        box: The region in page points, e.g. the title block's box.
        dpi: Render resolution, e.g. 400.

    Returns:
        Lines of text inside the region, positioned on the page; empty when
        Tesseract is not installed, fails, or finds nothing.
    """
    if not available():
        return []
    return _ocr(doc, page, box, dpi)


def _ocr(doc: ReaderDocument, page: int, box: Box, dpi: int) -> list[TextItem]:
    """Render a region, run Tesseract on it and return lines in page points."""
    png = doc.render_region(page, box, dpi)
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["tesseract", "stdin", "stdout", "--psm", "11", "tsv"],
            input=png,
            capture_output=True,
            timeout=OCR_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("ocr failed page=%s dpi=%s error=%s", page, dpi, type(exc).__name__)
        return []
    if proc.returncode != 0:
        log.warning("ocr exit=%s page=%s", proc.returncode, page)
        return []
    items = lines_from_tsv(proc.stdout.decode("utf-8", "replace"), dpi, origin=box[:2])
    log.info("ocr page=%s dpi=%s lines=%s", page, dpi, len(items))
    return items


def lines_from_tsv(
    tsv: str, dpi: int, origin: tuple[float, float] = (0.0, 0.0)
) -> list[TextItem]:
    """Turn Tesseract's TSV output into text lines in page points.

    Words on the same Tesseract line are joined, so a label such as "DWG NO"
    arrives as one item, which is what the title block reader looks for.

    Args:
        tsv: The raw TSV text Tesseract printed.
        dpi: The resolution the page was rendered at, for pixel to point
            conversion.
        origin: Page position of the rendered region's top-left corner, in
            points; (0, 0) for a whole page.

    Returns:
        One item per line, in the order Tesseract found them. Empty when no
        word passed the confidence filter.
    """
    scale = 72.0 / dpi
    rows = csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE)
    groups: dict[tuple[int, int, int], list[dict]] = {}
    order: list[tuple[int, int, int]] = []
    for row in rows:
        if row.get("level") != "5":
            continue
        word = (row.get("text") or "").strip()
        if not word:
            continue
        try:
            conf = float(row["conf"])
        except (KeyError, TypeError, ValueError):
            continue
        if conf < MIN_CONFIDENCE:
            continue
        key = (int(row["block_num"]), int(row["par_num"]), int(row["line_num"]))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)

    items: list[TextItem] = []
    for key in order:
        words = groups[key]
        text = " ".join((w["text"] or "").strip() for w in words).strip()
        if not any(ch.isalnum() for ch in text):
            continue
        lefts = [int(w["left"]) for w in words]
        tops = [int(w["top"]) for w in words]
        rights = [int(w["left"]) + int(w["width"]) for w in words]
        bottoms = [int(w["top"]) + int(w["height"]) for w in words]
        heights = [int(w["height"]) * scale for w in words]
        ox, oy = origin
        bbox = (
            round(ox + min(lefts) * scale, 2),
            round(oy + min(tops) * scale, 2),
            round(ox + max(rights) * scale, 2),
            round(oy + max(bottoms) * scale, 2),
        )
        # OCR boxes wrap the glyphs, so their height is close to cap height.
        size = round(statistics.median(heights) / 0.72, 2)
        items.append(TextItem(text=text, bbox=bbox, size=size, font="ocr"))
    return items
