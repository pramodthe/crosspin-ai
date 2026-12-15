"""Read company documents into pages of numbered lines, and spreadsheets into tables.

One entry point, `read_document(data, file_name)`, picks a reader by the file's
extension:

    .pdf          PyMuPDF text, one page per PDF page, with the page size in
                  points. A drawing-like page (little text) also gets its
                  title block fields (read with the drawing reader) and a
                  small PNG thumbnail. Review markups with text are counted
                  (`markup_count`); `company.markups` reads them.
    .docx         python-docx: paragraphs and tables in document order, one
                  page; a table row becomes "Header: value; Header: value".
    .txt .md      one page, one line per non-blank line.
    .csv          stdlib `csv`, one page.
    .xlsx         openpyxl (read-only, values only), one page per worksheet.

For spreadsheets the header row is the first row with at least two text cells;
each later row becomes one line, "Header: value; Header: value" (empty cells
left out), and is kept as a list of cell values in `tables`, so line n of a
worksheet's page is row n of its table.

Limits (`docs/company-knowledge.md` section 3): 50 MB per file, 400 pages
(worksheets count as pages), 20 000 rows per workbook and 20 000 lines per
text file. Past a page, row or line limit the reader stops there and says so
(`ReadResult.truncated` and `notes`). A text, Markdown or CSV file over 50 MB
is read up to 50 MB; a PDF, Word or Excel file over 50 MB cannot be read in
part and is refused.

Document text is never logged (R21.6).
"""

from __future__ import annotations

import csv
import io
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path

from company.ingest import UnsupportedDocument, normalise

log = logging.getLogger("drc.company.readers")

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_PAGES = 400
MAX_ROWS = 20_000
MAX_TEXT_LINES = 20_000
MAX_LINE_CHARS = 1_000  # a longer line (a huge cell, a run-on paragraph) is cut here
MAX_COLUMNS = 60
SPARSE_PAGE_LINES = 12  # a PDF page with fewer lines than this is treated as drawing-like
MAX_THUMBNAILS = 40
THUMBNAIL_WIDTH_PX = 360

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".text"}
SPREADSHEET_SUFFIXES = {".csv", ".xlsx"}
SUPPORTED_SUFFIXES = {".pdf", ".docx", *TEXT_SUFFIXES, *SPREADSHEET_SUFFIXES}
SUPPORTED_TEXT = "PDF, Word (.docx), text (.txt), Markdown (.md), CSV (.csv) or Excel (.xlsx)"


@dataclass
class ReadResult:
    """What a reader got out of one file.

    Attributes:
        pages: `CompanyDocument.text_pages`: [{"page": 1, "lines": [...]}, ...];
            a worksheet's page also has "title" (the sheet name); a
            drawing-like PDF page may have "title_block" ({"sheet_number":
            "A-101", ...}) and "thumbnail" (a blob URL of a PNG).
        tables: Spreadsheets: [{"sheet", "page", "headers", "rows"}, ...].
        page_count: Pages (or worksheets) read.
        row_count: Spreadsheet rows read; 0 for other files.
        truncated: True when a limit stopped the reader early.
        notes: What was left out, in plain words, e.g. "Read the first 400
            of 512 pages."
        markup_count: PDFs only: review markups that carry text (comments,
            callouts, notes), counted to tell a marked-up set from a letter.
    """

    pages: list[dict]
    tables: list[dict] = field(default_factory=list)
    page_count: int = 0
    row_count: int = 0
    truncated: bool = False
    notes: list[str] = field(default_factory=list)
    markup_count: int = 0


def suffix_of(file_name: str) -> str:
    """Return a file name's extension in lower case, e.g. ".xlsx"; "" if none."""
    return Path(file_name or "").suffix.lower()


