"""Findings, comments and the CSV export (contract 3.2; R9, R14.7, R21.3)."""

from __future__ import annotations

import csv
import io
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from agents.config import agent_name
from auth.access import require_finding, require_project
from db import get_session
from index.models import Comment, Finding, Project, Rule, SheetRevision, utcnow
from knowledge.indexing import index_finding
from rules.findings_store import (
    evidence_item,
    finding_out,
    findings_out,
    next_issue_number,
    sheet_numbers_by_revision,
)

router = APIRouter(tags=["findings"])
SessionDep = Annotated[Session, Depends(get_session)]


class EvidenceIn(BaseModel):
    """One evidence location for a hand-placed pin."""

    sheet_revision_id: str
    bbox_pt: list[float] = Field(min_length=4, max_length=4)
    bbox_mm: list[float] | None = None
    element_id: str | None = None
    quote: str | None = None
    label: str | None = None


class FindingIn(BaseModel):
    """A finding placed by a person (R9.6)."""

    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=5000)
    evidence: list[EvidenceIn] = Field(min_length=1)
    author_name: str = Field(min_length=1, max_length=80)


class FindingPatch(BaseModel):
    """A triage change: status (R9.4), who it is assigned to, or feedback on it.

    Only the fields sent are changed. `disable_rule` also disables the
    finding's rule (R14.7). An empty `assignee` or `feedback` clears it.
    """

    status: Literal["open", "resolved", "dismissed"] | None = None
    status_by: str = Field(default="", max_length=80)
    disable_rule: bool = False
    assignee: str | None = Field(default=None, max_length=80)
    feedback: Literal["up", "down", ""] | None = None


class CommentIn(BaseModel):
    """A comment on a finding (R9.5)."""

    author_name: str = Field(min_length=1, max_length=80)
    body: str = Field(min_length=1, max_length=5000)


def _project(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, detail="Project not found.")
    return project


def _finding(session: Session, finding_id: str) -> Finding:
    finding = session.get(Finding, finding_id)
    if finding is None:
        raise HTTPException(404, detail="Finding not found.")
    return finding


