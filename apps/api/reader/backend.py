"""The reader's view of a PDF: text items, paths, layers and tables per page.

Everything after this interface (design.md 4.1) is independent of the PDF
library. `pymupdf_backend.PyMuPdfBackend` is the first implementation; a test
can supply its own `ReaderDocument` built from plain data.

Coordinates are PDF points with the origin at the top-left of the page and y
pointing down. Boxes are (x0, y0, x1, y1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

Box = tuple[float, float, float, float]
Seg = tuple[float, float, float, float]  # x0, y0, x1, y1


@dataclass
class TextItem:
    """One line of text as the PDF draws it.

    Attributes:
        text: The characters, e.g. "W3" or "GENERAL NOTES".
        bbox: Box around the glyphs, in points.
        size: Font size in points.
        direction: Unit vector of the writing direction, e.g. (1, 0) for normal
            text and (0, -1) for text reading bottom to top.
        font: Font name, e.g. "Helvetica".
        layer: PDF layer (optional content group) name, or None.
    """

    text: str
    bbox: Box
    size: float
    direction: tuple[float, float] = (1.0, 0.0)
    font: str = ""
    layer: str | None = None


@dataclass
class PathItem:
    """One vector path: its straight segments plus what kind of shape it is.

    Curves are approximated by short chords in `segments`; `curve_count`
    says how many curve pieces the path had, so circles can be recognised.

    Attributes:
        segments: Straight pieces (x0, y0, x1, y1).
        bbox: Box around the path.
        layer: PDF layer name, or None.
        width: Stroke width in points.
        dashed: Whether the stroke has a dash pattern.
        filled: Whether the path is filled.
        closed: Whether the path is a closed shape (rectangle, polygon, circle).
        curve_count: Number of curve pieces in the original path.
        line_count: Number of straight pieces in the original path.
    """

    segments: list[Seg]
    bbox: Box
    layer: str | None = None
    width: float = 0.0
    dashed: bool = False
    filled: bool = False
    closed: bool = False
    curve_count: int = 0
    line_count: int = 0


@dataclass
class LayerInfo:
    """A PDF layer (optional content group)."""

    id: str
    name: str
    on: bool = True


@dataclass
class TableItem:
    """A table found by the PDF library (secondary path; see reader/schedules.py)."""

    bbox: Box
    cells: list[tuple[int, int, Box, str]] = field(default_factory=list)


class ReaderDocument(Protocol):
    """An opened PDF the pipeline can read page by page."""

    def page_count(self) -> int:
        """Return the number of pages."""
        ...

    def page_size(self, page: int) -> tuple[float, float]:
        """Return the page width and height in points."""
        ...

    def text_items(self, page: int) -> list[TextItem]:
        """Return the text lines of a page."""
        ...

    def paths(self, page: int) -> list[PathItem]:
        """Return the vector paths of a page."""
        ...

    def layers(self) -> list[LayerInfo]:
        """Return every layer defined in the document."""
        ...

    def tables(self, page: int) -> list[TableItem]:
        """Return tables the PDF library finds on a page (may be empty)."""
        ...

    def render_region(self, page: int, bbox: Box, dpi: int) -> bytes:
        """Return a PNG image of part of a page, for the image fallback."""
        ...

    def close(self) -> None:
        """Release the document."""
        ...


class ReaderBackend(Protocol):
    """Opens PDF bytes as a `ReaderDocument`."""

    def open(self, pdf_bytes: bytes) -> ReaderDocument:
        """Open a PDF.

        Raises:
            ValueError: If the bytes are not a PDF that can be opened.
        """
        ...
