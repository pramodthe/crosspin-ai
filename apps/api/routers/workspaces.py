"""Workspaces: a practice's home, holding its projects (contract-v2 section 1).

Only the workspace's members can open it; the person who creates one is its
owner (`auth/access.py`). `GET /workspaces/{id}` lists the workspace's
projects with a few numbers each (`ProjectSummary`), newest activity first.
Projects of another workspace, and projects with no workspace, never appear.

The numbers come from grouped SQL queries, one per table, so the cost does
not grow with the number of projects.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, func
from sqlmodel import Session, col, select

from auth.access import UserDep, require_workspace, workspaces_of
from auth.accounts import add_workspace
from db import get_session
from index.models import (
    CompanyDocument,
    Finding,
    Notice,
    Project,
    Run,
    Sheet,
    SheetRevision,
    User,
    Workspace,
)

router = APIRouter(tags=["workspaces"])
SessionDep = Annotated[Session, Depends(get_session)]


class WorkspaceIn(BaseModel):
    """Body of POST /workspaces."""

    name: str = Field(description="The practice's name, e.g. \"Demo Drafter's workspace\".")


class WorkspaceOut(BaseModel):
    """A workspace (`Workspace` in types.ts)."""

    id: str = Field(description="32 random hex characters.")
    name: str
    created_at: str = Field(description="When it was created, ISO 8601 in UTC.")
    vision_reading: bool = Field(
        description="True: a scanned or flattened page may be sent to the vision model, in "
        "tiles, to read its title block, gridlines, callouts, tags and tables. False: such "
        "pages are read by OCR on the server only."
    )


class WorkspaceSettingsIn(BaseModel):
    """Body of PATCH /workspaces/{id}/settings; leave a field out to keep it."""

    vision_reading: bool | None = Field(
        default=None,
        description="Allow sending scanned or flattened pages to the vision model, in tiles. "
        "Only the workspace's owner may change it.",
    )


class ProjectSummary(BaseModel):
    """One project of a workspace with a few numbers (`ProjectSummary` in types.ts)."""

    id: str
    name: str
    created_at: str
    is_demo: bool = Field(description="True for a copy of the made-up sample project.")
    sheet_count: int = Field(description="Sheets, e.g. A-101; revisions of one sheet count once.")
    revision_count: int = Field(description="Sheet revisions: every page of every upload.")
    open_issues: int
    resolved_issues: int
    last_review_at: str | None = Field(
        description="When the latest review or cross-discipline check ended (or started, "
        "if still running); null if none."
    )
    last_activity_at: str | None = Field(
        description="The latest of: created, sheet read, review, issue change, notice change, "
        "company document added."
    )


class WorkspaceDetail(BaseModel):
    """A workspace and its projects (`WorkspaceDetail` in types.ts)."""

    workspace: WorkspaceOut
    projects: list[ProjectSummary] = Field(description="Newest activity first.")


def get_workspace_or_404(session: Session, workspace_id: str) -> Workspace:
    """Return the workspace.

    Args:
        session: Open database session.
        workspace_id: The workspace's id (32 hex characters).

    Returns:
        The workspace row.

    Raises:
        HTTPException: 404 if no workspace has that id.
    """
    workspace = session.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(404, detail="Workspace not found. Check the link.")
    return workspace


def workspace_out(workspace: Workspace) -> dict:
    """Return a workspace as `Workspace`: id, name, created_at, vision_reading."""
    return {
        "id": workspace.id,
        "name": workspace.name,
        "created_at": workspace.created_at.isoformat(),
        "vision_reading": workspace.vision_reading is not False,
    }


def _latest(*values: datetime | None) -> datetime | None:
    known = [v for v in values if v is not None]
    return max(known) if known else None


def project_summaries(session: Session, projects: list[Project]) -> list[dict]:
    """Return a `ProjectSummary` for each project, newest activity first.

    "Activity" is the latest of: the project being created, a sheet being
    read, a review or cross-discipline check starting or finishing, an issue
    being raised or changed, a notice being drafted or changed, and a company
    document being added. `last_review_at` counts both kinds of run.

    Args:
        session: Open database session.
        projects: The projects to summarise, e.g. every project of a workspace.

    Returns:
        One dict per project with id, name, created_at, is_demo, sheet_count,
        revision_count, open_issues, resolved_issues, last_review_at and
        last_activity_at. Empty if `projects` is empty.
    """
    if not projects:
        return []
    ids = [p.id for p in projects]

    def grouped(model: type, *columns) -> dict[str, tuple]:  # noqa: ANN002
        key = col(model.project_id)
        rows = session.exec(select(key, *columns).where(key.in_(ids)).group_by(key))
        return {row[0]: tuple(row[1:]) for row in rows}

    sheets = grouped(Sheet, func.count(col(Sheet.id)))
    revisions = grouped(
        SheetRevision, func.count(col(SheetRevision.id)), func.max(col(SheetRevision.ingested_at))
    )
    findings = grouped(
        Finding,
        func.sum(case((col(Finding.status) == "open", 1), else_=0)),
        func.sum(case((col(Finding.status) == "resolved", 1), else_=0)),
        func.max(col(Finding.updated_at)),
    )
    runs = grouped(
        Run,
        func.max(func.coalesce(col(Run.finished_at), col(Run.started_at))),
        func.max(col(Run.started_at)),
    )
    notices = grouped(Notice, func.max(col(Notice.updated_at)))
    documents = grouped(CompanyDocument, func.max(col(CompanyDocument.created_at)))

    out = []
    for p in projects:
        revision_count, last_read = revisions.get(p.id, (0, None))
        open_issues, resolved_issues, issue_changed = findings.get(p.id, (0, 0, None))
        last_review, last_start = runs.get(p.id, (None, None))
        activity = _latest(
            p.created_at,
            last_read,
            issue_changed,
            last_review,
            last_start,
            notices.get(p.id, (None,))[0],
            documents.get(p.id, (None,))[0],
        )
        summary = {
            "id": p.id,
            "name": p.name,
            "created_at": p.created_at.isoformat(),
            "is_demo": bool(p.is_demo_template or p.copied_from_id),
            "sheet_count": int(sheets.get(p.id, (0,))[0]),
            "revision_count": int(revision_count),
            "open_issues": int(open_issues or 0),
            "resolved_issues": int(resolved_issues or 0),
            "last_review_at": last_review.isoformat() if last_review else None,
            "last_activity_at": activity.isoformat() if activity else None,
        }
        out.append((activity or p.created_at, summary))
    out.sort(key=lambda pair: pair[0], reverse=True)
    return [summary for _, summary in out]


@router.post("/workspaces", response_model=WorkspaceOut)
def create_workspace(body: WorkspaceIn, session: SessionDep, user: UserDep) -> dict:
    """Create a workspace for a practice, owned by the person creating it.

    Args:
        body: The workspace's name, e.g. "Demo Drafter's workspace".
        session: Database session.
        user: The signed-in person; they become its owner.

    Returns:
        The new `Workspace`.

    Raises:
        HTTPException: 400 if the name is empty; 401 without a session.
    """
    name = " ".join(body.name.split())
    if not name:
        raise HTTPException(400, detail="Give the workspace a name.")
    owner = session.get(User, user.id) if user else None
    workspace = add_workspace(session, name, owner)
    session.commit()
    session.refresh(workspace)
    return workspace_out(workspace)


@router.get(
    "/workspaces/{workspace_id}",
    response_model=WorkspaceDetail,
    dependencies=[Depends(require_workspace)],
)
def get_workspace(workspace_id: str, session: SessionDep) -> dict:
    """Return a workspace and a summary of each of its projects.

    Args:
        workspace_id: The workspace.
        session: Database session.

    Returns:
        `WorkspaceDetail`: {"workspace": Workspace, "projects": ProjectSummary[]},
        projects with the newest activity first. `projects` is empty for a
        new workspace.

    Raises:
        HTTPException: 404 if the workspace does not exist.
    """
    workspace = get_workspace_or_404(session, workspace_id)
    projects = list(session.exec(select(Project).where(Project.workspace_id == workspace.id)))
    return {
        "workspace": workspace_out(workspace),
        "projects": project_summaries(session, projects),
    }


@router.patch(
    "/workspaces/{workspace_id}/settings",
    response_model=WorkspaceOut,
    dependencies=[Depends(require_workspace)],
)
def update_workspace_settings(
    workspace_id: str, body: WorkspaceSettingsIn, session: SessionDep, user: UserDep
) -> dict:
    """Change a workspace's settings; only its owner may.

    `vision_reading` decides whether the reader may send the title block of a
    scanned or flattened page to the vision model. Turning it off affects pages
    read from now on; pages already read keep their values.

    Args:
        workspace_id: The workspace.
        body: The settings to change; a field left out keeps its value.
        session: Database session.
        user: The signed-in person.

    Returns:
        The updated `Workspace`.

    Raises:
        HTTPException: 403 if the person is a member but not the owner; 404
            if the workspace does not exist.
    """
    workspace = get_workspace_or_404(session, workspace_id)
    if user is not None:
        roles = dict(workspaces_of(session, user.id))
        if roles.get(workspace.id) != "owner":
            raise HTTPException(403, detail="Only the workspace's owner can change its settings.")
    if body.vision_reading is not None:
        workspace.vision_reading = body.vision_reading
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    return workspace_out(workspace)
