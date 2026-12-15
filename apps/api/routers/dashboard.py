"""Dashboards for a workspace and for one project (contract-v2 section 1).

`GET /workspaces/{id}/dashboard` and `GET /projects/{id}/dashboard` return
the same `Dashboard` shape (`apps/web/lib/api/types.ts`), computed on request
from the tables that already exist: no dashboard table, no cache.

How the numbers are made:
    - Counts, groupings and the two time series are SQL aggregates that run
      the same on Postgres and SQLite (about 20 small queries per request).
    - One part is not a SQL aggregate: `issues_by_sheet`. An issue's sheets
      are inside its `evidence` list (JSON), so that list is read for every
      issue in scope and counted here. Its cost grows with the number of
      issues.
    - `issues` of a review comes from the report stored when the run ended,
      because a later run that finds the same issue again takes it over.

Honest limits a reader should know:
    - Days are the viewer's local days when `tz` is given, else UTC days.
    - `model_usage` counts model requests made inside a review run. Chat
      turns and rule compilation record no project, so they are not counted.
    - Who uploaded a file, approved a notice or accepted a lesson is not
      recorded, so those activity lines have no actor.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_
from sqlmodel import Session, col, select

from agents.config import PEOPLE_COLOUR, agent_colour, agent_name
from auth.access import require_project, require_workspace
from db import get_session
from index.models import (
    CheckResult,
    CompanyDocument,
    Element,
    Finding,
    KnowledgeChunk,
    Lesson,
    Link,
    LlmCall,
    Notice,
    Project,
    Rule,
    Run,
    Sheet,
    SheetRevision,
    utcnow,
)
from routers.projects import get_project_or_404
from routers.workspaces import get_workspace_or_404

router = APIRouter(tags=["dashboard"])
SessionDep = Annotated[Session, Depends(get_session)]
DaysQuery = Annotated[
    int,
    Query(ge=1, le=366, description="How many days the time series and the activity list cover."),
]
TzQuery = Annotated[
    str | None,
    Query(
        max_length=64,
        description='The viewer\'s time zone, e.g. "Australia/Sydney", so days are local days; '
        "UTC when missing or unknown.",
    ),
]

MAX_SHEETS = 12
MAX_RULES = 50
MAX_REVIEWS = 20
MAX_ACTIVITY = 30
PEOPLE_ID = "people"  # the `agent_id` of the row that sums issues pinned by people

_RECIPIENTS = {"structural": "structural engineer", "architectural": "architect"}


class DashboardTotals(BaseModel):
    """All-time counts for the scope (`DashboardTotals` in types.ts)."""

    projects: int
    sheets: int
    sheet_revisions: int
    elements: int = Field(description="Things the reader identified: tags, schedule rows, notes…")
    links: int = Field(description="Recorded dependencies between elements.")
    issues_open: int
    issues_resolved: int
    issues_dismissed: int
    reviews: int = Field(description="Review runs and cross-discipline checks, any status.")
    knowledge_chunks: int = Field(description="Searchable passages in the knowledge base.")
    lessons: int = Field(description="Lessons learned that are not archived.")
    company_documents: int
    notices_drafted: int = Field(description="Every notice ever drafted, whatever became of it.")
    notices_approved: int


class AgentIssues(BaseModel):
    """How the issues one agent raised ended; people's pins share one row."""

    agent_id: str = Field(description='An agent id, or "people" for issues pinned by people.')
    agent_name: str
    colour: str = Field(description='Hex colour of the author, e.g. "#0891b2".')
    open: int
    resolved: int
    dismissed: int


class SheetIssues(BaseModel):
    """Issues pinned on one sheet; an issue on several sheets counts on each."""

    sheet_number: str
    project_id: str
    open: int
    resolved: int
    dismissed: int


class RuleQuality(BaseModel):
    """How one rule's issues ended, so a noisy rule stands out."""

    rule_key: str = Field(description='e.g. "arch-core.tag-has-schedule-row".')
    rule_text: str | None = Field(description="The rule in plain English; null if it has no row.")
    agent_id: str | None
    raised: int
    resolved: int
    dismissed: int
    thumbs_up: int
    thumbs_down: int


