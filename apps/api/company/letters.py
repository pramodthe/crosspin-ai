"""Read a review letter (PDF, Word, text): one comment per numbered or bulleted item.

A certifier's request for further information, an engineer's review letter
or a builder's query list usually numbers its points. `read_letter()` takes
the document's lines (`CompanyDocument.text_pages`) and returns one
`CommentDraft` per item (`markup_kind="letter_item"`):

    - An item starts with "1." / "1)" / "(1)" / "a)" / a bullet, or with a
      label such as "RFI 12:" or "Item 3 -". The lines that follow it join
      it until the next item, a heading, the sign-off, or a new sentence
      after a line that ended one.
    - The sender is read from the sign-off block ("Yours faithfully" and the
      lines under it: name, position, company) or else the letterhead (the
      first lines of page 1); the reviewer is the company when one is named,
      else the person. Their role comes from those lines, then the file
      name, then the letter's text.
    - The project comes from a "Project:", "Site:", "Property:", "Address:"
      or "Re:" line; the date from the first date near the top.
    - Each item's sheet number is the first sheet it names (e.g. "A-101"),
      and its target the first element tag it names (e.g. "W4").

Limits: unnumbered paragraphs are not read as comments, and a letter with
several senders is read as from the first. Letter text is never logged.
"""

from __future__ import annotations

import re
from pathlib import Path

from company.ingest import normalise
from company.review_text import (
    CommentDraft,
    element_tags,
    leading_number,
    parse_date,
    reviewer_role,
    sheet_numbers,
)

_ITEM_RE = re.compile(
    r"^\s*(?:\(?\d{1,3}[.)]\s|\(\d{1,3}\)\s|\(?[a-z][.)]\s|[-*•▪●–]\s|"
    r"(?i:(?:item|rfi|request|query|comment|defect|issue)\s*(?:no\.?\s*)?\d{1,4}\s*[:.)\-–]))"
)
_SIGN_OFF_RE = re.compile(
    r"^\s*(?:yours\s+(?:faithfully|sincerely|truly)|(?:kind|best|warm)\s+regards|regards|"
    r"sincerely|thank you|thanks)\b",
    re.IGNORECASE,
)
_PROJECT_RE = re.compile(
    r"^\s*(?:project|site|property|address|job)\s*(?:name|address)?\s*[:\-–]\s*(.+)$",
    re.IGNORECASE,
)
_RE_RE = re.compile(r"^\s*(?:re|subject)\s*[:\-–]\s*(.+)$", re.IGNORECASE)
_ORG_RE = re.compile(
    r"\b(?:pty|ltd|limited|surveying|surveyors|certif\w*|engineer\w*|structures|council|"
    r"shire|constructions?|builders?|building|consulting|consultants|group|studio|"
    r"architects|homes|made-up)\b",
    re.IGNORECASE,
)
_COMPANY_RE = re.compile(  # words only a company name has, not a person's position
    r"\b(?:pty|ltd|limited|surveying|structures|constructions|consulting|group|studio|"
    r"council|shire|homes|made-up)\b",
    re.IGNORECASE,
)
_POSITION_RE = re.compile(
    r"\b(?:surveyor|certifier|engineer|director|manager|officer|principal|architect|"
    r"supervisor|assessor|builder|owner)\b",
    re.IGNORECASE,
)
_ENDS_SENTENCE = re.compile(r"[.?!:]\s*$")
_MARKDOWN = re.compile(r"\*\*|__|^#+\s*")
SIGN_OFF_LINES = 5
LETTERHEAD_LINES = 4


def _clean(line: str) -> str:
    return normalise(_MARKDOWN.sub("", line or ""))


def _is_heading(line: str) -> bool:
    text = _clean(line)
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and len(text) <= 60 and text.upper() == text and not _ITEM_RE.match(line)


