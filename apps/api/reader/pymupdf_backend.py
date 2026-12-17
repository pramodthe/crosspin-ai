"""PyMuPDF implementation of the reader backend (design.md 4.1).

PyMuPDF is not safe to use from several threads at once, and FastAPI runs
ingest requests in a thread pool, so every call into the library holds one
process-wide lock. The geometry stages that follow run outside the lock.
"""

from __future__ import annotations

import threading
from dataclasses import replace

import pymupdf

from reader.backend import Box, LayerInfo, PathItem, Seg, TableItem, TextItem

_LOCK = threading.RLock()


def _bezier_chords(p0, p1, p2, p3, pieces: int = 4) -> list[Seg]:
    pts = []
    for i in range(pieces + 1):
        t = i / pieces
        u = 1 - t
        x = u**3 * p0.x + 3 * u * u * t * p1.x + 3 * u * t * t * p2.x + t**3 * p3.x
        y = u**3 * p0.y + 3 * u * u * t * p1.y + 3 * u * t * t * p2.y + t**3 * p3.y
        pts.append((x, y))
    return [(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:], strict=False)]


def _rect(m: pymupdf.Matrix, box: Box) -> Box:
    """Return a box moved into the displayed page's space by a rotation matrix."""
    r = pymupdf.Rect(*box) * m
    return (float(r.x0), float(r.y0), float(r.x1), float(r.y1))


def _point(m: pymupdf.Matrix, x: float, y: float) -> tuple[float, float]:
    """Return a point moved into the displayed page's space by a rotation matrix."""
    return (float(x * m.a + y * m.c + m.e), float(x * m.b + y * m.d + m.f))


def _direction(m: pymupdf.Matrix, dx: float, dy: float) -> tuple[float, float]:
    """Return a writing direction turned by a rotation matrix."""
    return (round(dx * m.a + dy * m.c, 4), round(dx * m.b + dy * m.d, 4))


def _seg(m: pymupdf.Matrix, s: Seg) -> Seg:
    """Return a segment moved into the displayed page's space by a rotation matrix."""
    ax, ay = _point(m, s[0], s[1])
    bx, by = _point(m, s[2], s[3])
    return (ax, ay, bx, by)


