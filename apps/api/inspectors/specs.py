"""Turn an uploaded requirements document into a team of drawing inspectors.

An inspector is one topic of a document the practice uploaded (a code, a
standard, a certifier's checklist): a title taken from the document's own
heading, and the passages printed under it, each with its page and line. No
topic is written here; a different document gives a different team, and a
document with no headings gives one inspector for the whole of it.

How a document is read into topics:

1. Its lines are taken in order, with the page and line number
   `company.readers` gave each line.
2. A topic heading starts a topic: a Markdown heading, a line starting
   with PART / SECTION / DIVISION / SCHEDULE and the like, or a short line
   in capitals. Under them, clause headings such as "D2D2 Doorways in exits"
   (a clause number and a short title, with no sentence in it) are part of
   the topic: the first passage of a part. A document with no topic heading
   splits at its clause headings instead.
3. The lines after a heading, until the next one, are the topic's passages:
   lines of three words or more that are not page numbers or running heads.
4. Topics with no passages are dropped; if there are more than
   `max_inspectors`, the ones with the most passages are kept, in document
   order. At most `max_passages` passages per topic are kept.

When a document has no heading at all, numbered lines are grouped by their
first number ("3.1 ..." and "3.2 ..." under "part 3"); failing that, the
whole document is one inspector.

Limits: the heading patterns are heuristics written against code-like and
checklist-like documents. A table of contents is not recognised, so its lines
may open topics of their own; a document whose headings fit none of the
patterns falls back as above.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

COLOURS = [
    "#e11d48",
    "#f97316",
    "#eab308",
    "#22c55e",
    "#06b6d4",
    "#3b82f6",
    "#8b5cf6",
    "#d946ef",
    "#ec4899",
    "#14b8a6",
    "#84cc16",
    "#6366f1",
]
"""Each inspector's colour, by its order in the document: its dot, bar and pins."""

MAX_INSPECTORS = 12
"""Most inspectors one document gives; the largest topics are kept."""
MAX_PASSAGES = 30
"""Most passages one inspector gets; the rest of its topic is left out."""
MIN_PASSAGE_WORDS = 3
"""A line shorter than this is a label or a page number, not a requirement."""
MAX_TITLE_CHARS = 120

_MD_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$")
_NAMED_HEADING = re.compile(
    r"^(?:PART|SECTION|DIVISION|SUBPART|CHAPTER|SCHEDULE|APPENDIX|ANNEX)\s+\S.*$", re.IGNORECASE
)
# A clause number and a short title: "D2D2 Doorways in exits", "3.2.1 Stairways".
_NUMBERED_HEADING = re.compile(
    r"^(?:[A-Z]{1,3}\d+[A-Z]?\d*(?:\.\d+)*|\d+(?:\.\d+)+)\.?\s+(\S.*)$"
)
_SENTENCE = re.compile(
    r"\b(?:shall|must|should|may|is|are|was|were|be|been|not|no|where|when|if|that|which|who)\b",
    re.IGNORECASE,
)
_ALL_CAPS = re.compile(r"^[A-Z0-9][A-Z0-9 &,./()'’\-:]*$")
_HAS_LETTER = re.compile(r"[A-Za-z]")
_PAGE_NUMBER = re.compile(
    r"^(?:page\s+)?\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?$|^page\s+\d{1,4}\b", re.IGNORECASE
)
_LEADING_NUMBER = re.compile(r"^\(?(\d{1,2})(?:\.\d+)*[.)]?\s+")


@dataclass(frozen=True)
class Passage:
    """One requirement line of the uploaded document.

    Attributes:
        page: Page number from 1, as the document reader numbered it.
        line: Line number on that page from 1.
        text: The line as extracted; a finding quoting it must copy it word for word.
    """

    page: int
    line: int
    text: str


@dataclass
class InspectorSpec:
    """One inspector: a topic of a document and the passages it checks.

    Attributes:
        key: Stable id of the inspector, e.g. "inspector.<doc id>.3"; also the
            finding's rule key.
        document_id: The company document the topic comes from.
        document_name: The document's file name, e.g. "ncc-2022-vol-one.pdf".
        title: The topic as the document heads it, e.g. "Part D2 Construction
            of exits".
        passages: The requirement lines of the topic, in document order.
        more_lines: Passages the topic has beyond `max_passages`; 0 if none.
    """

    key: str
    document_id: str
    document_name: str
    title: str
    passages: list[Passage] = field(default_factory=list)
    more_lines: int = 0