def read_letter(pages: list[dict], file_name: str) -> list[CommentDraft]:
    """Read a review letter's numbered or bulleted items as comments.

    Args:
        pages: `CompanyDocument.text_pages`: [{"page": 1, "lines": [...]}].
        file_name: e.g. "certifier-rfi-letter-14-banksia-ct.pdf"; helps tell
            the sender's role.

    Returns:
        One draft per item, in the letter's order, each with the sender,
        role, project, date, sheet number and target. Empty if the letter
        has no numbered or bulleted items.
    """
    lines = [
        (int(page.get("page", 1)), raw)
        for page in pages
        for raw in page.get("lines", [])
        if _clean(raw)
    ]
    if not lines:
        return []
    sign_off = next((i for i, (_p, raw) in enumerate(lines) if _SIGN_OFF_RE.match(raw)), None)
    body = lines if sign_off is None else lines[:sign_off]
    sender, position, person = _sender(lines, sign_off)
    reviewer = sender or person or "Unknown reviewer"
    everything = " ".join(_clean(raw) for _p, raw in lines[:200])
    role = reviewer_role(sender, position, person, Path(file_name).stem, everything)
    project = _project(lines)
    dated = next((d for _p, raw in lines[:15] if (d := parse_date(_clean(raw)))), None)

    items: list[tuple[int, str]] = []
    open_item = False  # whether the next plain line may continue the last item
    for page_no, raw in body:
        text = _clean(raw)
        if _ITEM_RE.match(raw):
            items.append((page_no, text))
            open_item = True
        elif open_item and not _is_heading(raw) and _continues(items[-1][1], text):
            items[-1] = (items[-1][0], f"{items[-1][1]} {text}")
        else:
            open_item = False  # a paragraph or heading ends the item before it
    drafts = []
    for page_no, text in items:
        number, words = leading_number(text)
        words = re.sub(r"^[-*•▪●–]\s*", "", words) if number is None else words
        words = normalise(words)
        if len(words) < 3:
            continue
        if number is None:
            label = re.match(r"^\s*\(?([a-z])[.)]\s+", text, re.IGNORECASE)
            if label:
                number, words = label.group(1), normalise(text[label.end() :])
        sheets = sheet_numbers(words)
        tags = element_tags(words)
        drafts.append(
            CommentDraft(
                text=words,
                markup_kind="letter_item",
                reviewer=reviewer,
                reviewer_role=role,
                page=page_no,
                number=number,
                sheet_number=sheets[0] if sheets else None,
                project_name=project,
                target_text=tags[0] if tags else None,
                commented_at=dated,
            )
        )
    return drafts


def _continues(item: str, line: str) -> bool:
    # A wrapped line goes on with the item; a new sentence after a full stop
    # does not (it is the letter's next paragraph).
    return not _ENDS_SENTENCE.search(item) or line[:1].islower()


def _sender(lines: list[tuple[int, str]], sign_off: int | None) -> tuple[str, str, str]:
    # (company, position, person) from the sign-off block, else the letterhead.
    company = position = person = ""
    if sign_off is not None:
        block = [_clean(raw) for _p, raw in lines[sign_off + 1 : sign_off + 1 + SIGN_OFF_LINES]]
        for text in block:
            if any(ch.isdigit() for ch in text) or "@" in text:
                continue  # a phone number, licence number or email
            if not position and _POSITION_RE.search(text) and not _COMPANY_RE.search(text):
                position = text
            elif not company and _ORG_RE.search(text):
                company = text
            elif not person and not company and not position:
                person = text
    if not company:
        head = [_clean(raw) for _p, raw in lines[:LETTERHEAD_LINES]]
        company = next((t for t in head if _ORG_RE.search(t) and not parse_date(t)), "")
    return company, position, person


def _project(lines: list[tuple[int, str]]) -> str | None:
    for _p, raw in lines[:40]:
        m = _PROJECT_RE.match(_clean(raw))
        if m:
            return normalise(m.group(1)) or None
    for _p, raw in lines[:40]:
        m = _RE_RE.match(_clean(raw))
        if m:
            return normalise(m.group(1)) or None
    return None