class DayCount(BaseModel):
    """Issues raised and resolved on one day (the viewer's local day when `tz` is given)."""

    date: str = Field(description='"YYYY-MM-DD", a local day of `tz` (UTC by default).')
    raised: int
    resolved: int


class ReviewSummary(BaseModel):
    """One review run or cross-discipline check."""

    run_id: str
    project_id: str
    project_name: str
    kind: Literal["review", "cross_discipline"]
    started_at: str
    duration_s: float | None = Field(description="Null while the run has not ended.")
    checks: int = Field(description="Rule-on-sheet checks recorded for the run.")
    issues: int = Field(description="Issues the run raised or found again, not dismissed.")
    not_completed: int = Field(description="Checks that could not run, e.g. no model available.")
    agent_ids: list[str]


class ModelUsage(BaseModel):
    """Model requests made inside review runs, per served model."""

    model: str = Field(description='The served model, or "unknown" when none answered.')
    requests: int
    input_tokens: int
    output_tokens: int
    failed: int


class ActivityItem(BaseModel):
    """One line of recent activity."""

    at: str
    kind: Literal[
        "review", "upload", "issue_resolved", "issue_dismissed", "notice", "document", "lesson"
    ]
    project_id: str | None
    project_name: str | None
    text: str = Field(description='e.g. "Revision B of A-101 uploaded".')
    actor: str | None = Field(description="A person's or agent's name; null when not recorded.")


class Dashboard(BaseModel):
    """The dashboard of a workspace or a project (`Dashboard` in types.ts)."""

    scope: Literal["workspace", "project"]
    generated_at: str
    days: int
    totals: DashboardTotals
    issues_by_agent: list[AgentIssues] = Field(description="Most issues first.")
    issues_by_sheet: list[SheetIssues] = Field(description="Most issues first, at most 12.")
    issues_by_rule: list[RuleQuality] = Field(description="Most raised first, at most 50.")
    issues_over_time: list[DayCount] = Field(description="One entry per day, oldest first.")
    reviews: list[ReviewSummary] = Field(description="Latest first, at most 20.")
    model_usage: list[ModelUsage] = Field(description="Most requests first.")
    activity: list[ActivityItem] = Field(description="Latest first, at most 30.")


@dataclass(frozen=True)
class _Scope:
    """What a dashboard covers: every project of a workspace, or one project."""

    kind: str  # "workspace" | "project"
    workspace_id: str | None = None
    project_id: str | None = None

    def owns(self, project_column: Any) -> Any:
        """Return the SQL condition "this row's project is in scope"."""
        if self.kind == "project":
            return project_column == self.project_id
        return project_column.in_(
            select(Project.id).where(col(Project.workspace_id) == self.workspace_id)
        )

    def knows(self, model: Any) -> Any:
        """Return the condition for knowledge rows, which may belong to the workspace itself."""
        if self.kind == "project":
            return col(model.project_id) == self.project_id
        return or_(col(model.workspace_id) == self.workspace_id, self.owns(col(model.project_id)))


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _when(condition: Any) -> Any:
    # SUM(CASE WHEN ... THEN 1 ELSE 0 END): a conditional count both databases accept.
    return func.sum(case((condition, 1), else_=0))


# ---------------------------------------------------------------------------
# Parts of the dashboard
# ---------------------------------------------------------------------------


