"""Keep the knowledge base in step with the project: index what changes.

OWNER: knowledge workstream. Keep these signatures; other code calls them
after it stores something. Every function is safe to call again (unchanged
text is skipped by its content hash) and must never raise into the caller:
a failed embedding must not fail an upload or a review.

The knowledge base is a table of chunks (`KnowledgeChunk`): short texts that
say on their own what they are about, each with a title for display, `meta`
for citations and an embedding for search. One chunk is made per:

    Sheet element     note block; schedule row; title block (one per sheet);
                      reference; tag, with what it is linked to
    Company document  passage (a numbered or bulleted line, or a paragraph),
                      with its page and line; a spreadsheet row. A company-wide
                      document's chunks have a workspace and no project
    Review comment    a comment read from a past review (a markup, a letter
                      item, a register row), with its file, sheet, reviewer
                      and recurring problem (`source_kind="review_comment"`)
    Issue             issue, with how it ended once resolved or dismissed
    Lesson            lesson: title, body, takeaways

Only the current, ready revision of a sheet is indexed; when a new revision
becomes current the older one's chunks are removed.

Call sites: `index_sheet_revision` after a sheet is read
(`reader.pipeline`), `index_company_document` after a document is
read (`company.pipeline`), `index_review_comments` once a past review's
comments are grouped (`company.learning`), `delete_company_document_chunks`
and `delete_review_comment_chunks` when one is deleted, `index_finding` after an agent
stores an issue (`rules.findings_store`) or a person adds, triages or
comments on one (`routers.findings`), `index_lesson` after a lesson is saved
(`knowledge.lessons`), `refresh_linked_chunks` once a document's links are
rebuilt (a tag's chunk names what it links to; called at the start of the
cross-discipline check, which runs right after), and `copy_project_chunks`
when a project is copied (`index.copy`). `rebuild_project` does all of it
for one project.

Each hook writes inside a savepoint, so a failure undoes only the hook's own
writes. Pass `commit=True` when the caller has already committed its own
work and nobody commits afterwards.

Logs carry ids, counts and timings only, never text.
"""

from __future__ import annotations

import logging
import math
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field

from sqlmodel import Session, col, delete, select

from agents.config import agent_name
from index.models import (
    Comment,
    CompanyDocument,
    Element,
    Finding,
    KnowledgeChunk,
    Lesson,
    Project,
    ReviewComment,
    ReviewPattern,
    Rule,
    Sheet,
    SheetRevision,
    new_id,
    utcnow,
)
from knowledge.embeddings import active_model, embed_with_model
from knowledge.graph import Edge, canonical_links, element_kind, element_mark, in_schedule
from knowledge.text import and_list, content_hash

log = logging.getLogger("drc.knowledge.indexing")

NOTE_PART_CHARS = 500  # a long notes block is split into pieces of about this size
PASSAGE_CHARS = 700  # the most characters in one company document passage
ISSUE_BODY_CHARS = 600
NEAR_LABEL_PT = 400.0  # a tag is "near" a text label within this distance on the page
MAX_LINK_SENTENCES = 6
_BATCH = 400
_LINKED_TYPES = ("tag", "schedule_row", "reference")  # chunks that name their links
_BULLET_RE = re.compile(r"^\s*(?:[-*•▪●]|\(?\d{1,3}[.)]|\(?[a-zA-Z][.)])\s+")
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$")
_SCALE_RE = re.compile(r"^\s*(?:scale\s*)?\d+\s*:\s*\d+", re.IGNORECASE)
_END_RE = re.compile(r"[.;:!?]\s*$")
# Attributes of a schedule row that are bookkeeping, not column values.
_ROW_SKIP = {
    "mark", "schedule_kind", "schedule_name", "row_index", "cells", "position_pt", "text",
    "tag_kind", "related_tag_element_id",
}  # fmt: skip
_TITLE_LABELS = {
    "sheet_number": "sheet number",
    "title": "sheet title",
    "revision": "revision",
    "scale": "scale",
    "date": "date",
    "drawn": "drawn by",
    "project": "project",
}


@dataclass
class ChunkDraft:
    """One chunk before it is stored.

    Attributes:
        source_kind: "element", "company_document", "issue" or "lesson".
        source_id: The element, company document, finding or lesson id.
        title: A short label for results, e.g. "A-501 window schedule, row W3".
        text: The searchable text; it names its own sheet or document.
        meta: Details for citations, e.g. {"sheet_number": "A-501", "tag": "W3"}.
        project_id: The project it belongs to; None for workspace-level chunks.
        workspace_id: The project's workspace, if it has one.
        sheet_revision_id: The sheet revision to open for it, if any.
        part: Tells several chunks of one source apart, e.g. "p1l5" for a
            document line; "" when the source has one chunk.
    """

    source_kind: str
    source_id: str
    title: str
    text: str
    meta: dict = field(default_factory=dict)
    project_id: str | None = None
    workspace_id: str | None = None
    sheet_revision_id: str | None = None
    part: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        """The chunk's identity: source kind, source id and part."""
        return (self.source_kind, self.source_id, self.part)

    def digest(self) -> str:
        """Return the content hash that decides whether the chunk changed."""
        meta = {**self.meta, "part": self.part} if self.part else self.meta
        return content_hash(self.title, self.text, meta, self.sheet_revision_id)


# ---------------------------------------------------------------------------
# Small formatting helpers
# ---------------------------------------------------------------------------


def _flat(text: str | None) -> str:
    return " ".join((text or "").split())


