"""Read an RFI or comment register (Excel, CSV): one comment per row.

The spreadsheet is already read into tables (`company.readers`:
`CompanyDocument.tables`, each with its headers and rows). `read_register()`
maps the columns by their header names and turns each row with a comment
into a `CommentDraft` (`markup_kind="register_row"`):

    number    No., #, Item, Ref, ID, RFI No., Comment No.
    date      Date, Date raised, Raised (not "Raised by")
    response  Response, Reply, Answer, Resolution, Action
    status    Status, Open/Closed
    reviewer  From, Raised by, Reviewer, Author, By, Originator, Issued by
    role      Role, Discipline
    sheet     Sheet, Drawing, Dwg, Drg (cleaned to a sheet number, e.g. "A-101")
    project   Project, Job, Site, Address
    text      Comment, Query, Issue, Remark, Description, Question, RFI, Request

Only worksheets that look like a comment register (`company.groups`) are
read; when none does (a file uploaded as a past review with unusual
headers), the column with the longest text is taken as the comment.

Limits: one comment per row (a row with an empty comment is skipped); merged
cells and comments split across rows are not joined. Text is never logged.
"""

from __future__ import annotations

import re
from pathlib import Path

from company.groups import is_comment_register
from company.ingest import normalise
from company.review_text import (
    CommentDraft,
    clean_sheet_number,
    element_tags,
    parse_date,
    reviewer_role,
    sheet_numbers,
)

# Field -> header pattern, tried in this order; each column is used once.
_COLUMNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        (
            "number",
            r"^\s*(?:no\.?|#|item(?:\s*no\.?)?|ref\.?|id|number|(?:rfi|comment|query)\s*(?:no\.?|#|number))\s*$",
        ),  # noqa: E501
        ("date", r"\bdate\b|^\s*raised\s*$|\braised\s+on\b"),
        ("response", r"\b(?:response|reply|answer|resolution|action(?:\s+taken)?)\b"),
        ("status", r"\bstatus\b|open\s*/\s*closed"),
        ("reviewer", r"\b(?:from|raised\s+by|reviewer|author|by|originator|issued\s+by)\b"),
        ("role", r"\b(?:role|discipline)\b"),
        ("sheet", r"\b(?:sheet|drawing|dwg|drg)s?\b"),
        ("project", r"\b(?:project|job|site|address)\b"),
        (
            "text",
            r"\b(?:comments?|query|queries|issues?|remarks?|description|question|rfi|request|observations?)\b",
        ),  # noqa: E501
    )
)


def map_columns(headers: list[str]) -> dict[str, int]:
    """Map a register's columns to the fields of a comment, by header name.

    Args:
        headers: e.g. ["No.", "Project", "Sheet", "From", "Comment",
            "Response", "Status", "Date"].

    Returns:
        Field name -> column index, e.g. {"number": 0, "project": 1, "sheet":
        2, "reviewer": 3, "text": 4, ...}. Fields with no column are left out.
    """
    found: dict[str, int] = {}
    used: set[int] = set()
    for name, pattern in _COLUMNS:
        for i, header in enumerate(headers):
            if i not in used and pattern.search(str(header or "")):
                found[name] = i
                used.add(i)
                break
    return found


def read_register(tables: list[dict], file_name: str) -> list[CommentDraft]:
    """Read every row of an RFI or comment register as a comment.

    Args:
        tables: `CompanyDocument.tables`: [{"sheet", "page", "headers",
            "rows"}, ...] with every cell as text.
        file_name: e.g. "rfi-register-past-jobs.xlsx"; helps tell the role
            when a row names no reviewer.

    Returns:
        One draft per row with a comment, worksheet by worksheet, in row
        order. Empty if no worksheet has a comment column with text.
    """
    registers = [t for t in tables if is_comment_register(list(t.get("headers") or []))]
    drafts: list[CommentDraft] = []
    for table in registers or tables:
        headers = [str(h or "") for h in table.get("headers") or []]
        rows = [list(r) for r in table.get("rows") or []]
        columns = map_columns(headers)
        if "text" not in columns:
            longest = _longest_column(rows, set(columns.values()))
            if longest is None:
                continue
            columns["text"] = longest
        for n, row in enumerate(rows, start=1):
            draft = _row(row, columns, int(table.get("page", 1)), n, file_name)
            if draft is not None:
                drafts.append(draft)
    return drafts


def _cell(row: list, columns: dict[str, int], name: str) -> str:
    i = columns.get(name)
    if i is None or i >= len(row):
        return ""
    return normalise(str(row[i] or ""))


def _row(
    row: list, columns: dict[str, int], page: int, n: int, file_name: str
) -> CommentDraft | None:
    text = _cell(row, columns, "text")
    if len(text) < 3:
        return None
    reviewer = _cell(row, columns, "reviewer")
    role_cell = _cell(row, columns, "role")
    sheet = _cell(row, columns, "sheet")
    mentioned = sheet_numbers(text)
    tags = element_tags(text)
    return CommentDraft(
        text=text,
        markup_kind="register_row",
        reviewer=reviewer or "Unknown reviewer",
        reviewer_role=reviewer_role(role_cell, reviewer, Path(file_name).stem),
        page=page,
        number=_cell(row, columns, "number") or str(n),
        sheet_number=clean_sheet_number(sheet) if sheet else (mentioned[0] if mentioned else None),
        project_name=_cell(row, columns, "project") or None,
        target_text=tags[0] if tags else None,
        response=_cell(row, columns, "response") or None,
        status_in_source=_cell(row, columns, "status") or None,
        commented_at=parse_date(_cell(row, columns, "date")),
    )


def _longest_column(rows: list[list], skip: set[int]) -> int | None:
    width = max((len(r) for r in rows), default=0)
    best: tuple[float, int] | None = None
    for i in range(width):
        if i in skip:
            continue
        lengths = [len(str(r[i] or "")) for r in rows if i < len(r)]
        average = sum(lengths) / max(len(lengths), 1)
        if average >= 10 and (best is None or average > best[0]):
            best = (average, i)
    return best[1] if best else None