def _totals(session: Session, scope: _Scope) -> dict:
    def count(id_column: Any, *conditions: Any) -> Any:
        return select(func.count(id_column)).where(*conditions).scalar_subquery()

    # One round trip: every count is a scalar subquery of a single SELECT.
    row = session.exec(
        select(
            count(col(Project.id), scope.owns(col(Project.id))),
            count(col(Sheet.id), scope.owns(col(Sheet.project_id))),
            count(col(SheetRevision.id), scope.owns(col(SheetRevision.project_id))),
            count(col(Element.id), scope.owns(col(Element.project_id))),
            count(col(Link.id), scope.owns(col(Link.project_id))),
            count(col(Run.id), scope.owns(col(Run.project_id))),
            count(col(KnowledgeChunk.id), scope.knows(KnowledgeChunk)),
            count(col(Lesson.id), scope.knows(Lesson), col(Lesson.status) != "archived"),
            count(col(CompanyDocument.id), scope.owns(col(CompanyDocument.project_id))),
            count(col(Notice.id), scope.owns(col(Notice.project_id))),
            count(
                col(Notice.id),
                scope.owns(col(Notice.project_id)),
                col(Notice.status) == "approved",
            ),
        )
    ).one()
    names = (
        "projects",
        "sheets",
        "sheet_revisions",
        "elements",
        "links",
        "reviews",
        "knowledge_chunks",
        "lessons",
        "company_documents",
        "notices_drafted",
        "notices_approved",
    )
    return {name: int(value or 0) for name, value in zip(names, row, strict=True)}


def _issues_by_agent(session: Session, scope: _Scope) -> tuple[dict, list[dict]]:
    # One grouped query gives both the status totals and the per-author split.
    rows = session.exec(
        select(
            col(Finding.author_kind),
            col(Finding.author_id),
            col(Finding.status),
            func.count(col(Finding.id)),
        )
        .where(scope.owns(col(Finding.project_id)))
        .group_by(col(Finding.author_kind), col(Finding.author_id), col(Finding.status))
    )
    totals = {"issues_open": 0, "issues_resolved": 0, "issues_dismissed": 0}
    by_author: dict[str, dict] = {}
    for author_kind, author_id, status, count in rows:
        key = f"issues_{status}"
        if key not in totals:
            continue  # an unknown status is not counted anywhere
        totals[key] += count
        is_agent = author_kind == "agent"
        agent_id = author_id if is_agent else PEOPLE_ID  # people share one row
        entry = by_author.setdefault(
            agent_id,
            {
                "agent_id": agent_id,
                "agent_name": agent_name("agent", author_id) if is_agent else "People",
                "colour": agent_colour("agent", author_id) if is_agent else PEOPLE_COLOUR,
                "open": 0,
                "resolved": 0,
                "dismissed": 0,
            },
        )
        entry[status] += count
    ordered = sorted(
        by_author.values(),
        key=lambda e: (-(e["open"] + e["resolved"] + e["dismissed"]), e["agent_name"]),
    )
    return totals, ordered


def _issues_by_rule(session: Session, scope: _Scope) -> list[dict]:
    raised = func.count(col(Finding.id))
    rows = session.exec(
        select(
            col(Finding.rule_key),
            func.max(case((col(Finding.author_kind) == "agent", col(Finding.author_id)))),
            raised,
            _when(col(Finding.status) == "resolved"),
            _when(col(Finding.status) == "dismissed"),
            _when(col(Finding.feedback) == "up"),
            _when(col(Finding.feedback) == "down"),
        )
        .where(scope.owns(col(Finding.project_id)), col(Finding.rule_key).is_not(None))
        .group_by(col(Finding.rule_key))
        .order_by(raised.desc(), col(Finding.rule_key))
        .limit(MAX_RULES)
    ).all()
    keys = [row[0] for row in rows]
    texts: dict[str, str] = {}
    if keys:
        # Each project has its own copy of a rule; any copy's wording will do.
        texts = dict(
            session.exec(
                select(col(Rule.key), func.max(col(Rule.text)))
                .where(scope.owns(col(Rule.project_id)), col(Rule.key).in_(keys))
                .group_by(col(Rule.key))
            ).all()
        )
    return [
        {
            "rule_key": key,
            "rule_text": texts.get(key),
            "agent_id": agent_id,
            "raised": int(count),
            "resolved": int(resolved or 0),
            "dismissed": int(dismissed or 0),
            "thumbs_up": int(up or 0),
            "thumbs_down": int(down or 0),
        }
        for key, agent_id, count, resolved, dismissed, up, down in rows
    ]


