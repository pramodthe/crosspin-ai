"""Text extraction from company documents, keeping page and line numbers (R16.1).

`extract_pages()` returns the `CompanyDocument.text_pages` shape,
[{"page": 1, "lines": ["...", ...]}, ...], for every file type
`company.readers` supports (PDF, Word, text, Markdown, CSV, Excel); use
`company.readers.read_document()` for the tables, counts and limits too.
Text is never logged (R21.6).

`find_quote()` searches the extracted text for a passage word for word,
ignoring differences in spacing and line breaks (R16.3).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


class UnsupportedDocument(ValueError):
    """The file type cannot be read as a company document; the message says why."""


def extract_pages(data: bytes, file_name: str) -> list[dict]:
    """Extract a document's text as pages of lines.

    Args:
        data: The file's bytes.
        file_name: The original name; its extension picks the reader, e.g. "qa.md".

    Returns:
        [{"page": 1, "lines": ["1. Every sheet shall ...", ...]}, ...], pages
        numbered from 1, blank lines dropped. Empty lines list for an empty
        page. No thumbnails are made.

    Raises:
        UnsupportedDocument: If the extension is not supported or the file
            cannot be opened.
    """
    from company.readers import read_document  # it imports this module

    return read_document(data, file_name, thumbnails=False).pages


def normalise(text: str) -> str:
    """Return text with runs of whitespace collapsed to one space and trimmed."""
    return re.sub(r"\s+", " ", text or "").strip()


@dataclass
class QuoteLocation:
    """Where a quote was found.

    Attributes:
        page: Page number from 1.
        line: Line number on that page from 1, where the quote starts.
    """

    page: int
    line: int


def find_quote(pages: list[dict], quote: str) -> QuoteLocation | None:
    """Find a passage in the extracted text, word for word.

    Spacing and line breaks may differ; every word and character otherwise
    must match exactly (case included). A quote may run across lines of one page.

    Args:
        pages: `CompanyDocument.text_pages`.
        quote: The passage, e.g. "Every sheet shall show the drawing date".

    Returns:
        The page and line where it starts, or None when it is not in the text.
    """
    target = normalise(quote)
    if not target:
        return None
    for page in pages:
        lines = page.get("lines", [])
        joined = ""
        starts: list[int] = []
        for line in lines:
            starts.append(len(joined))
            joined += normalise(line) + " "
        pos = joined.find(target)
        if pos >= 0:
            line_no = max(i for i, s in enumerate(starts) if s <= pos) + 1 if starts else 1
            return QuoteLocation(page=int(page.get("page", 1)), line=line_no)
    return None