def _number(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def row_values(attributes: dict) -> str:
    """Return a schedule row's column values as words.

    Args:
        attributes: The row element's attributes, e.g. {"mark": "W3",
            "width_mm": 1200, "height_mm": 1500, "type": "SLIDING"}.

    Returns:
        e.g. "width 1200 mm, height 1500 mm, type SLIDING". Empty if the row
        has no column values besides its mark.
    """
    parts = []
    for key, value in (attributes or {}).items():
        if key in _ROW_SKIP or value in (None, "") or isinstance(value, dict | list):
            continue
        label = key.removesuffix("_mm").replace("_", " ")
        unit = " mm" if key.endswith("_mm") else ""
        parts.append(f"{label} {_number(value)}{unit}")
    return ", ".join(parts)


def _centre(box: list | None) -> tuple[float, float] | None:
    if not box or len(box) != 4:
        return None
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def _union(boxes: list[list]) -> list | None:
    boxes = [b for b in boxes if b and len(b) == 4]
    if not boxes:
        return None
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def _batches(ids: list[str]) -> list[list[str]]:
    return [ids[i : i + _BATCH] for i in range(0, len(ids), _BATCH)]


# ---------------------------------------------------------------------------
# Sheets
# ---------------------------------------------------------------------------


@dataclass
class _SheetData:
    # Everything the sheet chunker needs, read with a few batched queries.
    numbers: dict[str, str]  # sheet revision id -> sheet number
    titles: dict[str, str]
    elements: dict[str, Element]
    by_revision: dict[str, list[Element]]
    links_out: dict[str, list[Edge]]
    links_in: dict[str, list[Edge]]


def _load_sheet_data(session: Session, project_id: str, revision_ids: list[str]) -> _SheetData:
    data = _SheetData({}, {}, {}, defaultdict(list), defaultdict(list), defaultdict(list))
    if not revision_ids:
        return data
    for batch in _batches(revision_ids):
        for el in session.exec(select(Element).where(col(Element.sheet_revision_id).in_(batch))):
            data.elements[el.id] = el
            data.by_revision[el.sheet_revision_id].append(el)
    # Links as they stand on the current sheets (a tag on an unrevised sheet
    # is described by the current schedule row, not a superseded one).
    linkable = [e.id for e in data.elements.values() if e.type in _LINKED_TYPES]
    for edge in canonical_links(session, project_id, linkable, data.elements):
        data.links_out[edge.source].append(edge)
        data.links_in[edge.target].append(edge)
    revs = sorted({e.sheet_revision_id for e in data.elements.values()} | set(revision_ids))
    for batch in _batches(revs):
        rows = session.exec(
            select(SheetRevision.id, Sheet.sheet_number, Sheet.title)
            .join(Sheet, col(Sheet.id) == col(SheetRevision.sheet_id))
            .where(col(SheetRevision.id).in_(batch))
        ).all()
        for revision_id, number, title in rows:
            data.numbers[revision_id] = number
            data.titles[revision_id] = title or ""
    return data


def _named(data: _SheetData, el: Element) -> str:
    # "lintel L3 on S-501", for a sentence about a linked element.
    kind = element_kind(el) or ("row" if el.type == "schedule_row" else "element")
    sheet = data.numbers.get(el.sheet_revision_id, "")
    return f"{kind} {element_mark(el) or ''}".strip() + (f" on {sheet}" if sheet else "")


def _tag_sentences(data: _SheetData, el: Element) -> list[str]:
    sentences: list[str] = []
    for link in data.links_out.get(el.id, []):
        other = data.elements[link.target]
        sheet = data.numbers.get(other.sheet_revision_id, "")
        if link.relation == "scheduled_by":
            values = row_values(other.attributes or {})
            kind = element_kind(other) or element_kind(el) or ""
            sentences.append(
                f"Scheduled in the {kind + ' ' if kind else ''}schedule on {sheet}"
                + (f": {values}." if values else ".")
            )
        elif link.relation == "same_position":
            sentences.append(f"Same grid position as {_named(data, other)}.")
    for link in data.links_in.get(el.id, []):
        other = data.elements[link.source]
        if link.relation == "dimension_of":
            value = (other.attributes or {}).get("value_mm") or other.text
            if value not in (None, ""):
                sentences.append(f"Dimensioned {_number(value)} mm.")
        elif link.relation == "supports":
            values = row_values(other.attributes or {})
            sentences.append(
                f"Supported by {_named(data, other)}" + (f" ({values})." if values else ".")
            )
        elif link.relation == "same_position":
            sentences.append(f"Same grid position as {_named(data, other)}.")
    return list(dict.fromkeys(sentences))[:MAX_LINK_SENTENCES]


def _row_sentences(data: _SheetData, el: Element) -> list[str]:
    sentences: list[str] = []
    tagged = sorted(
        {
            data.numbers.get(data.elements[li.source].sheet_revision_id, "")
            for li in data.links_in.get(el.id, [])
            if li.relation == "scheduled_by"
        }
        - {""}
    )
    if tagged:
        sentences.append(f"Tagged on {and_list(tagged)}.")
    supported: dict[str, set[str]] = defaultdict(set)
    for link in data.links_out.get(el.id, []):
        if link.relation == "supports":
            other = data.elements[link.target]
            name = f"{element_kind(other) or 'element'} {element_mark(other) or ''}".strip()
            supported[name].add(data.numbers.get(other.sheet_revision_id, ""))
    for name, sheets in supported.items():
        where = and_list(sorted(sheets - {""}))
        sentences.append(f"Supports {name}" + (f" ({where})." if where else "."))
    for link in data.links_in.get(el.id, []):
        if link.relation == "supports":
            other = data.elements[link.source]
            values = row_values(other.attributes or {})
            sentences.append(
                f"Supported by {_named(data, other)}" + (f" ({values})." if values else ".")
            )
    return list(dict.fromkeys(sentences))[:MAX_LINK_SENTENCES]


def _near_label(el: Element, labels: list[Element]) -> str | None:
    here = _centre(el.bbox_pt)
    best: tuple[float, str] | None = None
    for label in labels:
        there = _centre(label.bbox_pt)
        text = _flat(label.text or (label.attributes or {}).get("text"))
        if here is None or there is None or not text or _SCALE_RE.match(text):
            continue
        distance = math.hypot(here[0] - there[0], here[1] - there[1])
        if distance <= NEAR_LABEL_PT and (best is None or distance < best[0]):
            best = (distance, text)
    return best[1] if best else None


def _note_parts(text: str, heading: str) -> list[str]:
    lines = [_flat(line) for line in (text or "").splitlines() if line.strip()]
    if lines and heading and lines[0].upper() == heading.upper():
        lines = lines[1:]
    parts: list[str] = []
    current = ""
    for line in lines:
        if current and len(current) + len(line) + 1 > NOTE_PART_CHARS:
            parts.append(current)
            current = ""
        current = f"{current} {line}".strip()
    if current:
        parts.append(current)
    return parts


def _sheet_drafts(
    data: _SheetData, project: Project, revision_id: str, discipline: str
) -> list[ChunkDraft]:
    number = data.numbers.get(revision_id, "")
    elements = data.by_revision.get(revision_id, [])
    base = {
        "project_id": project.id,
        "workspace_id": project.workspace_id,
        "sheet_revision_id": revision_id,
    }
    common = {"sheet_number": number, "discipline": discipline}
    drafts: list[ChunkDraft] = []

    # Title block: one chunk for the whole block.
    fields = [e for e in elements if e.type == "title_field"]
    if fields:
        values: dict[str, str] = {}
        missing: list[str] = []
        for el in fields:
            name = str((el.attributes or {}).get("field") or "")
            value = _flat(str((el.attributes or {}).get("value") or el.text or ""))
            if not name:
                continue
            if value:
                values[name] = value
            else:
                missing.append(_TITLE_LABELS.get(name, name.replace("_", " ")))
        ordered = [k for k in _TITLE_LABELS if k in values] + [
            k for k in values if k not in _TITLE_LABELS
        ]
        shown = "; ".join(
            f"{_TITLE_LABELS.get(k, k.replace('_', ' '))} {values[k]}" for k in ordered
        )
        text = f"{number} title block: {shown}." if shown else f"{number} title block."
        if missing:
            text += f" Not filled in: {', '.join(missing)}."
        anchor = next(
            (e for e in fields if (e.attributes or {}).get("field") == "sheet_number"), fields[0]
        )
        drafts.append(
            ChunkDraft(
                "element",
                anchor.id,
                f"{number} title block",
                text,
                {
                    **common,
                    "type": "title_block",
                    "missing": missing,
                    "bbox_pt": _union([e.bbox_pt for e in fields]),
                },
                **base,
            )
        )

    schedule_boxes = [
        list(e.bbox_pt)
        for e in elements
        if e.type in ("schedule", "schedule_row") and e.bbox_pt and len(e.bbox_pt) == 4
    ]
    labels = [
        e for e in elements if e.type == "note" and (e.attributes or {}).get("kind") == "label"
    ]
    for el in elements:
        attrs = el.attributes or {}
        mark = element_mark(el)
        kind = element_kind(el)
        box = list(el.bbox_pt) if el.bbox_pt else None
        if el.type == "note" and attrs.get("kind") != "label":
            body = el.text or str(attrs.get("text") or "")
            heading = _flat(str(attrs.get("heading") or "")) or "Notes"
            parts = _note_parts(body, heading)
            for i, part in enumerate(parts):
                suffix = f" (part {i + 1} of {len(parts)})" if len(parts) > 1 else ""
                drafts.append(
                    ChunkDraft(
                        "element",
                        el.id,
                        f"{number} {heading.lower()}{suffix}",
                        f"{number} {heading.lower()}{suffix}: {part}",
                        {**common, "type": "note", "heading": heading, "bbox_pt": box},
                        part=f"n{i}" if len(parts) > 1 else "",
                        **base,
                    )
                )
        elif el.type == "schedule_row" and mark:
            name = f"{kind + ' ' if kind else ''}schedule"
            values = row_values(attrs)
            text = f"{number} {name}, row {mark}" + (f": {values}." if values else ".")
            sentences = _row_sentences(data, el)
            drafts.append(
                ChunkDraft(
                    "element",
                    el.id,
                    f"{number} {name}, row {mark}",
                    " ".join([text, *sentences]),
                    {**common, "type": "schedule_row", "tag": mark, "kind": kind, "bbox_pt": box},
                    **base,
                )
            )
        elif el.type == "reference":
            label = _flat(el.text) or str(attrs.get("target_sheet") or "")
            target = str(attrs.get("target_sheet") or "").upper()
            detail = attrs.get("detail_number")
            what = f"detail {detail} on sheet {target}" if detail else f"see sheet {target}"
            text = f"{number} reference {label}: {what}."
            for link in data.links_out.get(el.id, []):
                if link.relation == "references":
                    other = data.elements[link.target]
                    title = data.titles.get(other.sheet_revision_id, "")
                    text += f" Sheet {target} is in the set" + (f": {title}." if title else ".")
                    break
            drafts.append(
                ChunkDraft(
                    "element",
                    el.id,
                    f"{number} reference {label}",
                    text,
                    {**common, "type": "reference", "target_sheet": target, "bbox_pt": box},
                    **base,
                )
            )
        elif el.type == "tag" and mark and not in_schedule(el, schedule_boxes):
            near = _near_label(el, labels)
            name = f"{kind + ' ' if kind else ''}tag {mark}"
            text = f"{number} {name}" + (f", near {near}." if near else ".")
            sentences = _tag_sentences(data, el)
            drafts.append(
                ChunkDraft(
                    "element",
                    el.id,
                    f"{number} {name}",
                    " ".join([text, *sentences]),
                    {
                        **common,
                        "type": "tag",
                        "tag": mark,
                        "kind": kind,
                        "near": near,
                        "bbox_pt": box,
                    },
                    **base,
                )
            )
    return drafts


def sheet_chunks(session: Session, project_id: str, revision_ids: list[str]) -> list[ChunkDraft]:
    """Build the chunks of some sheet revisions from the element index.

    Args:
        session: Open database session.
        project_id: The project the revisions belong to.
        revision_ids: Sheet revisions to chunk; ones that are not ready, not
            current or not on a sheet give no chunks.

    Returns:
        One draft per title block, notes block (long ones in parts), schedule
        row, reference and drawn tag. A tag's and a row's text name what
        they are linked to. Empty if nothing qualifies.
    """
    project = session.get(Project, project_id)
    if project is None or not revision_ids:
        return []
    revisions = [
        r
        for batch in _batches(list(dict.fromkeys(revision_ids)))
        for r in session.exec(
            select(SheetRevision).where(
                col(SheetRevision.id).in_(batch), SheetRevision.project_id == project_id
            )
        )
        if r.status == "ready" and r.is_current and r.sheet_id
    ]
    data = _load_sheet_data(session, project_id, [r.id for r in revisions])
    drafts: list[ChunkDraft] = []
    for rev in sorted(revisions, key=lambda r: data.numbers.get(r.id, "")):
        drafts += _sheet_drafts(data, project, rev.id, rev.discipline)
    return drafts


# ---------------------------------------------------------------------------
# Company documents
# ---------------------------------------------------------------------------


def _is_heading(line: str) -> str | None:
    match = _MD_HEADING_RE.match(line)
    if match:
        return _flat(match.group(1))
    text = _flat(line)
    letters = [ch for ch in text if ch.isalpha()]
    if (
        letters
        and len(text) <= 60
        and text.upper() == text
        and not _END_RE.search(text)
        and not _BULLET_RE.match(line)
    ):
        return text
    return None


def document_chunks(doc: CompanyDocument, workspace_id: str | None = None) -> list[ChunkDraft]:
    """Split a company document into passages that keep their page and line.

    A passage is a numbered or bulleted line with the lines that continue
    it, or a paragraph. Headings are not passages; each passage remembers
    the heading above it. Line numbers count the non-blank lines of a page
    from 1, the same numbering the rules' quotes use. A spreadsheet gives one
    passage per row (its line), titled with the worksheet and row number.

    Args:
        doc: The stored document, with `text_pages`.
        workspace_id: The document's workspace; None takes `doc.workspace_id`.

    Returns:
        One draft per passage, in reading order, e.g. text
        "qa.md, line 5: 2. Every sheet shall show the drawing date ...".
        A company-wide document's drafts have no project. Empty if the
        document has no text.
    """
    pages = doc.text_pages or []
    many_pages = len(pages) > 1
    rows = getattr(doc, "kind", None) == "spreadsheet" or bool(getattr(doc, "tables", None))
    workspace = workspace_id or getattr(doc, "workspace_id", None)
    drafts: list[ChunkDraft] = []
    for page in pages:
        page_no = int(page.get("page", 1))
        sheet = str(page.get("title") or "")
        passages = (
            [
                {"text": _flat(line), "line": n, "end": n, "heading": sheet or None, "kind": "row"}
                for n, line in enumerate(page.get("lines", []), start=1)
                if _flat(line)
            ]
            if rows
            else _passages(page.get("lines", []))
        )
        for passage in passages:
            line = passage["line"]
            if rows:
                where = f"{sheet}, row {line}" if sheet else f"row {line}"
            else:
                where = f"page {page_no}, line {line}" if many_pages else f"line {line}"
            title = f"{doc.file_name}, {where}"
            meta = {
                "file_name": doc.file_name,
                "page": page_no,
                "line": line,
                "line_end": passage["end"],
                "heading": passage["heading"],
                "kind": passage["kind"],
            }
            if getattr(doc, "kind", None):
                meta["document_kind"] = doc.kind
            if rows and sheet:
                meta["sheet"] = sheet
            drafts.append(
                ChunkDraft(
                    "company_document",
                    doc.id,
                    title,
                    f"{title}: {passage['text']}",
                    meta,
                    project_id=doc.project_id,
                    workspace_id=workspace,
                    part=f"p{page_no}l{line}",
                )
            )
    return drafts


def _passages(lines: list[str]) -> list[dict]:
    # Group one page's lines into passages:
    # [{"text", "line", "end", "heading", "kind": "item" | "paragraph"}].
    out: list[dict] = []
    heading: str | None = None
    current: dict | None = None
    for line_no, raw in enumerate(lines, start=1):
        text = _flat(raw)
        if not text:
            continue
        found = _is_heading(raw)
        if found is not None:
            heading, current = found, None
            continue
        bullet = bool(_BULLET_RE.match(raw))
        if (
            current is not None
            and not bullet
            and len(current["text"]) + len(text) + 1 <= PASSAGE_CHARS
            and (not _END_RE.search(current["text"]) or current["kind"] == "paragraph")
        ):
            current["text"] += " " + text
            current["end"] = line_no
            continue
        current = {
            "text": text,
            "line": line_no,
            "end": line_no,
            "heading": heading,
            "kind": "item" if bullet else "paragraph",
        }
        out.append(current)
    return out


# ---------------------------------------------------------------------------
# Issues and lessons
# ---------------------------------------------------------------------------


def _ending(session: Session, finding: Finding) -> str:
    # How an issue ended, e.g. 'Dismissed by Sam. Last comment: "..."'.
    if finding.status not in ("resolved", "dismissed"):
        return ""
    text = finding.status.capitalize()
    if finding.status_by:
        text += f" by {finding.status_by}"
    if finding.status_at:
        text += f" on {finding.status_at.strftime('%d %b %Y').lstrip('0')}"
    text += "."
    comment = session.exec(
        select(Comment)
        .where(Comment.finding_id == finding.id)
        .order_by(col(Comment.created_at).desc())
    ).first()
    if comment is not None and comment.body.strip():
        said = _flat(comment.body).replace('"', "'")[:200]
        text += f' Last comment, by {comment.author_name}: "{said}"'
    return text


def finding_chunk(session: Session, finding: Finding) -> ChunkDraft | None:
    """Build the chunk of one issue.

    Args:
        session: Open database session.
        finding: The issue.

    Returns:
        The draft: number, status, author, sheets, title, explanation, next
        step, and how it ended once resolved or dismissed. None for an open
        issue below 0.5 confidence (hidden by default, so not searchable).
    """
    if finding.confidence < 0.5 and finding.status == "open":
        return None
    project = session.get(Project, finding.project_id)
    evidence = finding.evidence or []
    rev_ids = list(dict.fromkeys(e.get("sheet_revision_id") for e in evidence if e))
    rows = (
        session.exec(
            select(SheetRevision.id, Sheet.sheet_number)
            .join(Sheet, col(Sheet.id) == col(SheetRevision.sheet_id))
            .where(col(SheetRevision.id).in_([r for r in rev_ids if r]))
        ).all()
        if rev_ids
        else []
    )
    numbers = dict(rows)
    sheets = list(dict.fromkeys(numbers[r] for r in rev_ids if r in numbers))
    author = agent_name(finding.author_kind, finding.author_id)
    number = f"Issue {finding.number}" if finding.number else "Issue"
    where = f" on {and_list(sheets)}" if sheets else ""
    title = _flat(finding.title)
    text = f"{number} ({finding.status}, {author}){where}: {title}"
    text += "" if _END_RE.search(title) else "."
    body = _flat(finding.body)
    if body:
        text += " " + (body if len(body) <= ISSUE_BODY_CHARS else body[:ISSUE_BODY_CHARS] + " ...")
    if finding.recommendation:
        text += f" Next step: {_flat(finding.recommendation)}"
    rule = session.get(Rule, finding.rule_id) if finding.rule_id else None
    if rule is not None:
        text += f' Rule: "{_flat(rule.text).replace(chr(34), chr(39))}"'
    ending = _ending(session, finding)
    if ending:
        text += " " + ending
    first = evidence[0] if evidence else {}
    return ChunkDraft(
        "issue",
        finding.id,
        f"{number}: {title}"[:200],
        text,
        {
            "issue_number": finding.number,
            "status": finding.status,
            "kind": finding.kind,
            "rule_key": finding.rule_key,
            "author_name": author,
            "sheets": sheets,
            "sheet_number": sheets[0] if sheets else None,
            "status_by": finding.status_by,
            "ending": ending or None,
            "feedback": finding.feedback,
            "bbox_pt": first.get("bbox_pt"),
        },
        project_id=finding.project_id,
        workspace_id=project.workspace_id if project else None,
        sheet_revision_id=first.get("sheet_revision_id"),
    )


def lesson_chunk(lesson: Lesson) -> ChunkDraft | None:
    """Build the chunk of one lesson: title, body and takeaways.

    Args:
        lesson: The lesson.

    Returns:
        The draft, or None for an archived lesson (archived lessons are not
        searchable).
    """
    if lesson.status == "archived":
        return None
    title = _flat(lesson.title)
    text = f"Lesson learned: {title}" + ("" if _END_RE.search(title) else ".")
    if lesson.body.strip():
        text += " " + _flat(lesson.body)
    takeaways = [_flat(t) for t in lesson.takeaways or [] if str(t).strip()]
    if takeaways:
        text += " Takeaways: " + " ".join(f"({i}) {t}" for i, t in enumerate(takeaways, start=1))
    return ChunkDraft(
        "lesson",
        lesson.id,
        title[:200],
        text,
        {
            "status": lesson.status,
            "rule_key": lesson.rule_key,
            "issues": len(lesson.finding_ids or []),
        },
        project_id=lesson.project_id,
        workspace_id=lesson.workspace_id,
    )


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def _existing(session: Session, *conditions: object) -> dict[tuple[str, str, str], tuple]:
    # The stored chunks a sync replaces, without their vectors:
    # key -> (id, content hash, embedding model, text).
    rows = session.exec(
        select(
            KnowledgeChunk.id,
            KnowledgeChunk.source_kind,
            KnowledgeChunk.source_id,
            KnowledgeChunk.meta,
            KnowledgeChunk.content_hash,
            KnowledgeChunk.embedding_model,
            KnowledgeChunk.text,
        ).where(*conditions)  # type: ignore[arg-type]
    ).all()
    out: dict[tuple[str, str, str], tuple] = {}
    extra: list[str] = []
    for chunk_id, kind, source_id, meta, digest, model, text in rows:
        key = (kind, source_id, str((meta or {}).get("part") or ""))
        if key in out:
            extra.append(chunk_id)  # a duplicate from an interrupted run
        else:
            out[key] = (chunk_id, digest, model, text)
    _delete(session, extra)
    return out


def _delete(session: Session, chunk_ids: list[str]) -> None:
    for batch in _batches(chunk_ids):
        session.exec(delete(KnowledgeChunk).where(col(KnowledgeChunk.id).in_(batch)))


def _sync(session: Session, drafts: list[ChunkDraft], existing: dict) -> tuple[int, int]:
    # Make the stored chunks match the drafts: embed what is new or changed,
    # leave unchanged text alone, delete what is no longer drafted.
    # Returns (embedded now, left as they were).
    model = active_model()
    changed: list[tuple[ChunkDraft, str | None]] = []
    skipped = 0
    seen: set[tuple[str, str, str]] = set()
    for draft in drafts:
        if draft.key in seen:
            continue
        seen.add(draft.key)
        found = existing.pop(draft.key, None)
        if found is None:
            changed.append((draft, None))
            continue
        chunk_id, digest, stored_model, text = found
        if stored_model != model or text != draft.text:
            changed.append((draft, chunk_id))
        else:
            skipped += 1
            if digest != draft.digest():
                _write(session, draft, chunk_id, None, stored_model)  # title or meta changed
    _delete(session, [found[0] for found in existing.values()])
    if changed:
        texts = list(dict.fromkeys(d.text for d, _ in changed))
        vectors, used = embed_with_model(texts)
        by_text = dict(zip(texts, vectors, strict=True))
        for draft, chunk_id in changed:
            _write(session, draft, chunk_id, by_text[draft.text], used)
    session.flush()
    return len(changed), skipped


def _write(
    session: Session,
    draft: ChunkDraft,
    chunk_id: str | None,
    vector: list[float] | None,
    model: str,
) -> None:
    chunk = session.get(KnowledgeChunk, chunk_id) if chunk_id else None
    if chunk is None:
        chunk = KnowledgeChunk(
            id=new_id(), source_kind=draft.source_kind, source_id=draft.source_id, text=draft.text
        )
    chunk.workspace_id = draft.workspace_id
    chunk.project_id = draft.project_id
    chunk.sheet_revision_id = draft.sheet_revision_id
    chunk.title = draft.title
    chunk.text = draft.text
    chunk.meta = {**draft.meta, "part": draft.part} if draft.part else dict(draft.meta)
    chunk.content_hash = draft.digest()
    if vector is not None:
        chunk.embedding = vector
        chunk.embedding_model = model
        chunk.created_at = utcnow()  # when the chunk was last embedded
    session.add(chunk)


def _guarded(session: Session, what: str, ref: str, work, commit: bool, default):  # noqa: ANN001, ANN202
    # Run one hook inside a savepoint and never let it raise into the caller.
    started = time.perf_counter()
    try:
        with session.begin_nested():
            result = work()
        if commit:
            session.commit()
    except Exception as exc:  # noqa: BLE001 - indexing must not fail an upload or a review
        log.warning(
            "knowledge indexing failed what=%s id=%s error=%s", what, ref, type(exc).__name__
        )
        return default
    log.debug("knowledge indexed what=%s id=%s in %.3fs", what, ref, time.perf_counter() - started)
    return result


def _sync_sheets(session: Session, project_id: str, revision_ids: list[str]) -> tuple[int, int]:
    drafts = sheet_chunks(session, project_id, revision_ids)
    existing: dict = {}
    for batch in _batches(revision_ids):
        existing.update(
            _existing(
                session,
                KnowledgeChunk.source_kind == "element",
                KnowledgeChunk.project_id == project_id,
                col(KnowledgeChunk.sheet_revision_id).in_(batch),
            )
        )
    return _sync(session, drafts, existing)


def index_sheet_revision(session: Session, sheet_revision_id: str, *, commit: bool = False) -> int:
    """Index the searchable text of one ingested sheet revision.

    Only the current, ready revision of a sheet is searchable: indexing a
    revision removes the chunks of the sheet's superseded revisions, and a
    revision that is not ready or not current loses its own.

    Args:
        session: Open database session (flushed by the function, not committed).
        sheet_revision_id: The sheet revision just read.
        commit: True also commits; use it when the caller has already
            committed its own work.

    Returns:
        The number of chunks written or refreshed; 0 if the sheet is not ready.
    """

    def work() -> int:
        rev = session.get(SheetRevision, sheet_revision_id)
        if rev is None:
            return 0
        written, _skipped = _sync_sheets(session, rev.project_id, [rev.id])
        if rev.sheet_id and rev.is_current:
            stale = [
                r
                for r in session.exec(
                    select(SheetRevision.id).where(
                        SheetRevision.sheet_id == rev.sheet_id,
                        SheetRevision.id != rev.id,
                    )
                )
            ]
            for batch in _batches(stale):
                session.exec(
                    delete(KnowledgeChunk).where(
                        KnowledgeChunk.source_kind == "element",
                        col(KnowledgeChunk.sheet_revision_id).in_(batch),
                    )
                )
        return written

    return _guarded(session, "sheet_revision", sheet_revision_id, work, commit, 0)


def _current_revisions(session: Session, project_id: str) -> list[str]:
    return [
        r.id
        for r in session.exec(select(SheetRevision).where(SheetRevision.project_id == project_id))
        if r.status == "ready" and r.is_current and r.sheet_id
    ]


def _sync_project_sheets(session: Session, project_id: str) -> tuple[int, int]:
    drafts = sheet_chunks(session, project_id, _current_revisions(session, project_id))
    existing = _existing(
        session, KnowledgeChunk.source_kind == "element", KnowledgeChunk.project_id == project_id
    )
    return _sync(session, drafts, existing)


def refresh_linked_chunks(session: Session, project_id: str, *, commit: bool = False) -> int:
    """Bring the sheet chunks of a project up to date after its links were rebuilt.

    A tag's chunk names its schedule row, its dimension and what supports
    it, so it changes when links change. Chunks whose text did not change
    are left alone, which makes this cheap to call often.

    Args:
        session: Open database session (flushed by the function, not committed).
        project_id: The project.
        commit: True also commits.

    Returns:
        The number of chunks written or refreshed; 0 if nothing changed.
    """
    return _guarded(
        session,
        "links",
        project_id,
        lambda: _sync_project_sheets(session, project_id)[0],
        commit,
        0,
    )


def _sync_document(session: Session, doc: CompanyDocument) -> tuple[int, int]:
    workspace_id = doc.workspace_id
    if workspace_id is None and doc.project_id:
        project = session.get(Project, doc.project_id)
        workspace_id = project.workspace_id if project else None
    drafts = document_chunks(doc, workspace_id)
    existing = _existing(
        session,
        KnowledgeChunk.source_kind == "company_document",
        KnowledgeChunk.source_id == doc.id,
    )
    return _sync(session, drafts, existing)


def index_company_document(
    session: Session, company_document_id: str, *, commit: bool = False
) -> int:
    """Index a company document passage by passage, keeping page and line numbers.

    Args:
        session: Open database session (flushed by the function, not committed).
        company_document_id: The document just registered.
        commit: True also commits.

    Returns:
        The number of chunks written or refreshed; 0 if the document is
        unknown, has no text, or nothing changed.
    """

    def work() -> int:
        doc = session.get(CompanyDocument, company_document_id)
        return _sync_document(session, doc)[0] if doc is not None else 0

    return _guarded(session, "company_document", company_document_id, work, commit, 0)


def delete_company_document_chunks(session: Session, company_document_id: str) -> int:
    """Remove every chunk of a company document, e.g. when it is deleted.

    Args:
        session: Open database session (flushed by the function, not committed).
        company_document_id: The document.

    Returns:
        The number of chunks removed.
    """
    ids = list(
        session.exec(
            select(KnowledgeChunk.id).where(
                KnowledgeChunk.source_kind == "company_document",
                KnowledgeChunk.source_id == company_document_id,
            )
        ).all()
    )
    _delete(session, ids)
    session.flush()
    return len(ids)


def review_comment_chunk(
    comment: ReviewComment,
    doc: CompanyDocument,
    pattern_title: str | None = None,
) -> ChunkDraft:
    """Return the knowledge chunk of one comment read from a past review.

    Args:
        comment: The stored comment.
        doc: Its past review document.
        pattern_title: The title of the recurring problem it belongs to, if any.

    Returns:
        A draft whose title names the file, sheet and reviewer, e.g.
        "certifier-review-3-ridge-lane.pdf, A-501, Sample Building Surveying
        (made-up)", and whose text is the comment (and a register's
        response). `meta` carries {comment_id, document_id, file_name, page,
        sheet_number, sheet_title, project_name, reviewer, reviewer_role,
        markup_kind, target_text, pattern_id, pattern_title, document_kind,
        status_in_source}. A company-wide document's chunk has no project.
    """
    where = comment.sheet_number or f"page {comment.page}"
    title = f"{doc.file_name}, {where}, {comment.reviewer}"
    text = f"{title}: {comment.text}"
    if comment.response:
        text += f" Response: {comment.response}"
    meta = {
        "comment_id": comment.id,
        "document_id": comment.document_id,
        "file_name": doc.file_name,
        "page": comment.page,
        "sheet_number": comment.sheet_number,
        "sheet_title": comment.sheet_title,
        "project_name": comment.project_name,
        "reviewer": comment.reviewer,
        "reviewer_role": comment.reviewer_role,
        "markup_kind": comment.markup_kind,
        "target_text": comment.target_text,
        "pattern_id": comment.pattern_id,
        "pattern_title": pattern_title,
        "document_kind": doc.kind,
        "status_in_source": comment.status_in_source,
    }
    return ChunkDraft(
        "review_comment",
        comment.id,
        title,
        text,
        meta,
        project_id=doc.project_id,
        workspace_id=comment.workspace_id,
    )


def index_review_comments(
    session: Session, company_document_id: str, *, commit: bool = False
) -> int:
    """Index a past review's comments, one chunk per comment.

    Run after the comments are grouped (their chunks name their recurring
    problem); safe to run again, e.g. after a pattern is renamed. Chunks of
    comments that were replaced are removed by `delete_review_comment_chunks`.

    Args:
        session: Open database session (flushed by the function, not committed).
        company_document_id: The past review document.
        commit: True also commits.

    Returns:
        The number of chunks written or refreshed; 0 if the document is
        unknown, has no comments, or nothing changed.
    """

    def work() -> int:
        doc = session.get(CompanyDocument, company_document_id)
        if doc is None:
            return 0
        comments = list(
            session.exec(
                select(ReviewComment)
                .where(ReviewComment.document_id == doc.id)
                .order_by(col(ReviewComment.position), col(ReviewComment.id))
            )
        )
        pattern_ids = sorted({c.pattern_id for c in comments if c.pattern_id})
        titles = (
            dict(
                session.exec(
                    select(ReviewPattern.id, ReviewPattern.title).where(
                        col(ReviewPattern.id).in_(pattern_ids)
                    )
                ).all()
            )
            if pattern_ids
            else {}
        )
        drafts = [review_comment_chunk(c, doc, titles.get(c.pattern_id or "")) for c in comments]
        existing: dict = {}
        for batch in _batches([c.id for c in comments]):
            existing.update(
                _existing(
                    session,
                    KnowledgeChunk.source_kind == "review_comment",
                    col(KnowledgeChunk.source_id).in_(batch),
                )
            )
        return _sync(session, drafts, existing)[0]

    return _guarded(session, "review_comments", company_document_id, work, commit, 0)


def delete_review_comment_chunks(session: Session, comment_ids: list[str]) -> int:
    """Remove the chunks of review comments, e.g. when their document is deleted.

    Args:
        session: Open database session (flushed by the function, not committed).
        comment_ids: The comments.

    Returns:
        The number of chunks removed.
    """
    ids: list[str] = []
    for batch in _batches(comment_ids):
        ids += list(
            session.exec(
                select(KnowledgeChunk.id).where(
                    KnowledgeChunk.source_kind == "review_comment",
                    col(KnowledgeChunk.source_id).in_(batch),
                )
            ).all()
        )
    _delete(session, ids)
    session.flush()
    return len(ids)


def _sync_findings(session: Session, findings: list[Finding], existing: dict) -> tuple[int, int]:
    drafts = [d for d in (finding_chunk(session, f) for f in findings) if d is not None]
    return _sync(session, drafts, existing)


def index_finding(session: Session, finding_id: str, *, commit: bool = False) -> int:
    """Index (or refresh) one issue: its title, explanation, status and next step.

    Args:
        session: Open database session (flushed by the function, not committed).
        finding_id: The issue just stored or changed.
        commit: True also commits.

    Returns:
        1 if a chunk was written or refreshed, else 0 (unchanged, unknown,
        or an open low-confidence issue, which is not searchable).
    """

    def work() -> int:
        finding = session.get(Finding, finding_id)
        if finding is None:
            return 0
        existing = _existing(
            session, KnowledgeChunk.source_kind == "issue", KnowledgeChunk.source_id == finding_id
        )
        return _sync_findings(session, [finding], existing)[0]

    return _guarded(session, "finding", finding_id, work, commit, 0)


def index_lesson(session: Session, lesson_id: str, *, commit: bool = False) -> int:
    """Index (or refresh) one lesson learned.

    Args:
        session: Open database session (flushed by the function, not committed).
        lesson_id: The lesson just saved.
        commit: True also commits.

    Returns:
        1 if a chunk was written or refreshed, else 0 (unchanged, unknown,
        or archived: an archived lesson is removed from the index).
    """

    def work() -> int:
        lesson = session.get(Lesson, lesson_id)
        if lesson is None:
            return 0
        draft = lesson_chunk(lesson)
        existing = _existing(
            session, KnowledgeChunk.source_kind == "lesson", KnowledgeChunk.source_id == lesson_id
        )
        return _sync(session, [draft] if draft else [], existing)[0]

    return _guarded(session, "lesson", lesson_id, work, commit, 0)


def rebuild_project(session: Session, project_id: str) -> dict:
    """Rebuild the knowledge index of a whole project, raising on failure.

    Covers the current sheets, the company documents, the issues and the
    lessons first seen in the project. Chunks whose source is gone (an older
    revision, a deleted document) are removed.

    Args:
        session: Open database session (flushed, not committed).
        project_id: The project.

    Returns:
        {"indexed": int, "skipped": int}: chunks embedded now, and chunks
        left as they were because their text had not changed.

    Raises:
        Exception: Whatever the database or the chunkers raise; use
            `reindex_project` where a failure must not reach the caller.
    """
    indexed, skipped = _sync_project_sheets(session, project_id)
    docs = list(
        session.exec(select(CompanyDocument).where(CompanyDocument.project_id == project_id))
    )
    for doc in docs:
        a, b = _sync_document(session, doc)
        indexed, skipped = indexed + a, skipped + b
    doc_ids = {d.id for d in docs}
    gone = [
        chunk_id
        for chunk_id, source_id in session.exec(
            select(KnowledgeChunk.id, KnowledgeChunk.source_id).where(
                KnowledgeChunk.source_kind == "company_document",
                KnowledgeChunk.project_id == project_id,
            )
        ).all()
        if source_id not in doc_ids
    ]
    _delete(session, gone)
    findings = list(session.exec(select(Finding).where(Finding.project_id == project_id)))
    a, b = _sync_findings(
        session,
        findings,
        _existing(
            session, KnowledgeChunk.source_kind == "issue", KnowledgeChunk.project_id == project_id
        ),
    )
    indexed, skipped = indexed + a, skipped + b
    lessons = list(session.exec(select(Lesson).where(Lesson.project_id == project_id)))
    a, b = _sync(
        session,
        [d for d in (lesson_chunk(x) for x in lessons) if d is not None],
        _existing(
            session, KnowledgeChunk.source_kind == "lesson", KnowledgeChunk.project_id == project_id
        ),
    )
    session.flush()
    return {"indexed": indexed + a, "skipped": skipped + b}


def reindex_project(session: Session, project_id: str) -> dict:
    """Rebuild the knowledge index of a whole project.

    Returns:
        {"indexed": int, "skipped": int}: chunks embedded now and chunks left
        as they were because their text had not changed. Both 0 if the
        rebuild failed (the failure is logged, never raised).
    """
    return _guarded(
        session,
        "project",
        project_id,
        lambda: rebuild_project(session, project_id),
        False,
        {"indexed": 0, "skipped": 0},
    )


def _remap(value: object, ids: dict[str, str]) -> object:
    if isinstance(value, str):
        return ids.get(value, value)
    if isinstance(value, list):
        return [_remap(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: _remap(v, ids) for k, v in value.items()}
    return value


def copy_project_chunks(
    session: Session, source_project_id: str, target_project_id: str, ids: dict[str, str]
) -> int:
    """Give a copied project the knowledge chunks of the project it was copied from.

    The source is brought up to date first; its sheet and company document
    chunks are then copied with their embeddings (nothing is embedded
    again) and pointed at the copy's own elements, sheets and documents.
    Issues and lessons are not copied, as the copy starts without them.

    Args:
        session: Open database session (flushed by the function, not committed).
        source_project_id: The project that was copied, e.g. the demo template.
        target_project_id: The new copy.
        ids: Old id to new id for every copied row, as built by `copy_project`.

    Returns:
        The number of chunks the copy now has from the source; 0 if the
        source has none or the copy failed (logged, never raised).
    """

    def work() -> int:
        rebuild_project(session, source_project_id)
        target = session.get(Project, target_project_id)
        rows = session.exec(
            select(KnowledgeChunk).where(
                KnowledgeChunk.project_id == source_project_id,
                col(KnowledgeChunk.source_kind).in_(["element", "company_document"]),
            )
        ).all()
        session.exec(
            delete(KnowledgeChunk).where(
                KnowledgeChunk.project_id == target_project_id,
                col(KnowledgeChunk.source_kind).in_(["element", "company_document"]),
            )
        )
        for row in rows:
            meta = _remap(dict(row.meta or {}), ids)
            draft = ChunkDraft(
                row.source_kind,
                ids.get(row.source_id, row.source_id),
                row.title,
                row.text,
                {k: v for k, v in meta.items() if k != "part"},  # type: ignore[union-attr]
                project_id=target_project_id,
                workspace_id=target.workspace_id if target else None,
                sheet_revision_id=ids.get(row.sheet_revision_id or "", row.sheet_revision_id),
                part=str((row.meta or {}).get("part") or ""),
            )
            _write(session, draft, None, row.embedding, row.embedding_model)
        session.flush()
        return len(rows)

    return _guarded(session, "copy", target_project_id, work, False, 0)
