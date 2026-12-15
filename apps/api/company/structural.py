"""Structural extraction: entities and relations found by the document's shape, no model.

It always runs first, and it is the only pass offline. Every proposal quotes
the line it came from, so it is backed word for word like an AI proposal.

What it finds, by kind of document (`CompanyDocument.kind`):

    standard, specification, details
        The document itself as a `standard` (its first heading). Numbered
        items, and bulleted lines that state a requirement ("shall",
        "must"...), as `clause` entities `part_of` it.
    every text document
        Standard references by pattern (AS 1288, AS/NZS 4505, NCC 2022 Volume
        Two, BCA) as `standard` entities; the document's own standard `cites`
        them. Element types and materials from a small lexicon
        (`company.lexicon`): a clause `requires` them, and the document's
        standard `applies_to` the element types its clauses name.
    past_project
        Each project ("Project: 14 Harbour Road" or an address heading; the
        document title when there is none) as a `project`; each RFI, defect,
        NCR or lesson as an `issue_pattern` `seen_in` that project and
        `caused_by` the element types and disciplines its lines name.
    spreadsheet
        One entity per row, its columns as attributes: a `detail` (a details
        register: `detail_for` its element type, `uses` its materials), an
        `issue_pattern` (RFIs, defects: `seen_in` its project, `caused_by` its
        element type) or a `product` (schedules, supplier lists: `supplied_by`
        the maker or supplier, `uses` its materials, `related_to` the
        element type the sheet is about).

Use `structural_proposals(file_name, kind, pages, tables)`; `merge.GraphWriter`
stores the result.
"""

from __future__ import annotations

import re
from pathlib import Path

from company.ingest import normalise
from company.lexicon import (
    DISCIPLINES,
    ELEMENT_TYPES,
    MATERIALS,
    clean_name,
    find_standards,
    find_terms,
    match_term,
    standard_name,
)
from company.merge import EntityProposal, Proposals, RelationProposal, cut_quote

_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$")
_BULLET_RE = re.compile(r"^\s*(?:[-*•▪●]|\[[ xX]?\])\s+")
_NUMBERED_RE = re.compile(
    r"^\s*(?:#{1,6}\s+)?(?:clause\s+|item\s+)?(\(?[A-Z]{0,3}-?\d{1,3}(?:\.\d{1,3}){0,3}\)?)[.)]?\s+"
    r"(?=[A-Za-z(\"'“*])(.+)$"
)
_REQUIREMENT_RE = re.compile(
    r"\b(?:shall|must|is to be|are to be|required|requires|ensure|every|all)\b", re.IGNORECASE
)
_PROJECT_LINE_RE = re.compile(
    r"^\s*(?:#{1,6}\s+)?(?:[-*]\s+)?(?:\*\*)?(?:past\s+)?(?:project|job|site)(?:\*\*)?\s*[:–-]\s*(.+)$",
    re.IGNORECASE,
)
_ADDRESS_RE = re.compile(
    r"\d+\w?\s+\w+.*\b(?:street|st|road|rd|avenue|ave|lane|ln|drive|dr|court|ct|parade|pde|"
    r"place|pl|crescent|cres|way|terrace|tce|highway|hwy|boulevard|close)\b",
    re.IGNORECASE,
)
_ITEM_RE = re.compile(
    r"^\s*(?:#{1,6}\s+)?(?:[-*]\s+)?(?:\*\*)?"
    r"(RFI|Defect|NCR|Lesson|Issue|Review comment)\s*(?:no\.?\s*)?#?\s*([\w./-]*\d[\w./-]*)?"
    r"(?:\*\*)?\s*[:–-]\s*(?:\*\*)?(.+)$",
    re.IGNORECASE,
)
_SENTENCE_END_RE = re.compile(r"(?<=[a-z0-9)])[.;](?:\s|$)")

# Spreadsheet columns, by header words.
_COLUMNS = {
    "id": r"\b(?:type|code|mark|ref(?:erence)?|no\.?|number|id|item)\b",
    "title": r"\b(?:title|name|description|subject|summary|issue|problem)\b",
    "product": r"\b(?:product|model|range|series)\b",
    "element": r"\b(?:element(?: type)?|applies to|component|category|elements?)\b",
    "supplier": r"\b(?:maker|manufacturer|supplier|brand|vendor|fabricator)\b",
    "project": r"\b(?:project|job|site)\b",
    "discipline": r"\b(?:discipline|trade|consultant|responsible)\b",
    "material": r"\b(?:material|frame|glazing|finish|substrate)\b",
}

