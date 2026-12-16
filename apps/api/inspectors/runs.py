"""Inspector runs kept in memory for the live panel to poll.

A run started from the API is an asyncio task in this process. Its state,
which inspector is scanning which sheet and what has been found so far, is
held here between polls; the issues themselves are stored in the database as
each sheet is finished (`inspectors.runner`), so a restart loses only the
live view, not the issues. Runs are kept for the life of the process.

`start_run()` builds the team from the document and starts the task;
`apply_event()` folds the runner's progress events into the state the panel
reads with `to_dict()`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlmodel import Session, col, select

from db import session_scope
from index.models import CompanyDocument
from inspectors.runner import run_inspectors, sheets_in_scope
from inspectors.specs import COLOURS, derive_inspectors
from knowledge.company_context import company_scope

log = logging.getLogger("drc.inspectors")


_runs: dict[str, InspectorRunState] = {}
_tasks: set[asyncio.Task] = set()


@dataclass
class InspectorRunState:
    """One live or finished inspector run, as the panel sees it.

    Attributes:
        id: 32 random hex characters.
        project_id: The project inspected.
        document_id: The uploaded document whose topics are the inspectors.
        document_name: Its file name.
        sheets: The sheet numbers inspected.
        inspectors: One entry per inspector: key, title, colour, status
            ("waiting", "scanning", "done", "stopped" or "failed"),
            current_sheet, sheets_total, sheets_done, findings, rejected,
            seconds and summary.
        findings: The issues stored so far, in `FindingOut` shape.
        status: "running", "finished" or "failed".
        reason: Why nothing ran or why it failed; empty otherwise.
        rejected: Findings the referee dropped so far.
        started_at: ISO 8601 UTC.
        finished_at: ISO 8601 UTC when it ended; None while running.
    """

    id: str
    project_id: str
    document_id: str
    document_name: str
    sheets: list[str]
    inspectors: list[dict] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    status: str = "running"
    reason: str = ""
    rejected: int = 0
    started_at: str = field(default_factory=lambda: _now())
    finished_at: str | None = None

    def to_dict(self) -> dict:
        """Return the state as JSON for the panel."""
        return {
            "id": self.id,
            "project_id": self.project_id,
            "document_id": self.document_id,
            "document_name": self.document_name,
            "status": self.status,
            "reason": self.reason,
            "sheets": list(self.sheets),
            "inspectors": [dict(i) for i in self.inspectors],
            "findings": list(self.findings),
            "rejected": self.rejected,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


def _now() -> str:
    return datetime.now(UTC).isoformat()


def inspector_documents(session: Session, project_id: str) -> list[dict]:
    """List the project's ready documents that give inspectors, with their topics.

    Args:
        session: Open database session.
        project_id: The project whose company documents to list.

    Returns:
        One entry per document that has at least one topic: {"document_id",
        "file_name", "kind", "inspectors": [{"key", "title", "passages"}]},
        newest first. Empty when the project has no such document.
    """
    scope = company_scope(session, project_id=project_id)
    if not scope.documents:
        return []
    docs = session.exec(
        select(CompanyDocument).where(col(CompanyDocument.id).in_(list(scope.documents)))
    ).all()
    out = []
    for doc in sorted(docs, key=lambda d: d.created_at, reverse=True):
        if doc.status != "ready" or not doc.text_pages:
            continue
        specs = derive_inspectors(doc.text_pages, doc.id, doc.file_name)
        if specs:
            out.append(
                {
                    "document_id": doc.id,
                    "file_name": doc.file_name,
                    "kind": doc.kind,
                    "inspectors": [
                        {"key": s.key, "title": s.title, "passages": len(s.passages)}
                        for s in specs
                    ],
                }
            )
    return out


def start_run(
    project_id: str,
    document_id: str,
    *,
    disciplines: list[str] | None = None,
    sheet_revision_ids: list[str] | None = None,
    concurrency: int = 4,
) -> InspectorRunState:
    """Build a document's inspector team and start it over the project's sheets.

    Args:
        project_id: The project to inspect.
        document_id: The company document whose topics are the inspectors.
        disciplines: Only sheets of these disciplines; every discipline when None.
        sheet_revision_ids: Only these sheet revisions; every current read sheet when None.
        concurrency: Inspectors running at the same time, e.g. 4.

    Returns:
        The run state at the start, status "running".

    Raises:
        LookupError: If the document does not exist.
    """
    with session_scope() as session:
        doc = session.get(CompanyDocument, document_id)
        if doc is None:
            raise LookupError("No company document with that id.")
        pages = [dict(p) for p in (doc.text_pages or [])]
        doc_id, doc_name = doc.id, doc.file_name
        specs = derive_inspectors(pages, doc_id, doc_name)
        sheets = sheets_in_scope(session, project_id, disciplines, sheet_revision_ids)
    state = InspectorRunState(
        id=new_run_id(),
        project_id=project_id,
        document_id=doc_id,
        document_name=doc_name,
        sheets=[s.sheet_number for s in sheets],
        inspectors=[
            {
                "key": spec.key,
                "title": spec.title,
                "colour": COLOURS[i % len(COLOURS)],
                "status": "waiting",
                "current_sheet": None,
                "sheets_total": len(sheets),
                "sheets_done": 0,
                "findings": 0,
                "rejected": 0,
                "seconds": 0.0,
                "summary": "",
            }
            for i, spec in enumerate(specs)
        ],
    )
    _runs[state.id] = state
    task = asyncio.create_task(
        _drive(state, disciplines=disciplines, sheet_revision_ids=sheet_revision_ids,
               concurrency=concurrency)
    )
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return state


async def _drive(
    state: InspectorRunState,
    *,
    disciplines: list[str] | None,
    sheet_revision_ids: list[str] | None,
    concurrency: int,
) -> None:
    started = time.monotonic()
    try:
        report = await run_inspectors(
            state.project_id,
            state.document_id,
            disciplines=disciplines,
            sheet_revision_ids=sheet_revision_ids,
            concurrency=concurrency,
            on_event=lambda event: apply_event(state, event),
        )
    except Exception as exc:  # noqa: BLE001 - reported on the run, never raised into the server
        log.exception("inspector run %s failed", state.id)
        state.status, state.reason = "failed", type(exc).__name__
    else:
        state.reason = report.reason
        state.rejected = report.rejected
        state.status = "failed" if report.reason else "finished"
        if report.reason:
            # Nothing ran (no model key, nothing to inspect): say so on each inspector.
            for inspector in state.inspectors:
                if inspector["status"] == "waiting":
                    inspector["status"] = "failed"
    state.finished_at = _now()
    log.info(
        "inspector run %s %s in %.1fs: %d findings",
        state.id,
        state.status,
        time.monotonic() - started,
        len(state.findings),
    )


def apply_event(state: InspectorRunState, event: dict) -> None:
    """Fold one runner progress event into a run's state.

    Args:
        state: The run's state, changed in place.
        event: An event from `inspectors.runner.run_inspectors`: "inspector.started",
            "inspector.finding" or "inspector.finished".
    """
    inspector = next((i for i in state.inspectors if i["key"] == event.get("inspector")), None)
    kind = event.get("type")
    if inspector is not None:
        if kind == "inspector.started":
            inspector["status"] = "scanning"
            inspector["current_sheet"] = event.get("sheet")
        elif kind == "inspector.finished":
            inspector["sheets_done"] += 1
            inspector["findings"] += int(event.get("findings") or 0)
            inspector["rejected"] += int(event.get("rejected") or 0)
            inspector["seconds"] = round(inspector["seconds"] + float(event.get("seconds") or 0), 1)
            inspector["current_sheet"] = None
            status = event.get("status")
            inspector["status"] = "done" if status == "finished" else (status or "failed")
    if kind == "inspector.finding" and isinstance(event.get("finding"), dict):
        state.findings.append(event["finding"])


def get_run(run_id: str) -> InspectorRunState | None:
    """Return a run's state, or None when this process has no such run."""
    return _runs.get(run_id)


def latest_run(project_id: str) -> InspectorRunState | None:
    """Return the newest run started for a project in this process, or None."""
    mine = [r for r in _runs.values() if r.project_id == project_id]
    return max(mine, key=lambda r: r.started_at) if mine else None


def clear() -> None:
    """Forget every run; for tests."""
    _runs.clear()


def new_run_id() -> str:
    """Return a new run id: 32 random hex characters, like every other id."""
    import uuid

    return uuid.uuid4().hex
