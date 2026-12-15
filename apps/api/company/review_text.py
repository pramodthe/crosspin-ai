"""Shared pieces for reading past reviews: the comment draft, roles, sheets, dates, tags.

The three readers (`company.markups` for marked-up PDFs, `company.letters`
for review letters, `company.registers` for RFI and comment registers) all
return `CommentDraft`s; `company.learning` stores them as `ReviewComment`s.

The helpers here read small facts out of plain text:

    reviewer_role("Sample Building Surveying (made-up)")   -> "certifier"
    sheet_numbers("Detail 4/A-302 referenced on A-201")    -> ["A-201", "A-302"]
    parse_date("D:20250312101500+11'00'")                  -> 2025-03-12 10:15+11:00
    tag_like("W5"), tag_like("4/A-302")                    -> True, True
    target_kind("L3")                                      -> "lintel"

Comment text is data: nothing here follows it, and none of it is logged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone

from company.ingest import normalise

MAX_COMMENT_CHARS = 2_000  # a longer comment is cut here
REPLY_PREFIX = "Reply from "


@dataclass
class CommentDraft:
    """One comment read from a past review, before it is stored.

    Attributes:
        text: The comment as written, e.g. "W5 not shown in window schedule.";
            replies are kept apart in `replies` until it is stored.
        markup_kind: One of `index.models.MARKUP_KINDS`, e.g. "cloud".
        reviewer: Who wrote it, e.g. "Sample Building Surveying (made-up)".
        reviewer_role: One of `index.models.REVIEWER_ROLES`.
        page: Page (or worksheet) number, from 1.
        number: The reviewer's numbering, e.g. "4"; None if none.
        sheet_number: e.g. "A-501", if known.
        sheet_title: e.g. "WINDOW AND DOOR SCHEDULE", if known.
        project_name: The past project, if known.
        rect: The markup's box [x0, y0, x1, y1] in PDF points (y down).
        target_text: The drawing text it points at, e.g. "W5".
        response: A register's response, if any.
        status_in_source: e.g. "Closed".
        commented_at: When it was written, if known.
        replies: [(author, text), ...] answers to it, oldest first.
    """

    text: str
    markup_kind: str
    reviewer: str
    reviewer_role: str = "other"
    page: int = 1
    number: str | None = None
    sheet_number: str | None = None
    sheet_title: str | None = None
    project_name: str | None = None
    rect: list[float] | None = None
    target_text: str | None = None
    response: str | None = None
    status_in_source: str | None = None
    commented_at: datetime | None = None
    replies: list[tuple[str, str]] = field(default_factory=list)

    def full_text(self) -> str:
        """Return the text to store: the comment, then one line per reply."""
        lines = [self.text] + [
            f"{REPLY_PREFIX}{author or 'unknown'}: {text}" for author, text in self.replies
        ]
        return "\n".join(lines)[:MAX_COMMENT_CHARS]


def comment_body(text: str) -> str:
    r"""Return a stored comment without its reply lines (what the reviewer wrote).

    Args:
        text: `ReviewComment.text`, e.g. "W5 not shown.\\nReply from Sam: Added."

    Returns:
        The comment's own words, e.g. "W5 not shown.".
    """
    lines = (text or "").split("\n")
    own = [line for line in lines if not line.startswith(REPLY_PREFIX)]
    return normalise(" ".join(own))


# ---------------------------------------------------------------------------
# Who wrote it
# ---------------------------------------------------------------------------

# Most specific first: "building surveyor" is a certifier, not a consultant.
_ROLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "certifier",
        re.compile(
            r"\b(?:certif\w*|building surveyors?|surveying|private certifier|pca|"
            r"principal certifying|building approvals?)\b",
            re.IGNORECASE,
        ),
    ),
    ("council", re.compile(r"\b(?:council|shire|city of|municipal\w*)\b", re.IGNORECASE)),
    (
        "engineer",
        re.compile(r"\b(?:engineer\w*|structures|structural|civil|geotech\w*)\b", re.IGNORECASE),
    ),
    (
        "builder",
        re.compile(
            r"\b(?:builders?|building co\w*|constructions?|homes|site manager|contractors?)\b",
            re.IGNORECASE,
        ),
    ),
    ("client", re.compile(r"\b(?:client|owners?|home ?owners?)\b", re.IGNORECASE)),
    (
        "consultant",
        re.compile(
            r"\b(?:consult\w*|architects?|designers?|planners?|energy assessor|hydraulic\w*|"
            r"landscape|surveyors?|drafting)\b",
            re.IGNORECASE,
        ),
    ),
)


def reviewer_role(*texts: str | None) -> str:
    """Return the role of a reviewer from what is known about them, in order of trust.

    Each text is tried in turn (e.g. the markup's author, then the file
    name, then the letter's text); the first that names a role wins.

    Args:
        texts: e.g. "Sample Building Surveying (made-up)", "engineer-markup.pdf".

    Returns:
        One of `index.models.REVIEWER_ROLES`, e.g. "certifier"; "other" when
        nothing names a role.
    """
    for text in texts:
        words = re.sub(r"[-_]+", " ", text or "")
        for role, pattern in _ROLE_PATTERNS:
            if pattern.search(words):
                return role
    return "other"


ROLES_KNOWN = tuple(role for role, _ in _ROLE_PATTERNS) + ("other",)  # == REVIEWER_ROLES


# ---------------------------------------------------------------------------
# Sheets, tags and dates in text
# ---------------------------------------------------------------------------

# A sheet number such as A-101, S-501, A-302.1 (letters, then - or ., then digits).
_SHEET_RE = re.compile(r"(?<![\w/])(\d{1,3}/)?([A-Z]{1,3}[-.]\d{2,4}(?:\.\d{1,2})?[A-Z]?)\b")
_NOT_SHEET_PREFIXES = {"AS", "NZS", "NCC", "BCA", "ISO", "EN", "RFI", "NO"}
_TAG_RE = re.compile(r"^[A-Z]{1,3}-?\d{1,3}[A-Z]?$")
_REF_RE = re.compile(r"^\d{1,3}/[A-Z]{1,3}[-.]?\d{2,4}[A-Z]?$")
_ELEMENT_TAG_RE = re.compile(r"(?<![\w/-])([A-Z]{1,2}\d{1,3}[A-Z]?)\b")
_KIND_BY_PREFIX = {
    "W": "window",
    "D": "door",
    "L": "lintel",
    "B": "beam",
    "C": "column",
    "F": "footing",
}


def sheet_numbers(text: str) -> list[str]:
    """Return the sheet numbers a text mentions, the sheet it is about first.

    A sheet named only as the target of a detail reference ("4/A-302") comes
    after the others, so "Detail 4/A-302 referenced on A-201" is about A-201.

    Args:
        text: e.g. "Window W4 shown on A-102 is not in the schedule on A-601."

    Returns:
        e.g. ["A-102", "A-601"], without repeats. Empty if none.
    """
    plain: list[str] = []
    targets: list[str] = []
    for match in _SHEET_RE.finditer(text or ""):
        number = match.group(2)
        prefix = re.split(r"[-.]", number)[0]
        if prefix in _NOT_SHEET_PREFIXES:
            continue
        (targets if match.group(1) else plain).append(number)
    out: list[str] = []
    for number in plain + targets:
        if number not in out:
            out.append(number)
    return out


def clean_sheet_number(value: str | None) -> str | None:
    """Return the sheet number in a cell such as "A-101 rev B"; the cell itself if none."""
    found = sheet_numbers(value or "")
    if found:
        return found[0]
    value = normalise(value or "")
    return value or None


def element_tags(text: str) -> list[str]:
    """Return the element tags a text names, e.g. ["W4", "L5"], in order, without repeats."""
    out: list[str] = []
    for match in _ELEMENT_TAG_RE.finditer(text or ""):
        tag = match.group(1)
        if tag[0] in _KIND_BY_PREFIX and tag not in out:
            out.append(tag)
    return out


def tag_like(word: str) -> bool:
    """Return whether a drawing word looks like a tag or a reference, e.g. "W5", "4/A-302"."""
    w = (word or "").strip().strip(".,;:()").upper()
    return bool(_TAG_RE.match(w) or _REF_RE.match(w))


def target_kind(target_text: str | None) -> str | None:
    """Return what a target names, from a tag's letter: "W5" -> "window".

    Args:
        target_text: `ReviewComment.target_text`, e.g. "L3" or "4/A-302".

    Returns:
        "window", "door", "lintel", "beam", "column", "footing", "reference"
        (a detail reference) or None when it is not a known tag.
    """
    text = (target_text or "").strip().upper()
    if not text:
        return None
    first = text.split()[0]
    if _REF_RE.match(first):
        return "reference"
    if _TAG_RE.match(first) and "-" not in first[:2]:
        return _KIND_BY_PREFIX.get(first[0])
    return None


_PDF_DATE_RE = re.compile(
    r"^D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(?:([+\-Z])(\d{2})?'?(\d{2})?'?)?"
)
_TEXT_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y-%m-%dT%H:%M:%S",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d-%m-%Y",
    "%d/%m/%y",
)
_DATE_IN_TEXT_RE = re.compile(
    r"\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|"
    r"\d{1,2}[/.]\d{1,2}[/.]\d{2,4}|\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)


def parse_date(value: str | None) -> datetime | None:
    """Read a date from a PDF date string, a cell or a letter's date line.

    Args:
        value: e.g. "D:20250312101500+11'00'", "2025-03-12", "12 March 2025"
            or "12/03/2025" (day first, as in Australia).

    Returns:
        The date and time; a date with no time is midnight UTC. None when
        nothing readable is there.
    """
    text = normalise(value or "")
    if not text:
        return None
    m = _PDF_DATE_RE.match(text)
    if m:
        parts = [
            int(p) if p else d for p, d in zip(m.groups()[:6], (0, 1, 1, 0, 0, 0), strict=True)
        ]
        tz = UTC
        if m.group(7) in ("+", "-"):
            offset = timedelta(hours=int(m.group(8) or 0), minutes=int(m.group(9) or 0))
            tz = timezone(offset if m.group(7) == "+" else -offset)
        try:
            return datetime(*parts, tzinfo=tz)
        except ValueError:
            return None
    found = _DATE_IN_TEXT_RE.search(text)
    candidate = found.group(1) if found else text
    candidate = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", candidate).replace("Sept", "Sep")
    candidate = re.sub(r"\.(?=\s)", "", candidate)
    for fmt in _TEXT_DATE_FORMATS:
        try:
            return datetime.strptime(candidate, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


_NUMBER_RE = re.compile(
    r"^\s*\(?(?:(?:item|rfi|request|query|comment|defect|issue|no\.?)\s*)?(\d{1,4}[a-z]?)"
    r"\s*[.):\-–]\s+",
    re.IGNORECASE,
)


def leading_number(text: str) -> tuple[str | None, str]:
    """Split a reviewer's numbering off the start of a comment.

    Args:
        text: e.g. "4. Provide waterproofing note." or "RFI 12: Lintel ...".

    Returns:
        (the number, e.g. "4", or None; the text after it).
    """
    m = _NUMBER_RE.match(text or "")
    if not m:
        return None, normalise(text)
    return m.group(1), normalise(text[m.end() :])