ROW_CONFIDENCE = 0.8
CLAUSE_CONFIDENCE = 0.75
WORD_CONFIDENCE = 0.55


def structural_proposals(
    file_name: str, kind: str, pages: list[dict], tables: list[dict] | None = None
) -> Proposals:
    """Find entities and relations from a document's headings, numbering, patterns and rows.

    Args:
        file_name: e.g. "office-qa-checklist.md"; names the document when it
            has no heading.
        kind: The document's kind, e.g. "standard" or "spreadsheet".
        pages: `CompanyDocument.text_pages`.
        tables: `CompanyDocument.tables` (spreadsheets).

    Returns:
        The proposals, each quoting the line it came from. Empty when the
        document has no text.
    """
    if kind == "spreadsheet" or tables:
        return _spreadsheet(file_name, pages, tables or [])
    if kind == "past_project":
        return _past_projects(file_name, pages)
    return _text(file_name, kind, pages)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _title(file_name: str, pages: list[dict]) -> tuple[str, int, int, str] | None:
    # The document's name and where it is written: the first heading, else
    # the first line (a document is backed by a quote like everything else).
    for page in pages[:3]:
        for n, raw in enumerate(page.get("lines", [])[:15], start=1):
            match = _MD_HEADING_RE.match(raw)
            if match:
                name = clean_name(match.group(1))
                if name:
                    return name, int(page.get("page", 1)), n, name
    for page in pages:
        for n, raw in enumerate(page.get("lines", []), start=1):
            text = clean_name(raw)
            if text:
                name = text if len(text) <= 90 else Path(file_name).stem.replace("-", " ")
                return name, int(page.get("page", 1)), n, text
    return None


def _heading(raw: str) -> str | None:
    match = _MD_HEADING_RE.match(raw)
    if match:
        return clean_name(match.group(1))
    text = normalise(raw)
    if text and len(text) <= 60 and text.upper() == text and re.search(r"[A-Z]", text):
        return text.title()
    return None


def _plain(text: str) -> str:
    return normalise(re.sub(r"\*\*", "", text or ""))[:1000]


def _first_sentence(text: str, limit: int = 100) -> str:
    text = clean_name(re.sub(r"\*\*", "", text))
    match = _SENTENCE_END_RE.search(text)
    if match and match.start() >= 10:
        text = text[: match.start() + 1].rstrip(".;")
    if len(text) > limit:
        cut = text[:limit]
        text = cut[: cut.rfind(" ")] if " " in cut else cut
    return text.strip()


class _Collector:
    def __init__(self) -> None:
        self.out = Proposals()
        self._relations: set[tuple] = set()

    def entity(self, type_: str, name: str, page: int, line: int, quote: str, **kw) -> None:
        self.out.entities.append(EntityProposal(type_, name, page, line, cut_quote(quote), **kw))

    def relation(
        self,
        source: tuple[str, str],
        type_: str,
        target: tuple[str, str],
        page: int,
        line: int,
        quote: str,
        confidence: float = WORD_CONFIDENCE,
    ) -> None:
        key = (source, type_, target, page, line)
        if key in self._relations:
            return
        self._relations.add(key)
        self.out.relations.append(
            RelationProposal(
                source[0], source[1], type_, target[0], target[1], page, line, cut_quote(quote),
                confidence,
            )
        )  # fmt: skip


def _words(c: _Collector, raw: str, page: int, line: int, source: tuple[str, str] | None) -> list:
    # Standards, element types, materials and disciplines named on one line.
    # Returns [(type, name), ...] found, so the caller can relate them.
    found: list[tuple[str, str]] = []
    for ref, _start in find_standards(raw):
        found.append(("standard", standard_name(ref)))
    for name in find_terms(raw, ELEMENT_TYPES):
        found.append(("element_type", name))
    for name in find_terms(raw, MATERIALS):
        found.append(("material", name))
    for name in find_terms(raw, DISCIPLINES):
        found.append(("discipline", name))
    for type_, name in found:
        if source is not None and (type_, name.lower()) == (source[0], source[1].lower()):
            continue
        c.entity(type_, name, page, line, raw, confidence=WORD_CONFIDENCE)
    return found


# ---------------------------------------------------------------------------
# Standards, specifications, typical details, other text
# ---------------------------------------------------------------------------