def read_document(data: bytes, file_name: str, *, thumbnails: bool = True) -> ReadResult:
    """Read a company document's text, keeping page and line numbers.

    Args:
        data: The file's bytes.
        file_name: The original name; its extension picks the reader, e.g.
            "preferred-windows.xlsx".
        thumbnails: Store a PNG thumbnail of drawing-like PDF pages (in the
            file store); False skips it, e.g. in tests.

    Returns:
        The pages (numbered from 1, blank lines dropped), tables for a
        spreadsheet, the counts, and whether a limit cut it short.

    Raises:
        UnsupportedDocument: If the extension is not supported, the file
            cannot be opened, or a PDF, Word or Excel file is over 50 MB.
    """
    suffix = suffix_of(file_name)
    if suffix not in SUPPORTED_SUFFIXES:
        raise UnsupportedDocument(
            f"{file_name}: company documents must be {SUPPORTED_TEXT}"
            + (" (save an .xls workbook as .xlsx)" if suffix == ".xls" else "")
        )
    notes: list[str] = []
    truncated = False
    if len(data) > MAX_FILE_BYTES:
        if suffix in TEXT_SUFFIXES or suffix == ".csv":
            data = data[:MAX_FILE_BYTES]
            truncated = True
            notes.append("Read the first 50 MB of the file.")
        else:
            raise UnsupportedDocument(
                f"{file_name} is larger than 50 MB, the most a company document can be. "
                "Split it and upload the parts."
            )
    if suffix == ".pdf":
        result = _read_pdf(data, file_name, thumbnails)
    elif suffix == ".docx":
        result = _read_docx(data)
    elif suffix == ".csv":
        result = _read_csv(data, file_name)
    elif suffix == ".xlsx":
        result = _read_xlsx(data)
    else:
        result = _read_text(data)
    result.truncated = result.truncated or truncated
    result.notes = notes + result.notes
    return result


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------


def _cut(line: str) -> str:
    return line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS].rstrip()


def _lines(text: str) -> list[str]:
    return [_cut(line.rstrip()) for line in text.replace("\r\n", "\n").split("\n") if line.strip()]


def _read_text(data: bytes) -> ReadResult:
    lines = _lines(_decode(data))
    result = ReadResult(pages=[], page_count=1)
    if len(lines) > MAX_TEXT_LINES:
        result.notes.append(f"Read the first {MAX_TEXT_LINES:,} of {len(lines):,} lines.")
        result.truncated = True
        lines = lines[:MAX_TEXT_LINES]
    result.pages = [{"page": 1, "lines": lines}]
    return result


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def _read_pdf(data: bytes, file_name: str, thumbnails: bool) -> ReadResult:
    import pymupdf

    # PyMuPDF is not thread-safe; the drawing reader holds this lock too.
    from reader.pymupdf_backend import _LOCK as PYMUPDF_LOCK

    with PYMUPDF_LOCK:
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:  # noqa: BLE001 - PyMuPDF raises several types
            raise UnsupportedDocument("the PDF could not be opened") from exc
        if doc.needs_pass:
            doc.close()
            raise UnsupportedDocument(
                "the PDF is password protected; remove the password and upload it again"
            )
        total = doc.page_count
    result = ReadResult(pages=[])
    stem = Path(file_name).stem or "page"
    made = 0
    try:
        for index in range(min(total, MAX_PAGES)):
            with PYMUPDF_LOCK:
                page = doc[index]
                lines = _lines(page.get_text("text"))
                size = [round(page.rect.width, 2), round(page.rect.height, 2)]
                result.markup_count += _markups_with_text(page)
            entry: dict = {"page": index + 1, "lines": lines, "size": size}
            if len(lines) < SPARSE_PAGE_LINES:
                fields = _title_block(doc, index)
                if fields:
                    entry["title_block"] = fields
                if thumbnails and made < MAX_THUMBNAILS:
                    blob = _thumbnail(doc, index, f"{stem}-p{index + 1}.png")
                    if blob:
                        entry["thumbnail"] = blob
                        made += 1
            result.pages.append(entry)
    finally:
        with PYMUPDF_LOCK:
            doc.close()
    result.page_count = len(result.pages)
    if total > MAX_PAGES:
        result.truncated = True
        result.notes.append(f"Read the first {MAX_PAGES} of {total} pages.")
    return result


_NOT_MARKUPS = {"Popup", "Link", "Widget"}


def _markups_with_text(page) -> int:  # noqa: ANN001
    # Review markups (comments, callouts, notes...) on a page that carry text.
    count = 0
    for annot in page.annots():
        if annot.type[1] not in _NOT_MARKUPS and (annot.info.get("content") or "").strip():
            count += 1
    return count


def title_block_fields(doc, index: int) -> dict:  # noqa: ANN001
    """Read one PDF page's title block with the drawing reader's stage.

    The caller holds the PyMuPDF lock if the document is shared between
    threads. A page without a title block, or one the reader cannot read,
    gives an empty dict; this never raises.

    Args:
        doc: An open `pymupdf.Document`.
        index: The page, from 0.

    Returns:
        The fields that have a value, e.g. {"sheet_number": "A-101", "title":
        "GROUND FLOOR PLAN", "project": "3 RIDGE LANE", "revision": "A"}.
    """
    return _title_block(doc, index)


