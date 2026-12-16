"""The one place agent findings are stored, and how findings are shown.

`store_finding()` computes a finding's fingerprint (rule key + the sorted
fingerprints of its evidence elements, or + the sheet number when it has no
elements), updates an existing finding with the same fingerprint instead of
adding a duplicate (R19.6, P3), and never reopens a dismissed one (R9.7, P2).
It only ever touches findings authored by agents, never a person's (R13.6).

`finding_out()` / `findings_out()` return the REST shape `FindingOut`
(apps/web/lib/api/types.ts).

Company citations (`attach_citations`): the company knowledge an issue
cites is kept under the "citations" key of its first evidence item, because
the finding table has no column for it, and comes out as `company_citations`
in `FindingOut` (the evidence items are shown without that key). Storing
the issue again (the next review) replaces its evidence and body, so the
citations always come from the latest review.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, func, select

from agents.config import agent_colour, agent_name
from index.models import (
    Comment,
    CompanyDocument,
    Finding,
    Rule,
    Sheet,
    SheetRevision,
    utcnow,
)
from knowledge.indexing import index_finding


def element_key(
    el_type: str,
    sheet_number: str,
    tag: str | None = None,
    attributes: dict | None = None,
    bbox_pt: list | None = None,
    text: str | None = None,
) -> str:
    """Return a fingerprint for one element that stays the same across runs.

    Tagged elements use type + tag + sheet number (design.md 5.4). Untagged
    ones use what identifies them instead: a dimension its measured tag, a
    title field its field name, a reference its text, anything else its
    position rounded to 20 points.

    Args:
        el_type: e.g. "tag".
        sheet_number: e.g. "A-101".
        tag: The element's tag or mark, e.g. "W3".
        attributes: The element's attributes.
        bbox_pt: The element's box on the page.
        text: The element's text.

    Returns:
        e.g. "tag:W3:A-101".
    """
    attrs = attributes or {}
    mark = tag or attrs.get("mark")
    if mark:
        return f"{el_type}:{str(mark).upper()}:{sheet_number}"
    if el_type == "dimension" and attrs.get("related_tag"):
        return f"dimension:{str(attrs['related_tag']).upper()}:{sheet_number}"
    if el_type == "title_field" and attrs.get("field"):
        return f"title_field:{attrs['field']}:{sheet_number}"
    if el_type == "reference" and (text or attrs.get("target_sheet")):
        ref = text or f"{attrs.get('detail_number', '')}/{attrs.get('target_sheet', '')}"
        return f"reference:{ref.strip().upper()}:{sheet_number}"
    if bbox_pt and len(bbox_pt) == 4:
        return f"{el_type}:{sheet_number}:{round(bbox_pt[0] / 20)}:{round(bbox_pt[1] / 20)}"
    return f"{el_type}:{sheet_number}"


def compute_fingerprint(
    rule_key: str,
    element_keys: list[str],
    sheet_numbers: list[str],
    discriminator: str = "",
) -> str:
    """Return a finding fingerprint (contract 5.5).

    Args:
        rule_key: e.g. "arch-core.tag-has-schedule-row".
        element_keys: Fingerprints of the evidence elements, any order.
        sheet_numbers: Sheets of the evidence; used only when there are no elements.
        discriminator: Extra text separating findings with no elements, e.g. "date".

    Returns:
        A 40-character hex digest.
    """
    parts = [rule_key, *sorted(set(element_keys))]
    if not element_keys:
        parts += sorted(set(sheet_numbers))
    if discriminator:
        parts.append(discriminator)
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


@dataclass
class StoreResult:
    """What `store_finding` did.

    Attributes:
        finding: The stored finding (new or existing).
        created: True when a new finding was added.
        suppressed: True when an existing dismissed finding matched; it was
            left dismissed and not shown as new (R9.7).
    """

    finding: Finding
    created: bool
    suppressed: bool


def store_finding(
    session: Session,
    *,
    project_id: str,
    run_id: str | None,
    author_id: str,
    title: str,
    body: str,
    evidence: list[dict],
    fingerprint: str,
    rule_id: str | None = None,
    rule_key: str | None = None,
    kind: str = "rule",
    severity: str = "check",
    confidence: float = 1.0,
    model_served: str | None = None,
    source_document_id: str | None = None,
    source_page: int | None = None,
    source_quote: str | None = None,
    recommendation: str = "",
) -> StoreResult:
    """Store an agent's finding, or update the matching one.

    Args:
        session: Open database session (flushed, not committed).
        project_id: The project.
        run_id: The run raising it.
        author_id: The agent id, e.g. "architecture".
        title: Short title, e.g. "D4 has no schedule row".
        body: Explanation that states what was found and where.
        evidence: Evidence items; at least one, each on an existing sheet revision.
        fingerprint: From `compute_fingerprint`.
        rule_id: The rule it came from, if it came from a stored rule.
        rule_key: The rule key, e.g. "arch-core.tag-has-schedule-row" or
            "cross-discipline.mismatch".
        kind: "rule", "mismatch", "review_needed" or "possible_effect".
        severity: "info", "check" or "warning".
        confidence: 0 to 1; below 0.5 is shown as low confidence.
        model_served: The model that judged it, for judged rules.
        source_document_id: The company document it quotes, if any.
        source_page: The page of that document.
        source_quote: The passage quoted word for word.
        recommendation: A suggested next step for a person, e.g. "Add a row
            for D4 to the door schedule."; "" when there is none.

    Returns:
        What happened: created, updated, or suppressed because dismissed. A
        new finding gets the project's next issue number.

    Raises:
        ValueError: If `evidence` is empty or names no sheet revision (P1).
    """
    if not evidence or not all(e.get("sheet_revision_id") for e in evidence):
        raise ValueError("a finding needs at least one evidence item on a sheet revision")
    existing = session.exec(
        select(Finding).where(
            Finding.project_id == project_id,
            Finding.fingerprint == fingerprint,
            Finding.author_kind == "agent",
        )
    ).first()
    if existing is not None:
        if existing.status == "dismissed":
            return StoreResult(existing, created=False, suppressed=True)
        # Same problem found again: refresh what it says and where, keep its
        # status, comments and id (R19.6).
        existing.run_id = run_id
        existing.title = title
        existing.body = body
        existing.evidence = list(evidence)
        existing.recommendation = recommendation or existing.recommendation
        existing.confidence = confidence
        existing.severity = severity
        existing.model_served = model_served or existing.model_served
        existing.updated_at = utcnow()
        session.add(existing)
        session.flush()
        index_finding(session, existing.id)  # keep the knowledge search in step; never raises
        return StoreResult(existing, created=False, suppressed=False)
    finding = Finding(
        project_id=project_id,
        run_id=run_id,
        author_kind="agent",
        author_id=author_id,
        rule_id=rule_id,
        rule_key=rule_key,
        kind=kind,
        title=title,
        body=body,
        evidence=list(evidence),
        severity=severity,
        confidence=confidence,
        model_served=model_served,
        fingerprint=fingerprint,
        source_document_id=source_document_id,
        source_page=source_page,
        source_quote=source_quote,
        recommendation=recommendation or None,
        number=next_issue_number(session, project_id),
    )
    session.add(finding)
    session.flush()
    index_finding(session, finding.id)  # make the issue searchable; never raises
    return StoreResult(finding, created=True, suppressed=False)


NO_LONGER_FOUND = "review: no longer found"
"""`status_by` of an issue a later run of its lookup rule did not find again."""
REPLACED = "review: replaced by a newer reading"
"""`status_by` of a judged issue the same rule raised again on the same sheet."""


def resolve_no_longer_found(
    session: Session,
    *,
    project_id: str,
    author_id: str,
    rule_key: str,
    checked: set[str],
    found: set[str],
    reason: str = NO_LONGER_FOUND,
) -> int:
    """Resolve the open issues a lookup rule raised before but did not raise this time.

    A lookup rule is exact code over the element index, so when it runs again
    over the same sheets and does not find an issue, the issue is gone: the
    drawing changed, the sheet was read again, or the rule was corrected. Only
    issues resting wholly on sheets this run checked are resolved; a person's
    issues, dismissed ones and judged rules' issues are never touched (a model
    may answer differently from run to run). Resolved, not deleted: the issue
    stays under "All" with its comments.

    Args:
        session: Open database session (flushed, not committed).
        project_id: The project.
        author_id: The agent that ran the rule, e.g. "architecture".
        rule_key: The lookup rule, e.g. "arch-core.reference-resolves".
        checked: Sheet revision ids the rule ran on this time.
        found: Fingerprints of every issue it found this time, stored or not.
        reason: Recorded as `status_by`, e.g. `NO_LONGER_FOUND`.

    Returns:
        How many issues were resolved.
    """
    open_issues = session.exec(
        select(Finding).where(
            Finding.project_id == project_id,
            Finding.author_kind == "agent",
            Finding.author_id == author_id,
            Finding.rule_key == rule_key,
            Finding.status == "open",
        )
    ).all()
    resolved = 0
    for f in open_issues:
        if f.fingerprint in found:
            continue
        sheets = {e.get("sheet_revision_id") for e in (f.evidence or [])}
        if not sheets or not sheets <= checked:
            continue  # it rests on a sheet this run did not look at
        f.status, f.status_by, f.status_at = "resolved", reason, utcnow()
        f.updated_at = utcnow()
        session.add(f)
        resolved += 1
    if resolved:
        session.flush()
    return resolved


def next_issue_number(session: Session, project_id: str) -> int:
    """Return the next issue number in a project: 1, 2, 3, ... in order of creation.

    Args:
        session: Open database session.
        project_id: The project.

    Returns:
        One more than the highest number used so far; 1 for the first issue.
    """
    highest = session.exec(
        select(func.max(Finding.number)).where(Finding.project_id == project_id)
    ).one()
    return int(highest or 0) + 1


def attach_citations(finding: Finding, citations: list[dict]) -> None:
    """Store the company knowledge an issue cites with the issue.

    Args:
        finding: The stored issue (it has at least one evidence item).
        citations: Company citations, e.g. from
            `knowledge.company_context.FindingCitations.for_kinds`: each with
            entity_id, entity_type, name, status, confirmed, document_id,
            document, page, line, quote and label.

    Returns:
        None. The citations replace any the issue had. They are shown in
        their own sections ("Raised before", "Requirements"), so the body
        stays the finding itself; a citation paragraph an older version
        added to the body is removed. The caller adds and flushes the row.
    """
    from knowledge.company_context import citations_text

    evidence = [dict(e) for e in finding.evidence or []]
    if not evidence:
        return
    before = citations_text(cited_on(finding))
    evidence[0]["citations"] = [dict(c) for c in citations]
    finding.evidence = evidence  # a new list, so the JSON column is saved
    paragraphs = [p for p in (finding.body or "").split("\n\n") if not before or p != before]
    finding.body = "\n\n".join(paragraphs)


def cited_on(finding: Finding) -> list[dict]:
    """Return the company citations stored with an issue; empty if none."""
    first = (finding.evidence or [{}])[0] or {}
    return list(first.get("citations") or [])


def evidence_item(
    sheet_revision_id: str,
    bbox_pt: list,
    *,
    element_id: str | None = None,
    bbox_mm: list | None = None,
    quote: str | None = None,
    label: str | None = None,
) -> dict:
    """Return one evidence item in the stored shape (`EvidenceItem`)."""
    return {
        "sheet_revision_id": sheet_revision_id,
        "bbox_pt": [float(v) for v in bbox_pt] if bbox_pt else [0.0, 0.0, 0.0, 0.0],
        "bbox_mm": [float(v) for v in bbox_mm] if bbox_mm else None,
        "element_id": element_id,
        "quote": quote,
        "label": label,
    }


def findings_out(session: Session, findings: list[Finding]) -> list[dict]:
    """Return findings in the REST shape `FindingOut`, in the order given.

    Args:
        session: Open database session.
        findings: The findings to show.

    Returns:
        One dict per finding. Empty if `findings` is empty.
    """
    if not findings:
        return []
    ids = [f.id for f in findings]
    counts = dict(
        session.exec(
            select(Comment.finding_id, func.count(Comment.id))
            .where(Comment.finding_id.in_(ids))  # type: ignore[attr-defined]
            .group_by(Comment.finding_id)
        ).all()
    )
    rule_ids = {f.rule_id for f in findings if f.rule_id}
    rules = (
        {r.id: r for r in session.exec(select(Rule).where(Rule.id.in_(rule_ids)))}  # type: ignore[attr-defined]
        if rule_ids
        else {}
    )
    doc_ids = {f.source_document_id for f in findings if f.source_document_id}
    docs = (
        {
            d.id: d
            for d in session.exec(select(CompanyDocument).where(CompanyDocument.id.in_(doc_ids)))
        }  # type: ignore[attr-defined]
        if doc_ids
        else {}
    )
    out = [
        _one(
            f, counts.get(f.id, 0), rules.get(f.rule_id or ""), docs.get(f.source_document_id or "")
        )
        for f in findings
    ]
    authors = _inspector_authors(session, findings)
    for item in out:
        if item["author_id"] in authors:
            item["author_name"], item["colour"] = authors[item["author_id"]]
    return out


def _inspector_authors(session: Session, findings: list[Finding]) -> dict[str, tuple[str, str]]:
    """Return {inspector key: (title, colour)} for the inspector authors of findings.

    An inspector's author id is its key, "inspector.<document id>.<n>"; its
    name is the topic title of the document it came from and its colour is
    the one the Inspectors panel shows, so its issues read and pin like any
    agent's.
    """
    from inspectors.specs import COLOURS, derive_inspectors

    keys = {
        f.author_id
        for f in findings
        if f.author_kind == "agent" and (f.author_id or "").startswith("inspector.")
    }
    doc_ids = {k.split(".")[1] for k in keys if len(k.split(".")) > 1}
    if not doc_ids:
        return {}
    docs = session.exec(
        select(CompanyDocument).where(CompanyDocument.id.in_(list(doc_ids)))  # type: ignore[attr-defined]
    ).all()
    out: dict[str, tuple[str, str]] = {}
    for doc in docs:
        specs = derive_inspectors(doc.text_pages or [], doc.id, doc.file_name)
        for i, spec in enumerate(specs):
            out[spec.key] = (spec.title, COLOURS[i % len(COLOURS)])
    return out


def finding_out(session: Session, finding: Finding) -> dict:
    """Return one finding in the REST shape `FindingOut`."""
    return findings_out(session, [finding])[0]


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _one(f: Finding, comment_count: int, rule: Rule | None, doc: CompanyDocument | None) -> dict:
    return {
        "id": f.id,
        "project_id": f.project_id,
        "run_id": f.run_id,
        "author_kind": f.author_kind,
        "author_id": f.author_id,
        "author_name": agent_name(f.author_kind, f.author_id),
        "colour": agent_colour(f.author_kind, f.author_id),
        "rule_id": f.rule_id,
        "rule_key": f.rule_key,
        "rule_text": rule.text if rule else None,
        "kind": f.kind,
        "title": f.title,
        "body": f.body,
        "evidence": [{k: v for k, v in e.items() if k != "citations"} for e in f.evidence or []],
        # Company knowledge the issue cites (see `attach_citations`); [] when none.
        "company_citations": cited_on(f),
        "severity": f.severity,
        "confidence": f.confidence,
        "low_confidence": f.confidence < 0.5,
        "status": f.status,
        "status_by": f.status_by,
        "status_at": _iso(f.status_at),
        "model_served": f.model_served,
        "number": f.number,
        "recommendation": f.recommendation,
        "assignee": f.assignee,
        "feedback": f.feedback,
        "source_document_id": f.source_document_id,
        "source_document_name": doc.file_name if doc else None,
        "source_page": f.source_page,
        "source_quote": f.source_quote,
        "notice_id": f.notice_id,
        "notice_status": f.notice_status,
        "comment_count": comment_count,
        "created_at": _iso(f.created_at),
        "updated_at": _iso(f.updated_at),
    }


def sheet_numbers_by_revision(session: Session, revision_ids: set[str]) -> dict[str, str]:
    """Return sheet revision id to sheet number, e.g. {"3f2a...": "A-101"}.

    Args:
        session: Open database session.
        revision_ids: The sheet revisions to name.

    Returns:
        Only revisions that belong to a sheet. Empty if none do.
    """
    if not revision_ids:
        return {}
    rows = session.exec(
        select(SheetRevision.id, Sheet.sheet_number)
        .join(Sheet, Sheet.id == SheetRevision.sheet_id)  # type: ignore[arg-type]
        .where(SheetRevision.id.in_(revision_ids))  # type: ignore[attr-defined]
    ).all()
    return {rid: number for rid, number in rows}