@router.get("/projects/{project_id}/findings", dependencies=[Depends(require_project)])
def list_findings(
    project_id: str,
    session: SessionDep,
    include_low_confidence: Annotated[bool, Query()] = False,
    status: Annotated[str | None, Query()] = None,
) -> list[dict]:
    """Return a project's findings, newest first.

    Low-confidence findings (below 0.5) are left out unless asked for (R21.3).

    Args:
        project_id: The project.
        include_low_confidence: Include findings with confidence below 0.5.
        status: Only this status, e.g. "open"; all statuses when empty.
        session: Database session.

    Returns:
        `FindingOut[]`, newest first. Empty if there are none.

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    _project(session, project_id)
    query = select(Finding).where(Finding.project_id == project_id)
    if status:
        query = query.where(Finding.status == status)
    if not include_low_confidence:
        query = query.where(Finding.confidence >= 0.5)
    rows = list(session.exec(query.order_by(Finding.created_at.desc())))  # type: ignore[attr-defined]
    return findings_out(session, rows)


@router.post("/projects/{project_id}/findings", dependencies=[Depends(require_project)])
def create_finding(project_id: str, body: FindingIn, session: SessionDep) -> dict:
    """Store a finding placed by a person; it is authored by that person (R9.6).

    Args:
        project_id: The project.
        body: Title, explanation, evidence and the person's display name.
        session: Database session.

    Returns:
        The new `FindingOut`.

    Raises:
        HTTPException: 404 if the project does not exist; 400 if an evidence
            item names a sheet revision outside the project (P1).
    """
    _project(session, project_id)
    rev_ids = {e.sheet_revision_id for e in body.evidence}
    found = {
        r.id
        for r in session.exec(
            select(SheetRevision).where(
                SheetRevision.id.in_(rev_ids), SheetRevision.project_id == project_id
            )  # type: ignore[attr-defined]
        )
    }
    if found != rev_ids:
        raise HTTPException(400, detail="Each pin must be on a sheet of this project.")
    finding = Finding(
        project_id=project_id,
        author_kind="user",
        author_id=body.author_name.strip(),
        kind="manual",
        title=body.title.strip(),
        body=body.body.strip(),
        evidence=[
            evidence_item(
                e.sheet_revision_id,
                e.bbox_pt,
                element_id=e.element_id,
                bbox_mm=e.bbox_mm,
                quote=e.quote,
                label=e.label,
            )
            for e in body.evidence
        ],
        confidence=1.0,
        fingerprint="",
        number=next_issue_number(session, project_id),
    )
    session.add(finding)
    session.commit()
    # Keep the knowledge search in step; a failure is logged there, never raised.
    index_finding(session, finding.id, commit=True)
    session.refresh(finding)
    return finding_out(session, finding)


@router.patch("/findings/{finding_id}", dependencies=[Depends(require_finding)])
def update_finding(finding_id: str, body: FindingPatch, session: SessionDep) -> dict:
    """Triage a finding: change its status (recording who and when), assign it, or rate it (R9.4).

    A dismissed agent finding stays dismissed in later runs (R9.7). With
    `disable_rule`, the finding's rule is disabled so later runs skip it (R14.7).

    Args:
        finding_id: The finding.
        body: New status, who changed it, and whether to disable the rule.
        session: Database session.

    Returns:
        The updated `FindingOut`.

    Raises:
        HTTPException: 404 if the finding does not exist; 400 if
            `disable_rule` is set on a finding that came from no rule, or a
            status is sent without `status_by`.
    """
    finding = _finding(session, finding_id)
    if body.disable_rule:
        rule = session.get(Rule, finding.rule_id) if finding.rule_id else None
        if rule is None:
            raise HTTPException(
                400, detail="This finding did not come from a rule, so there is no rule to disable."
            )
        rule.enabled = False
        session.add(rule)
    if body.status is not None:
        if not body.status_by.strip():
            raise HTTPException(400, detail="Say who is changing the status.")
        finding.status = body.status
        finding.status_by = body.status_by.strip()
        finding.status_at = utcnow()
    if body.assignee is not None:
        finding.assignee = body.assignee.strip() or None
    if body.feedback is not None:
        finding.feedback = body.feedback or None
    finding.updated_at = utcnow()
    session.add(finding)
    session.commit()
    # Keep the knowledge search in step; a failure is logged there, never raised.
    index_finding(session, finding.id, commit=True)
    session.refresh(finding)
    return finding_out(session, finding)


def _comment_out(c: Comment) -> dict:
    return {
        "id": c.id,
        "finding_id": c.finding_id,
        "author_name": c.author_name,
        "body": c.body,
        "created_at": c.created_at.isoformat(),
    }


@router.get("/findings/{finding_id}/comments", dependencies=[Depends(require_finding)])
def list_comments(finding_id: str, session: SessionDep) -> list[dict]:
    """Return a finding's comments, oldest first; empty if there are none.

    Raises:
        HTTPException: 404 if the finding does not exist.
    """
    _finding(session, finding_id)
    rows = session.exec(
        select(Comment).where(Comment.finding_id == finding_id).order_by(Comment.created_at)
    )
    return [_comment_out(c) for c in rows]


@router.post("/findings/{finding_id}/comments", dependencies=[Depends(require_finding)])
def add_comment(finding_id: str, body: CommentIn, session: SessionDep) -> dict:
    """Add a comment to a finding's thread with the person's display name (R9.5).

    Raises:
        HTTPException: 404 if the finding does not exist.
    """
    finding = _finding(session, finding_id)
    comment = Comment(
        finding_id=finding.id, author_name=body.author_name.strip(), body=body.body.strip()
    )
    session.add(comment)
    session.commit()
    # A closed issue's search text quotes its last comment.
    index_finding(session, finding.id, commit=True)
    session.refresh(comment)
    return _comment_out(comment)


def _location(ev: dict, numbers: dict[str, str]) -> str:
    sheet = numbers.get(ev.get("sheet_revision_id", ""), "?")
    label = ev.get("label") or ""
    mm = ev.get("bbox_mm")
    if mm and len(mm) == 4:
        where = f"x {round((mm[0] + mm[2]) / 2)} mm, y {round((mm[1] + mm[3]) / 2)} mm"
    else:
        pt = ev.get("bbox_pt") or [0, 0, 0, 0]
        where = f"page x {round((pt[0] + pt[2]) / 2)} pt, y {round((pt[1] + pt[3]) / 2)} pt"
    return f"{sheet} {label} ({where})".replace("  ", " ")


@router.get("/projects/{project_id}/findings.csv", dependencies=[Depends(require_project)])
def export_csv(project_id: str, session: SessionDep) -> Response:
    """Download every finding as CSV: sheet, location, author, status, title, explanation (R9.8).

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    project = _project(session, project_id)
    rows = list(
        session.exec(
            select(Finding).where(Finding.project_id == project_id).order_by(Finding.created_at)
        )
    )
    numbers = sheet_numbers_by_revision(
        session, {e.get("sheet_revision_id", "") for f in rows for e in f.evidence or []}
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["issue", "sheet", "location", "author", "status", "assigned to", "title", "explanation"]
    )
    for f in rows:
        evidence = f.evidence or []
        sheets = "; ".join(
            dict.fromkeys(numbers.get(e.get("sheet_revision_id", ""), "?") for e in evidence)
        )
        locations = "; ".join(_location(e, numbers) for e in evidence)
        writer.writerow(
            [
                f.number or "",
                sheets,
                locations,
                agent_name(f.author_kind, f.author_id),
                f.status,
                f.assignee or "",
                f.title,
                f.body,
            ]
        )
    safe = (
        "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in project.name)[:40] or "findings"
    )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{safe}-findings.csv"'},
    )