def derive_inspectors(
    pages: list[dict],
    document_id: str,
    document_name: str,
    *,
    max_inspectors: int = MAX_INSPECTORS,
    max_passages: int = MAX_PASSAGES,
) -> list[InspectorSpec]:
    """Build the inspector specs a document describes.

    Args:
        pages: The document's `text_pages`: [{"page": 1, "lines": [...]}, ...].
        document_id: The company document's id, part of each inspector's key.
        document_name: The document's file name, used in titles when the
            document has no headings of its own.
        max_inspectors: Most inspectors to return, e.g. 12.
        max_passages: Most passages per inspector, e.g. 30.

    Returns:
        One spec per topic, in document order. Empty when the document has no
        line that could be a requirement.
    """
    lines = [
        (int(page.get("page", 1)), number, str(text).strip())
        for page in pages
        for number, text in enumerate(page.get("lines", []), start=1)
        if str(text).strip()
    ]
    topics = _split_by_headings(lines)
    if not topics:
        topics = _split_by_numbers(lines, document_name)
    if not topics:
        topics = [(document_name, lines)]

    kept: list[tuple[int, str, list[Passage], int]] = []
    for position, (title, body) in enumerate(topics):
        passages = [
            Passage(page, line_no, text) for page, line_no, text in body if _is_passage(text)
        ]
        if passages:
            more = max(0, len(passages) - max_passages)
            kept.append((position, title, passages[:max_passages], more))
    if len(kept) > max_inspectors:
        biggest = sorted(kept, key=lambda t: (-len(t[2]), t[0]))[:max_inspectors]
        kept = sorted(biggest, key=lambda t: t[0])

    return [
        InspectorSpec(
            key=f"inspector.{document_id}.{n}",
            document_id=document_id,
            document_name=document_name,
            title=title,
            passages=passages,
            more_lines=more,
        )
        for n, (_, title, passages, more) in enumerate(kept, start=1)
    ]


def _split_by_headings(lines: list[tuple[int, int, str]]) -> list[tuple[str, list]]:
    """Split lines into (heading title, body lines) at each topic heading.

    A document that has part or section headings ("Part D2", "SECTION 3", a
    Markdown heading, a short line in capitals) splits at those, and clause
    headings under them ("D2D2 Doorways in exits") are kept as the first
    passage of the part. A document with no such heading splits at its clause
    headings instead.
    """
    marked = [(line, heading_level(line[2])) for line in lines]
    split_at = 1 if any(level == 1 for _, level in marked) else 2
    topics: list[tuple[str, list]] = []
    title: str | None = None
    body: list = []
    for (page, number, text), level in marked:
        if level == split_at and (heading := heading_title(text)) is not None:
            if title is not None:
                topics.append((title, body))
            title, body = heading, []
        elif title is not None:
            body.append((page, number, text))
    if title is not None:
        topics.append((title, body))
    return topics


def _split_by_numbers(
    lines: list[tuple[int, int, str]], document_name: str
) -> list[tuple[str, list]]:
    """Group numbered lines by their first number, e.g. "3.1" and "3.2" under "3"."""
    topics: list[tuple[str, list]] = []
    current: str | None = None
    body: list = []
    for page, number, text in lines:
        m = _LEADING_NUMBER.match(text)
        group = m.group(1) if m else None
        if group is not None and group != current:
            if current is not None:
                topics.append((f"{document_name} ({current})", body))
            current, body = group, []
        if current is not None:
            body.append((page, number, text))
    if current is not None:
        topics.append((f"{document_name} ({current})", body))
    return topics


def heading_level(text: str) -> int | None:
    """Return the heading level of a line: 1 for a part or section, 2 for a clause.

    Args:
        text: One stripped line of the document.

    Returns:
        1 for a Markdown heading, a PART / SECTION / DIVISION / SCHEDULE line
        or a short line in capitals; 2 for a numbered clause heading such as
        "D2D2 Doorways in exits"; None for a body line.
    """
    text = text.strip()
    if not text or len(text) > MAX_TITLE_CHARS * 2:
        return None
    if _MD_HEADING.match(text):
        return 1
    if _NAMED_HEADING.match(text) and len(text.split()) <= 14 and text[-1] not in ".,;":
        return 1
    words = text.split()
    if (
        2 <= len(words) <= 12
        and len(text) <= 90
        and _ALL_CAPS.match(text)
        and len(_HAS_LETTER.findall(text)) >= 6
        and text[-1] not in ".,;:"
    ):
        return 1
    if text[-1] not in ".,;:":
        m = _NUMBERED_HEADING.match(text)
        if m:
            rest = m.group(1)
            if len(rest.split()) <= 8 and not _SENTENCE.search(rest):
                return 2
    return None


def heading_title(text: str) -> str:
    """Return a heading line as a topic title, without Markdown marks.

    Args:
        text: A heading line, e.g. "## Part D2  Construction of exits".

    Returns:
        The title on one line, cut to `MAX_TITLE_CHARS`.
    """
    md = _MD_HEADING.match(text.strip())
    return _clean(md.group(1) if md else text)


def _clean(title: str) -> str:
    title = " ".join(title.split())
    if len(title) <= MAX_TITLE_CHARS:
        return title
    return title[: MAX_TITLE_CHARS - 1].rstrip() + "…"


def _is_passage(text: str) -> bool:
    """Return whether a body line is requirement text rather than a label."""
    if len(text) < 12 or len(text.split()) < MIN_PASSAGE_WORDS:
        return False
    return not _PAGE_NUMBER.match(text)
