"""Draft notices to consultants (R18). The system never sends them (R18.5, P5).

A notice is stored with status "draft"; the user edits it and approves or
discards it in the `notice_review` step (`PATCH /notices/{id}`), then copies
it or opens it in their own email program. Approving or discarding records
the outcome on the notice's findings (R18.6). There is deliberately no
function, tool or endpoint that transmits a notice anywhere.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from sqlmodel import Session, select

from index.models import Finding, Notice, utcnow

SIGN_OFF = "Drafted by Design Review Canvas for review. Please check before relying on it."


@dataclass
class NoticeItem:
    """One change that affects the consultant, for the notice text.

    Attributes:
        changed: e.g. "Window W3: width 1200 -> 1800".
        where: e.g. "A-501 window schedule; A-101 grid B-C/2".
        affects: e.g. "lintel L3 on S-501, scheduled for a 1200 opening".
        finding_ids: The findings this item comes from.
    """

    changed: str
    where: str
    affects: str
    finding_ids: list[str] = field(default_factory=list)


def findings_link(project_id: str, finding_ids: list[str]) -> str:
    """Return a link that opens the project with these findings selected."""
    base = os.environ.get("PUBLIC_WEB_URL", "http://localhost:3000").rstrip("/")
    return f"{base}/p/{project_id}?findings={','.join(finding_ids)}"


def notice_text(
    project_id: str,
    changed_sheets: list[tuple[str, str | None, str | None]],
    affected_sheets: list[str],
    items: list[NoticeItem],
    finding_ids: list[str],
) -> tuple[str, str]:
    """Write a notice's subject and body in the form of design.md 9.4.

    Args:
        project_id: The project, for the link.
        changed_sheets: (sheet number, old revision, new revision), e.g. [("A-101", "A", "B")].
        affected_sheets: Sheets of the consultant that are affected, e.g. ["S-501"].
        items: The changes and what they affect.
        finding_ids: All findings the notice covers.

    Returns:
        (subject, body).
    """
    first = changed_sheets[0] if changed_sheets else ("the drawings", None, None)
    affected = ", ".join(affected_sheets) or "your drawings"
    subject = f"{first[0]} rev {first[2] or '?'}: change affecting {affected}"
    lines = []
    for number, old, new in changed_sheets:
        lines.append(f"Sheet {number} was revised from {old or '?'} to {new or '?'}.")
    lines.append("")
    lines.append("Changes that affect your drawings:")
    for i, item in enumerate(items, start=1):
        where = f" ({item.where})" if item.where else ""
        lines.append(f"{i}. {item.changed}{where}.")
        lines.append(f"   Affects: {item.affects}.")
    lines.append("")
    lines.append(f"View on the canvas: {findings_link(project_id, finding_ids)}")
    lines.append("")
    lines.append(SIGN_OFF)
    return subject, "\n".join(lines)


def save_notice(
    session: Session,
    *,
    project_id: str,
    run_id: str | None,
    to_discipline: str,
    subject: str,
    body: str,
    finding_ids: list[str],
) -> tuple[Notice, bool]:
    """Store a draft notice, or return the existing one for the same findings.

    A notice covering exactly the same findings for the same discipline is
    reused, so running a check twice does not draft it twice; a draft's text
    is refreshed, an approved or discarded notice is left as the user left it.

    Args:
        session: Open database session (flushed, not committed).
        project_id: The project.
        run_id: The run that drafted it.
        to_discipline: e.g. "structural".
        subject: The subject line.
        body: The text.
        finding_ids: The findings it covers.

    Returns:
        (notice, created) where created is False when an existing one was reused.
    """
    wanted = sorted(set(finding_ids))
    for existing in session.exec(
        select(Notice).where(Notice.project_id == project_id, Notice.to_discipline == to_discipline)
    ):
        if sorted(set(existing.finding_ids or [])) == wanted:
            if existing.status == "draft":
                existing.subject, existing.body, existing.run_id = subject, body, run_id
                existing.updated_at = utcnow()
                session.add(existing)
                session.flush()
            return existing, False
    notice = Notice(
        project_id=project_id,
        run_id=run_id,
        to_discipline=to_discipline,
        subject=subject,
        body=body,
        status="draft",
        finding_ids=wanted,
    )
    session.add(notice)
    session.flush()
    # Only agents' findings record the notice; a person's finding is never changed (R13.6).
    for f in session.exec(select(Finding).where(Finding.id.in_(wanted))):  # type: ignore[attr-defined]
        if f.author_kind != "agent":
            continue
        f.notice_id = notice.id
        f.notice_status = "draft"
        session.add(f)
    session.flush()
    return notice, True


def draft_notice_from_findings(
    session: Session,
    project_id: str,
    finding_ids: list[str],
    to_discipline: str,
    run_id: str | None = None,
) -> Notice:
    """Draft a notice listing chosen findings (the coordinator's `draft_notice` tool).

    Args:
        session: Open database session (flushed, not committed).
        project_id: The project.
        finding_ids: Findings to include; ids from other projects are ignored.
        to_discipline: Who it is for, e.g. "structural".
        run_id: The run, if any.

    Returns:
        The draft notice (or the existing one for the same findings).

    Raises:
        ValueError: If none of the findings belong to the project.
    """
    findings = list(
        session.exec(
            select(Finding).where(Finding.project_id == project_id, Finding.id.in_(finding_ids))  # type: ignore[attr-defined]
        )
    )
    if not findings:
        raise ValueError("none of those findings are in this project")
    ids = [f.id for f in findings]
    lines = ["Items for your review from the drawing set:", ""]
    for i, f in enumerate(findings, start=1):
        lines.append(f"{i}. {f.title}")
        lines.append(f"   {f.body}")
    lines += ["", f"View on the canvas: {findings_link(project_id, ids)}", "", SIGN_OFF]
    plural = "s" if len(findings) != 1 else ""
    subject = f"Drawing review: {len(findings)} item{plural} for {to_discipline}"
    notice, _ = save_notice(
        session,
        project_id=project_id,
        run_id=run_id,
        to_discipline=to_discipline,
        subject=subject,
        body="\n".join(lines),
        finding_ids=ids,
    )
    return notice


def notice_out(notice: Notice) -> dict:
    """Return a notice in the REST shape `NoticeOut`."""
    return {
        "id": notice.id,
        "project_id": notice.project_id,
        "run_id": notice.run_id,
        "to_discipline": notice.to_discipline,
        "subject": notice.subject,
        "body": notice.body,
        "status": notice.status,
        "finding_ids": list(notice.finding_ids or []),
        "created_at": notice.created_at.isoformat(),
        "updated_at": notice.updated_at.isoformat(),
    }


def set_notice_status(session: Session, notice: Notice, status: str) -> list[Finding]:
    """Record a notice's approval or discard on the notice and its findings (R18.6).

    Args:
        session: Open database session (flushed, not committed).
        notice: The notice.
        status: "draft", "approved" or "discarded".

    Returns:
        The findings that were updated. Empty if the notice covers none.

    Raises:
        ValueError: If `status` is not one of the three values.
    """
    if status not in ("draft", "approved", "discarded"):
        raise ValueError("status must be draft, approved or discarded")
    notice.status = status
    notice.updated_at = utcnow()
    session.add(notice)
    ids = list(notice.finding_ids or [])
    findings = list(session.exec(select(Finding).where(Finding.id.in_(ids)))) if ids else []  # type: ignore[attr-defined]
    for f in findings:
        f.notice_id = notice.id
        f.notice_status = status
        f.updated_at = utcnow()
        session.add(f)
    session.flush()
    return findings