class PyMuPdfDocument:
    """A PDF opened with PyMuPDF, read page by page."""

    def __init__(self, doc: pymupdf.Document):
        self._doc = doc

    def page_count(self) -> int:
        """Return the number of pages."""
        with _LOCK:
            return self._doc.page_count

    def page_size(self, page: int) -> tuple[float, float]:
        """Return the page width and height in points."""
        with _LOCK:
            rect = self._doc[page].rect
            return float(rect.width), float(rect.height)

    def text_items(self, page: int) -> list[TextItem]:
        """Return the text lines of a page with size, direction and layer.

        A page with a /Rotate entry is shown turned: its boxes and writing
        directions are turned the same way, into the page's displayed space
        (the space `page_size` and `render_region` use).
        """
        with _LOCK:
            p = self._doc[page]
            m = p.rotation_matrix if p.rotation else None
            layer_at: dict[tuple[float, float], str] = {}
            for span in p.get_texttrace():
                layer = span.get("layer") or ""
                chars = span.get("chars") or ()
                if layer and chars:
                    ox, oy = chars[0][2]
                    layer_at[(round(ox, 1), round(oy, 1))] = layer
            data = p.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
        items: list[TextItem] = []
        for block in data.get("blocks", []):
            for line in block.get("lines", []):
                spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
                if not spans:
                    continue
                text = "".join(s["text"] for s in line["spans"]).strip()
                x0 = min(s["bbox"][0] for s in spans)
                y0 = min(s["bbox"][1] for s in spans)
                x1 = max(s["bbox"][2] for s in spans)
                y1 = max(s["bbox"][3] for s in spans)
                ox, oy = spans[0]["origin"]
                layer = layer_at.get((round(ox, 1), round(oy, 1)))
                dx, dy = line.get("dir", (1.0, 0.0))
                items.append(
                    TextItem(
                        text=" ".join(text.split()),
                        bbox=(x0, y0, x1, y1),
                        size=float(max(s["size"] for s in spans)),
                        direction=(round(float(dx), 4), round(float(dy), 4)),
                        font=spans[0].get("font", ""),
                        layer=layer,
                    )
                )
        if m is not None:
            items = [
                replace(item, bbox=_rect(m, item.bbox), direction=_direction(m, *item.direction))
                for item in items
            ]
        return items

    def paths(self, page: int) -> list[PathItem]:
        """Return the vector paths of a page, curves approximated by chords.

        On a page with a /Rotate entry, segments and boxes are turned into the
        displayed space, like `text_items`.
        """
        with _LOCK:
            p = self._doc[page]
            m = p.rotation_matrix if p.rotation else None
            drawings = p.get_drawings()
        out: list[PathItem] = []
        for d in drawings:
            segs: list[Seg] = []
            curves = lines = 0
            closed = bool(d.get("closePath"))
            for item in d.get("items", []):
                kind = item[0]
                if kind == "l":
                    a, b = item[1], item[2]
                    segs.append((a.x, a.y, b.x, b.y))
                    lines += 1
                elif kind == "re":
                    r = item[1]
                    segs += [
                        (r.x0, r.y0, r.x1, r.y0),
                        (r.x1, r.y0, r.x1, r.y1),
                        (r.x1, r.y1, r.x0, r.y1),
                        (r.x0, r.y1, r.x0, r.y0),
                    ]
                    lines += 4
                    closed = True
                elif kind == "qu":
                    q = item[1]
                    pts = [q.ul, q.ur, q.lr, q.ll, q.ul]
                    segs += [(a.x, a.y, b.x, b.y) for a, b in zip(pts, pts[1:], strict=False)]
                    lines += 4
                    closed = True
                elif kind == "c":
                    segs += _bezier_chords(item[1], item[2], item[3], item[4])
                    curves += 1
            if not segs:
                continue
            if not closed and len(segs) >= 3:
                sx, sy, ex, ey = segs[0][0], segs[0][1], segs[-1][2], segs[-1][3]
                closed = abs(sx - ex) < 0.01 and abs(sy - ey) < 0.01
            rect = d.get("rect")
            bbox: Box = (
                (rect.x0, rect.y0, rect.x1, rect.y1)
                if rect is not None
                else (
                    min(min(s[0], s[2]) for s in segs),
                    min(min(s[1], s[3]) for s in segs),
                    max(max(s[0], s[2]) for s in segs),
                    max(max(s[1], s[3]) for s in segs),
                )
            )
            dashes = (d.get("dashes") or "").replace(" ", "")
            if m is not None:
                segs = [_seg(m, sg) for sg in segs]
                bbox = _rect(m, bbox)
            out.append(
                PathItem(
                    segments=segs,
                    bbox=bbox,
                    layer=d.get("layer") or None,
                    width=float(d.get("width") or 0.0),
                    dashed=dashes not in ("", "[]0"),
                    filled=d.get("type") in ("f", "fs"),
                    closed=closed,
                    curve_count=curves,
                    line_count=lines,
                )
            )
        return out

    def layers(self) -> list[LayerInfo]:
        """Return every optional content group in the document."""
        with _LOCK:
            ocgs = self._doc.get_ocgs() or {}
        return [
            LayerInfo(id=str(xref), name=v.get("name", ""), on=bool(v.get("on", True)))
            for xref, v in sorted(ocgs.items())
        ]

    def tables(self, page: int) -> list[TableItem]:
        """Return tables PyMuPDF's own finder sees (often none on CAD exports)."""
        with _LOCK:
            p = self._doc[page]
            m = p.rotation_matrix if p.rotation else None
            try:
                found = p.find_tables()
            except Exception:  # noqa: BLE001 - the secondary path must never break ingest
                return []
            out = []
            for t in found.tables:
                cells = []
                rows = t.extract()
                for r, row in enumerate(t.rows):
                    for c, cell in enumerate(row.cells):
                        if cell is None:
                            continue
                        text = rows[r][c] if r < len(rows) and c < len(rows[r]) else ""
                        box = _rect(m, tuple(cell)) if m is not None else tuple(cell)
                        cells.append((r, c, box, text or ""))
                bbox = _rect(m, tuple(t.bbox)) if m is not None else tuple(t.bbox)
                out.append(TableItem(bbox=bbox, cells=cells))
            return out

    def render_region(self, page: int, bbox: Box, dpi: int) -> bytes:
        """Return a PNG image of a region of a page."""
        with _LOCK:
            pix = self._doc[page].get_pixmap(clip=pymupdf.Rect(*bbox), dpi=dpi)
            return pix.tobytes("png")

    def close(self) -> None:
        """Close the document."""
        with _LOCK:
            self._doc.close()


class PyMuPdfBackend:
    """Opens PDFs with PyMuPDF."""

    def open(self, pdf_bytes: bytes) -> PyMuPdfDocument:
        """Open PDF bytes.

        Raises:
            ValueError: If the bytes are not a PDF or cannot be opened.
        """
        if not pdf_bytes.lstrip()[:5].startswith(b"%PDF"):
            raise ValueError("This file is not a PDF.")
        with _LOCK:
            try:
                doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            except Exception as exc:  # noqa: BLE001
                raise ValueError("This PDF could not be opened; it may be damaged.") from exc
            if doc.needs_pass:
                doc.close()
                raise ValueError(
                    "This PDF is password protected; remove the password and upload it again."
                )
            if doc.page_count == 0:
                doc.close()
                raise ValueError("This PDF has no pages.")
        return PyMuPdfDocument(doc)