def _title_block(doc, index: int) -> dict:  # noqa: ANN001
    # The drawing reader's title block stage, on one page: {"sheet_number": ...}.
    try:
        from reader.page import build_context
        from reader.pymupdf_backend import PyMuPdfDocument
        from reader.titleblock import read_title_block

        reader_doc = PyMuPdfDocument(doc)
        width, height = reader_doc.page_size(index)
        ctx = build_context(
            reader_doc.text_items(index), reader_doc.paths(index), width, height, None
        )
        block = read_title_block(ctx)
    except Exception as exc:  # noqa: BLE001 - a title block is a bonus, never a failure
        log.debug("title block not read page=%s error=%s", index + 1, type(exc).__name__)
        return {}
    return {name: fv.value for name, fv in block.fields.items() if fv.value}


def _thumbnail(doc, index: int, name: str) -> str | None:  # noqa: ANN001
    import pymupdf

    import storage
    from reader.pymupdf_backend import _LOCK as PYMUPDF_LOCK

    try:
        with PYMUPDF_LOCK:
            page = doc[index]
            zoom = THUMBNAIL_WIDTH_PX / max(page.rect.width, 1.0)
            png = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")
        return storage.save_bytes(png, name)
    except Exception as exc:  # noqa: BLE001 - a thumbnail is a bonus, never a failure
        log.debug("thumbnail not made page=%s error=%s", index + 1, type(exc).__name__)
        return None


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------


def _read_docx(data: bytes) -> ReadResult:
    import docx
    from docx.table import Table

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - python-docx raises several types
        raise UnsupportedDocument("the Word file could not be opened") from exc
    lines: list[str] = []
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            rows = [[cell.text for cell in row.cells] for row in block.rows]
            headers, body = _split_header(rows)
            lines += [line for line in (_render_row(headers, r) for r in body) if line]
        elif block.text.strip():
            lines += _lines(block.text)
    return ReadResult(pages=[{"page": 1, "lines": lines}], page_count=1)


# ---------------------------------------------------------------------------
# Spreadsheets
# ---------------------------------------------------------------------------