def _text(file_name: str, kind: str, pages: list[dict]) -> Proposals:
    c = _Collector()
    title = _title(file_name, pages)
    own: tuple[str, str] | None = None
    if title and kind in ("requirements", "standard", "specification", "details"):
        name, page_no, line_no, quote = title
        own = ("standard", name)
        c.entity("standard", name, page_no, line_no, quote, confidence=0.9,
                 attributes={"document": file_name, "kind": kind})  # fmt: skip
    applies: set[str] = set()
    used_numbers: set[str] = set()
    for page in pages:
        page_no = int(page.get("page", 1))
        heading: str | None = None
        bullets = 0
        for line_no, raw in enumerate(page.get("lines", []), start=1):
            found_heading = _heading(raw)
            numbered = _NUMBERED_RE.match(raw)
            if found_heading and not numbered:
                heading = found_heading
            clause: tuple[str, str] | None = None
            if own is not None:
                number, text = None, None
                if numbered:
                    number, text = numbered.group(1).strip("()"), numbered.group(2)
                elif _BULLET_RE.match(raw) and _REQUIREMENT_RE.search(raw):
                    bullets += 1
                    number = f"{heading} {bullets}" if heading else f"item {bullets}"
                    text = _BULLET_RE.sub("", raw)
                if number and text:
                    label = number if number not in used_numbers else f"{heading} {number}"
                    used_numbers.add(label)
                    clause = ("clause", f"{own[1]}, clause {label}")
                    attributes = {"number": number, "standard": own[1]}
                    if heading:
                        attributes["section"] = heading
                    c.entity("clause", clause[1], page_no, line_no, raw,
                             description=_plain(text), attributes=attributes,
                             confidence=CLAUSE_CONFIDENCE)  # fmt: skip
                    c.relation(clause, "part_of", own, page_no, line_no, raw, CLAUSE_CONFIDENCE)
            found = _words(c, raw, page_no, line_no, own)
            for type_, name in found:
                if type_ == "standard" and own is not None and name.lower() != own[1].lower():
                    c.relation(own, "cites", (type_, name), page_no, line_no, raw, 0.7)
                if clause is not None and type_ in ("element_type", "material"):
                    c.relation(clause, "requires", (type_, name), page_no, line_no, raw)
                    if type_ == "element_type" and name not in applies:
                        applies.add(name)
                        c.relation(own, "applies_to", (type_, name), page_no, line_no, raw)  # type: ignore[arg-type]
    return c.out


# ---------------------------------------------------------------------------
# Past projects: RFIs, defects, lessons
# ---------------------------------------------------------------------------


def _past_projects(file_name: str, pages: list[dict]) -> Proposals:
    c = _Collector()
    title = _title(file_name, pages)
    project: tuple[str, str] | None = None
    issue: tuple[str, str] | None = None
    for page in pages:
        page_no = int(page.get("page", 1))
        for line_no, raw in enumerate(page.get("lines", []), start=1):
            named = _PROJECT_LINE_RE.match(raw)
            heading = _heading(raw)
            item = _ITEM_RE.match(raw)
            if named or (heading and _ADDRESS_RE.search(heading) and not item):
                name = clean_name(named.group(1) if named else heading)  # type: ignore[arg-type]
                if name:
                    project = ("project", name)
                    c.entity("project", name, page_no, line_no, raw, confidence=0.85)
                    issue = None
                    continue
            if item:
                if project is None and title is not None:
                    project = ("project", title[0])
                    c.entity("project", title[0], title[1], title[2], title[3], confidence=0.6)
                label, number, text = item.group(1), item.group(2), item.group(3)
                name = _first_sentence(text)
                if not name:
                    continue
                issue = ("issue_pattern", name)
                attributes = {"kind": label.upper() if len(label) <= 3 else label.capitalize()}
                if number:
                    attributes["number"] = number
                if project:
                    attributes["project"] = project[1]
                c.entity("issue_pattern", name, page_no, line_no, raw,
                         description=_plain(text),
                         attributes=attributes, confidence=0.75)  # fmt: skip
                if project:
                    c.relation(issue, "seen_in", project, page_no, line_no, raw, 0.75)
            elif heading:
                issue = None
            found = _words(c, raw, page_no, line_no, None)
            if issue is not None:
                for type_, name in found:
                    if type_ in ("element_type", "discipline"):
                        c.relation(issue, "caused_by", (type_, name), page_no, line_no, raw)
    return c.out


# ---------------------------------------------------------------------------
# Spreadsheets
# ---------------------------------------------------------------------------