def _issues_by_sheet(session: Session, scope: _Scope) -> list[dict]:
    # Not a SQL aggregate: the sheets of an issue are inside its evidence JSON.
    rows = session.exec(
        select(col(Finding.status), col(Finding.evidence)).where(
            scope.owns(col(Finding.project_id))
        )
    ).all()
    revision_ids = {
        item.get("sheet_revision_id")
        for _, evidence in rows
        for item in (evidence or [])
        if isinstance(item, dict) and item.get("sheet_revision_id")
    }
    if not revision_ids:
        return []
    sheets = {
        revision_id: (project_id, sheet_number)
        for revision_id, project_id, sheet_number in session.exec(
            select(col(SheetRevision.id), col(SheetRevision.project_id), col(Sheet.sheet_number))
            .join(Sheet, col(Sheet.id) == col(SheetRevision.sheet_id))
            .where(col(SheetRevision.id).in_(revision_ids))
        )
    }
    counts: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"open": 0, "resolved": 0, "dismissed": 0}
    )
    for status, evidence in rows:
        if status not in ("open", "resolved", "dismissed"):
            continue
        # An issue pinned on several sheets counts once on each of them.
        on_sheets = {
            sheets[item["sheet_revision_id"]]
            for item in (evidence or [])
            if isinstance(item, dict) and item.get("sheet_revision_id") in sheets
        }
        for sheet in on_sheets:
            counts[sheet][status] += 1
    ordered = sorted(counts.items(), key=lambda kv: (-sum(kv[1].values()), kv[0][1], kv[0][0]))
    return [
        {"sheet_number": sheet_number, "project_id": project_id, **numbers}
        for (project_id, sheet_number), numbers in ordered[:MAX_SHEETS]
    ]