def cell_text(value: object) -> str:
    """Return one spreadsheet cell as text: "" when empty, 1200 not 1200.0.

    Args:
        value: The cell's value, e.g. 1200.0, "Awning", a datetime or None.

    Returns:
        The text with spacing collapsed; dates as "2025-03-12".
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else f"{value:g}"
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time(0) else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return normalise(str(value))


def _is_text_cell(text: str) -> bool:
    return bool(text) and not re.fullmatch(r"[-+]?[\d.,%\s]+", text)


def _split_header(rows: list[list]) -> tuple[list[str], list[list[str]]]:
    # Header = the first row with >= 2 text cells; rows above it are dropped.
    cleaned = [[cell_text(v) for v in row[:MAX_COLUMNS]] for row in rows]
    for i, row in enumerate(cleaned):
        if sum(1 for c in row if _is_text_cell(c)) >= 2:
            headers = [h or f"Column {n}" for n, h in enumerate(row, start=1)]
            return headers, [r for r in cleaned[i + 1 :] if any(r)]
    width = max((len(r) for r in cleaned), default=0)
    return [f"Column {n}" for n in range(1, width + 1)], [r for r in cleaned if any(r)]


def _render_row(headers: list[str], row: list[str]) -> str:
    parts = []
    for n, value in enumerate(row):
        if value:
            name = headers[n] if n < len(headers) else f"Column {n + 1}"
            parts.append(f"{name}: {value}")
    return _cut("; ".join(parts))


def _table_page(page_no: int, title: str, rows: list[list], budget: int) -> tuple[dict, dict, int]:
    headers, body = _split_header(rows)
    body = body[:budget]
    lines, kept = [], []
    for row in body:
        line = _render_row(headers, row)
        if line:
            lines.append(line)
            kept.append(row)
    page = {"page": page_no, "title": title, "lines": lines}
    table = {"sheet": title, "page": page_no, "headers": headers, "rows": kept}
    return page, table, len(kept)


HEADER_SEARCH_ROWS = 30  # a header row further down than this is not looked for


def _collect(rows, budget: int) -> tuple[list[list], bool]:  # noqa: ANN001
    # Raw rows up to the header row, then at most `budget` non-empty rows.
    # Returns (rows, whether more rows were left unread).
    out: list[list] = []
    looking, data = True, 0
    for row in rows:
        values = list(row)[:MAX_COLUMNS]
        if looking:
            out.append(values)
            texts = [cell_text(v) for v in values]
            if sum(1 for t in texts if _is_text_cell(t)) >= 2 or len(out) >= HEADER_SEARCH_ROWS:
                looking = False
                data = 0 if sum(1 for t in texts if _is_text_cell(t)) >= 2 else len(out)
            continue
        if not any(cell_text(v) for v in values):
            continue
        if data >= budget:
            return out, True
        out.append(values)
        data += 1
    return out, False


def _delimiter(text: str) -> str:
    # The candidate found on most of the first lines (a title line has none).
    lines = [line for line in text.splitlines()[:30] if line.strip()]
    best, best_count = ",", 0
    for candidate in (",", ";", "\t", "|"):
        count = sum(1 for line in lines if candidate in line)
        if count > best_count:
            best, best_count = candidate, count
    return best


def _read_csv(data: bytes, file_name: str) -> ReadResult:
    text = _decode(data)
    rows, more = _collect(csv.reader(io.StringIO(text), delimiter=_delimiter(text)), MAX_ROWS)
    page, table, count = _table_page(1, Path(file_name).stem, rows, MAX_ROWS)
    result = ReadResult(pages=[page], tables=[table], page_count=1, row_count=count)
    if more:
        result.truncated = True
        result.notes.append(f"Read the first {MAX_ROWS:,} rows.")
    return result


def _read_xlsx(data: bytes) -> ReadResult:
    import openpyxl

    try:
        workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - openpyxl and zipfile raise several types
        raise UnsupportedDocument("the Excel file could not be opened") from exc
    result = ReadResult(pages=[])
    budget = MAX_ROWS
    try:
        sheets = list(workbook.worksheets)
        for n, sheet in enumerate(sheets[:MAX_PAGES], start=1):
            rows, more = _collect(sheet.iter_rows(values_only=True), budget)
            page, table, count = _table_page(n, sheet.title, rows, budget)
            budget -= count
            result.pages.append(page)
            result.tables.append(table)
            result.row_count += count
            if more or (budget <= 0 and n < len(sheets)):
                result.truncated = True
                result.notes.append(f"Read the first {MAX_ROWS:,} rows of the workbook.")
                break
        if len(sheets) > MAX_PAGES and not result.truncated:
            result.truncated = True
            result.notes.append(f"Read the first {MAX_PAGES} of {len(sheets)} worksheets.")
    finally:
        workbook.close()
    result.page_count = len(result.pages)
    return result


# ---------------------------------------------------------------------------
# What kind of document is it?
# ---------------------------------------------------------------------------

_NAME_KINDS = (
    ("past_review", r"review|mark[-_ ]?up|redline|rfi|comments|response"),
    ("past_project", r"defect|lesson|past[-_ ]?project|project[-_ ]notes|close[-_ ]?out|ncr"),
    ("requirements", r"requirement"),
    ("details", r"detail"),
    ("specification", r"spec"),
    ("standard", r"checklist|standard|\bqa\b|qa[-_ ]|policy|procedure|guideline|manual|\bas\d"),
)
_SHALL_RE = re.compile(r"\b(?:shall|must|is to be|are to be|required)\b", re.IGNORECASE)
_ITEM_RE = re.compile(r"\b(?:RFI|defect|NCR)\b", re.IGNORECASE)


def guess_kind(
    file_name: str,
    pages: list[dict] | None = None,
    *,
    tables: list[dict] | None = None,
    markup_count: int = 0,
) -> str:
    """Guess what kind of company document a file is, from its name and contents.

    A PDF with review markups that carry text is a past review whatever its
    name; a spreadsheet is a past review when a column is named like
    Comment, Query or RFI (a comment register), otherwise "spreadsheet".

    Args:
        file_name: e.g. "office-qa-checklist.md".
        pages: The text, when already read; None guesses from the name only.
        tables: A spreadsheet's tables, when already read.
        markup_count: A PDF's markups with text (`ReadResult.markup_count`).

    Returns:
        One of `index.models.COMPANY_DOCUMENT_KINDS`; "other" when nothing fits.
    """
    from company.groups import tables_look_like_register

    if suffix_of(file_name) in SPREADSHEET_SUFFIXES:
        return "past_review" if tables_look_like_register(tables) else "spreadsheet"
    if markup_count > 0:
        return "past_review"
    name = Path(file_name).stem.lower()
    for kind, pattern in _NAME_KINDS:
        if re.search(pattern, name):
            return kind
    if pages:
        lines = [line for page in pages[:20] for line in page.get("lines", [])]
        if sum(1 for line in lines if _ITEM_RE.search(line)) >= 2:
            return "past_review"
        if sum(1 for line in lines if _SHALL_RE.search(line)) >= 3:
            return "standard"
        if any(re.search(r"\bspecification\b", line, re.IGNORECASE) for line in lines[:30]):
            return "specification"
    return "other"