def _roles(headers: list[str]) -> dict[str, int]:
    roles: dict[str, int] = {}
    for role, pattern in _COLUMNS.items():
        for n, header in enumerate(headers):
            if n in roles.values() and role != "material":
                continue
            if re.search(pattern, header, re.IGNORECASE):
                roles.setdefault(role, n)
                break
    return roles


def _row_type(file_name: str, sheet: str, headers: list[str]) -> str:
    where = f"{file_name} {sheet} {' '.join(headers)}".lower()
    if re.search(r"\b(?:suppliers?|manufacturers?|makers?|consultants?|contacts?|clients?)\b",
                 sheet.lower()):  # fmt: skip
        return "organisation"
    if re.search(r"\bdetails?\b|\btd[- ]?\d", where):
        return "detail"
    if re.search(r"\b(?:rfi|defects?|issues?|ncr|lessons?)\b", where):
        return "issue_pattern"
    return "product"


def _spreadsheet(file_name: str, pages: list[dict], tables: list[dict]) -> Proposals:
    c = _Collector()
    by_page = {int(p.get("page", 1)): p for p in pages}
    for table in tables:
        page_no = int(table.get("page", 1))
        lines = by_page.get(page_no, {}).get("lines", [])
        headers = list(table.get("headers") or [])
        roles = _roles(headers)
        sheet = str(table.get("sheet") or "")
        row_type = _row_type(file_name, sheet, headers)
        about = match_term(f"{sheet} {Path(file_name).stem.replace('-', ' ')}", ELEMENT_TYPES)
        materials = [
            n for n, h in enumerate(headers) if re.search(_COLUMNS["material"], h, re.IGNORECASE)
        ]
        for line_no, (row, line) in enumerate(zip(table.get("rows") or [], lines, strict=False), 1):
            cell = {role: (row[n] if n < len(row) else "") for role, n in roles.items()}
            name = _row_name(row_type, cell, row)
            if not name:
                continue
            attributes = {headers[n]: v for n, v in enumerate(row) if v and n < len(headers)}
            attributes["sheet"] = sheet
            me = (row_type, name)
            c.entity(row_type, name, page_no, line_no, line, description=line,
                     attributes=attributes, confidence=ROW_CONFIDENCE)  # fmt: skip
            element = match_term(cell.get("element", ""), ELEMENT_TYPES) or (
                clean_name(cell.get("element", "")) or None
            )
            if row_type == "detail":
                element = element or match_term(cell.get("title", ""), ELEMENT_TYPES)
                if element:
                    c.relation(me, "detail_for", ("element_type", element), page_no, line_no,
                               line, ROW_CONFIDENCE)  # fmt: skip
            elif row_type == "issue_pattern":
                if cell.get("project"):
                    c.relation(me, "seen_in", ("project", clean_name(cell["project"])), page_no,
                               line_no, line, ROW_CONFIDENCE)  # fmt: skip
                element = element or match_term(cell.get("title", ""), ELEMENT_TYPES)
                if element:
                    c.relation(me, "caused_by", ("element_type", element), page_no, line_no,
                               line, 0.7)  # fmt: skip
                discipline = match_term(cell.get("discipline", ""), DISCIPLINES)
                if discipline:
                    c.relation(me, "caused_by", ("discipline", discipline), page_no, line_no,
                               line, 0.7)  # fmt: skip
            elif row_type == "product":
                if cell.get("supplier"):
                    c.relation(me, "supplied_by", ("organisation", clean_name(cell["supplier"])),
                               page_no, line_no, line, ROW_CONFIDENCE)  # fmt: skip
                if element or about:
                    c.relation(me, "related_to", ("element_type", element or about), page_no,
                               line_no, line, 0.7)  # fmt: skip
            texts = [row[n] for n in materials if n < len(row)] + [cell.get("title", "")]
            for material in find_terms(" ".join(t for t in texts if t), MATERIALS):
                if row_type in ("detail", "product"):
                    c.relation(me, "uses", ("material", material), page_no, line_no, line)
    return c.out


def _row_name(row_type: str, cell: dict, row: list) -> str:
    ident, title = cell.get("id", ""), cell.get("title", "")
    if row_type == "detail":
        name = f"{ident} {title}" if ident and title else (ident or title)
    elif row_type == "issue_pattern":
        name = _first_sentence(title) if title else ident
    else:
        name = ident or cell.get("product", "") or title
    if not name:
        name = next((v for v in row if v), "")
    return clean_name(name)