def _zone(tz: str | None) -> ZoneInfo:
    # An unknown or missing zone name falls back to UTC rather than failing.
    try:
        return ZoneInfo(tz) if tz else ZoneInfo("UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _window_start(days: int, now: datetime, zone: ZoneInfo | None = None) -> datetime:
    # `days` whole local days ending today in `zone`: days=1 is today from local midnight.
    zone = zone or ZoneInfo("UTC")
    first = now.astimezone(zone).date() - timedelta(days=days - 1)
    return datetime(first.year, first.month, first.day, tzinfo=zone).astimezone(UTC)


def _issues_over_time(
    session: Session, scope: _Scope, days: int, now: datetime, zone: ZoneInfo | None = None
) -> list[dict]:
    zone = zone or ZoneInfo("UTC")
    start = _window_start(days, now, zone)
    first = start.astimezone(zone).date()

    def per_day(column: Any, *conditions: Any) -> dict[str, int]:
        # Bucket by the viewer's local day in Python: a project holds at most a
        # few thousand issues, and SQL date functions differ between databases.
        counts: dict[str, int] = {}
        rows = session.exec(
            select(column).where(scope.owns(col(Finding.project_id)), column >= start, *conditions)
        )
        for (value,) in ((r,) if not isinstance(r, tuple) else r for r in rows):
            if value is None:
                continue
            at = value if value.tzinfo else value.replace(tzinfo=UTC)
            key = at.astimezone(zone).date().isoformat()
            counts[key] = counts.get(key, 0) + 1
        return counts

    raised = per_day(col(Finding.created_at))
    resolved = per_day(col(Finding.status_at), col(Finding.status) == "resolved")
    series = []
    for offset in range(days):
        date = (first + timedelta(days=offset)).isoformat()
        series.append(
            {"date": date, "raised": raised.get(date, 0), "resolved": resolved.get(date, 0)}
        )
    return series


def _run_numbers(session: Session, runs: list[Any]) -> dict[str, dict[str, int]]:
    # Checks per run from SQL; issues from the report stored when the run ended.
    ids = [run.id for run in runs]
    if not ids:
        return {}
    checks = {
        run_id: (int(total), int(not_completed or 0))
        for run_id, total, not_completed in session.exec(
            select(
                col(CheckResult.run_id),
                func.count(col(CheckResult.id)),
                _when(col(CheckResult.status) == "not_completed"),
            )
            .where(col(CheckResult.run_id).in_(ids))
            .group_by(col(CheckResult.run_id))
        )
    }
    still_theirs = dict(
        session.exec(
            select(col(Finding.run_id), func.count(col(Finding.id)))
            .where(col(Finding.run_id).in_(ids))
            .group_by(col(Finding.run_id))
        ).all()
    )
    out = {}
    for run in runs:
        agents = (run.report or {}).get("agents")
        if isinstance(agents, list) and agents:
            issues = sum(int(a.get("findings", 0)) for a in agents if isinstance(a, dict))
        else:  # still running, or ended before a report was stored
            issues = int(still_theirs.get(run.id, 0))
        total, not_completed = checks.get(run.id, (0, 0))
        out[run.id] = {"checks": total, "not_completed": not_completed, "issues": issues}
    return out


_RUN_COLUMNS = (
    col(Run.id),
    col(Run.project_id),
    col(Run.kind),
    col(Run.status),
    col(Run.started_at),
    col(Run.finished_at),
    col(Run.agent_ids),
    col(Run.report),
)


def _reviews(session: Session, scope: _Scope, names: dict[str, str]) -> list[dict]:
    runs = session.exec(
        select(*_RUN_COLUMNS)
        .where(scope.owns(col(Run.project_id)))
        .order_by(col(Run.started_at).desc())
        .limit(MAX_REVIEWS)
    ).all()
    numbers = _run_numbers(session, list(runs))
    return [
        {
            "run_id": run.id,
            "project_id": run.project_id,
            "project_name": names.get(run.project_id, ""),
            "kind": run.kind,
            "started_at": _iso(run.started_at),
            "duration_s": (
                round((run.finished_at - run.started_at).total_seconds(), 1)
                if run.finished_at
                else None
            ),
            **numbers[run.id],
            "agent_ids": list(run.agent_ids or []),
        }
        for run in runs
    ]


def _model_usage(session: Session, scope: _Scope) -> list[dict]:
    model = func.coalesce(col(LlmCall.model_served), "unknown")
    requests = func.count(col(LlmCall.id))
    rows = session.exec(
        select(
            model,
            requests,
            func.sum(col(LlmCall.input_tokens)),
            func.sum(col(LlmCall.output_tokens)),
            _when(col(LlmCall.status) == "failed"),
        )
        # A model request knows its run, and the run knows its project.
        .join(Run, col(Run.id) == col(LlmCall.run_id))
        .where(scope.owns(col(Run.project_id)))
        .group_by(model)
        .order_by(requests.desc(), model)
    )
    return [
        {
            "model": name,
            "requests": int(count),
            "input_tokens": int(input_tokens or 0),
            "output_tokens": int(output_tokens or 0),
            "failed": int(failed or 0),
        }
        for name, count, input_tokens, output_tokens, failed in rows
    ]


def _upload_text(sheets: list[tuple[str | None, str | None]]) -> str:
    # e.g. "Revision B of A-101 uploaded", "Revision A of A-101, A-201 and 3 more sheets uploaded".
    numbers = sorted({number for number, _ in sheets if number})
    revisions = {revision for _, revision in sheets if revision}
    if not numbers:
        return f"{_plural(len(sheets), 'sheet')} uploaded"
    if len(numbers) <= 3:
        listed = numbers[0] if len(numbers) == 1 else f"{', '.join(numbers[:-1])} and {numbers[-1]}"
    else:
        listed = f"{numbers[0]}, {numbers[1]} and {len(numbers) - 2} more sheets"
    if len(revisions) == 1:
        return f"Revision {next(iter(revisions))} of {listed} uploaded"
    return f"{listed} uploaded"


def _activity(
    session: Session, scope: _Scope, days: int, now: datetime, names: dict[str, str]
) -> list[dict]:
    # Each kind of event is read newest first, at most MAX_ACTIVITY of it,
    # then all are merged and cut to MAX_ACTIVITY.
    start = _window_start(days, now)
    events: list[tuple[datetime, dict]] = []

    def add(at: datetime, kind: str, project_id: str | None, text: str, actor: str | None) -> None:
        events.append(
            (
                at,
                {
                    "at": _iso(at),
                    "kind": kind,
                    "project_id": project_id,
                    "project_name": names.get(project_id or ""),
                    "text": text,
                    "actor": actor or None,
                },
            )
        )

    runs = session.exec(
        select(*_RUN_COLUMNS)
        .where(
            scope.owns(col(Run.project_id)),
            col(Run.finished_at) >= start,
            col(Run.status) != "running",
        )
        .order_by(col(Run.finished_at).desc())
        .limit(MAX_ACTIVITY)
    ).all()
    numbers = _run_numbers(session, list(runs))
    for run in runs:
        n = numbers[run.id]
        what = "Cross-discipline check" if run.kind == "cross_discipline" else "Review"
        if run.status == "finished":
            parts = [_plural(n["issues"], "issue")]
            if run.kind != "cross_discipline":
                parts.insert(0, _plural(n["checks"], "check"))
            text = f"{what} finished: {', '.join(parts)}"
        else:
            text = f"{what} {run.status}"  # "stopped" or "failed"
        actor = ", ".join(agent_name("agent", a) for a in (run.agent_ids or []))
        add(run.finished_at, "review", run.project_id, text, actor)

    # Uploads: the sheets read from one file make one line.
    uploads: dict[str, dict] = {}
    for at, document_id, project_id, revision, sheet_number in session.exec(
        select(
            col(SheetRevision.ingested_at),
            col(SheetRevision.document_id),
            col(SheetRevision.project_id),
            col(SheetRevision.revision),
            col(Sheet.sheet_number),
        )
        .join(Sheet, col(Sheet.id) == col(SheetRevision.sheet_id), isouter=True)
        .where(scope.owns(col(SheetRevision.project_id)), col(SheetRevision.ingested_at) >= start)
        .order_by(col(SheetRevision.ingested_at).desc())
        .limit(MAX_ACTIVITY * 20)
    ):
        entry = uploads.setdefault(document_id, {"at": at, "project_id": project_id, "sheets": []})
        entry["sheets"].append((sheet_number, revision))
    for entry in uploads.values():
        add(entry["at"], "upload", entry["project_id"], _upload_text(entry["sheets"]), None)

    for at, status, number, title, status_by, project_id in session.exec(
        select(
            col(Finding.status_at),
            col(Finding.status),
            col(Finding.number),
            col(Finding.title),
            col(Finding.status_by),
            col(Finding.project_id),
        )
        .where(
            scope.owns(col(Finding.project_id)),
            col(Finding.status).in_(("resolved", "dismissed")),
            col(Finding.status_at) >= start,
        )
        .order_by(col(Finding.status_at).desc())
        .limit(MAX_ACTIVITY)
    ):
        label = f"Issue {number}" if number is not None else "Issue"
        add(at, f"issue_{status}", project_id, f"{label} {status}: {title}", status_by)

    for at, to_discipline, project_id in session.exec(
        select(col(Notice.updated_at), col(Notice.to_discipline), col(Notice.project_id))
        .where(
            scope.owns(col(Notice.project_id)),
            col(Notice.status) == "approved",
            col(Notice.updated_at) >= start,
        )
        .order_by(col(Notice.updated_at).desc())
        .limit(MAX_ACTIVITY)
    ):
        recipient = _RECIPIENTS.get(to_discipline, f"{to_discipline} consultant")
        add(at, "notice", project_id, f"Notice to the {recipient} approved", None)

    for at, file_name, project_id in session.exec(
        select(
            col(CompanyDocument.created_at),
            col(CompanyDocument.file_name),
            col(CompanyDocument.project_id),
        )
        .where(
            scope.owns(col(CompanyDocument.project_id)), col(CompanyDocument.created_at) >= start
        )
        .order_by(col(CompanyDocument.created_at).desc())
        .limit(MAX_ACTIVITY)
    ):
        add(at, "document", project_id, f"Company document added: {file_name}", None)

    for at, title, project_id in session.exec(
        select(col(Lesson.updated_at), col(Lesson.title), col(Lesson.project_id))
        .where(
            scope.knows(Lesson), col(Lesson.status) == "accepted", col(Lesson.updated_at) >= start
        )
        .order_by(col(Lesson.updated_at).desc())
        .limit(MAX_ACTIVITY)
    ):
        add(at, "lesson", project_id, f"Lesson accepted: {title}", None)

    events.sort(key=lambda pair: pair[0], reverse=True)
    return [event for _, event in events[:MAX_ACTIVITY]]


def build_dashboard(session: Session, scope: _Scope, days: int, tz: str | None = None) -> dict:
    """Compute a dashboard for a workspace or a project.

    Args:
        session: Open database session.
        scope: What to cover.
        days: How many days the time series and the activity list cover, e.g. 30.
        tz: The viewer's time zone name, e.g. "Australia/Sydney"; days in the
            time series are that zone's days. None or an unknown name means UTC.

    Returns:
        The `Dashboard` dict. With nothing in scope every count is 0, every
        list is empty, and `issues_over_time` still has one zero entry per day.
    """
    now = utcnow()
    names = dict(
        session.exec(
            select(col(Project.id), col(Project.name)).where(scope.owns(col(Project.id)))
        ).all()
    )
    issue_totals, by_agent = _issues_by_agent(session, scope)
    return {
        "scope": scope.kind,
        "generated_at": _iso(now),
        "days": days,
        "totals": {**_totals(session, scope), **issue_totals},
        "issues_by_agent": by_agent,
        "issues_by_sheet": _issues_by_sheet(session, scope),
        "issues_by_rule": _issues_by_rule(session, scope),
        "issues_over_time": _issues_over_time(session, scope, days, now, _zone(tz)),
        "reviews": _reviews(session, scope, names),
        "model_usage": _model_usage(session, scope),
        "activity": _activity(session, scope, days, now, names),
    }


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/dashboard",
    response_model=Dashboard,
    dependencies=[Depends(require_workspace)],
)
def workspace_dashboard(
    workspace_id: str, session: SessionDep, days: DaysQuery = 30, tz: TzQuery = None
) -> dict:
    """Return the dashboard of a workspace: every project in it, added up.

    Totals cover all time; `days` only bounds `issues_over_time` (one entry
    per local day of `tz`, oldest first) and `activity` (newest first, at most
    30). The window is `days` whole local days ending today.

    Args:
        workspace_id: The workspace.
        session: Database session.
        days: How many days back the time series and activity go, 1 to 366.
        tz: The viewer's time zone, e.g. "Australia/Sydney"; UTC when missing.

    Returns:
        `Dashboard` with `scope: "workspace"`. A workspace with no projects
        gets zeros and empty lists. Projects of other workspaces are never
        counted.

    Raises:
        HTTPException: 404 if the workspace does not exist.
    """
    workspace = get_workspace_or_404(session, workspace_id)
    return build_dashboard(session, _Scope("workspace", workspace_id=workspace.id), days, tz)


@router.get(
    "/projects/{project_id}/dashboard",
    response_model=Dashboard,
    dependencies=[Depends(require_project)],
)
def project_dashboard(
    project_id: str, session: SessionDep, days: DaysQuery = 30, tz: TzQuery = None
) -> dict:
    """Return the dashboard of one project.

    Same shape and rules as the workspace dashboard, limited to this project;
    `totals.projects` is 1.

    Args:
        project_id: The project.
        session: Database session.
        days: How many days back the time series and activity go, 1 to 366.
        tz: The viewer's time zone, e.g. "Australia/Sydney"; UTC when missing.

    Returns:
        `Dashboard` with `scope: "project"`. A new project gets zeros and
        empty lists.

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    project = get_project_or_404(session, project_id)
    return build_dashboard(session, _Scope("project", project_id=project.id), days, tz)
