"""Project endpoints: create, open, and suggest a discipline for an upload.

See docs/contract.md section 3.1.
"""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from auth.access import SessionUser, UserDep, authorize, require_project, workspaces_of
from db import get_session
from index.models import Project, Workspace
from index.serialize import project_detail, project_out
from rules import seed as rule_seed

router = APIRouter(tags=["projects"])
SessionDep = Annotated[Session, Depends(get_session)]


class ProjectIn(BaseModel):
    """Body of POST /projects.

    Attributes:
        name: The project's name, e.g. "12 Example Street".
        workspace_id: The workspace it joins, one of the person's; leave out
            for their first workspace (with accounts off: no workspace).
    """

    name: str
    workspace_id: str | None = None


class SuggestIn(BaseModel):
    """Body of POST /projects/{id}/suggest-discipline."""

    file_name: str


def get_project_or_404(session: Session, project_id: str) -> Project:
    """Return the project, or raise 404."""
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, detail="Project not found. Check the link.")
    return project


def workspace_for_new_project(
    session: Session, user: SessionUser | None, workspace_id: str | None
) -> str | None:
    """Return the workspace a new project joins, checking the person may add to it.

    Args:
        session: Open database session.
        user: The signed-in person; None with accounts off and no session.
        workspace_id: The workspace asked for; None or "" for the default.

    Returns:
        `workspace_id` when given. Otherwise the person's first workspace,
        or None (no workspace) when there is no person.

    Raises:
        HTTPException: 404 if `workspace_id` does not exist or is not one of
            the person's workspaces; 400 if none is given and the person
            belongs to no workspace.
    """
    if workspace_id:
        authorize(user, "workspace_id", workspace_id)
        if session.get(Workspace, workspace_id) is None:
            raise HTTPException(404, detail="Workspace not found. Check the link.")
        return workspace_id
    if user is None:
        return None
    mine = workspaces_of(session, user.id)
    if not mine:
        raise HTTPException(400, detail="Create a workspace first, then add projects to it.")
    return mine[0][0]


@router.post("/projects")
def create_project(body: ProjectIn, session: SessionDep, user: UserDep) -> dict:
    """Create a project with its own copy of the built-in rules (R1.1, R14.5).

    Args:
        body: The name, and optionally the workspace the project joins.
        session: Database session.
        user: The signed-in person.

    Returns:
        The new `Project`, with `workspace_id`.

    Raises:
        HTTPException: 400 if the name is empty; 401 without a session; 404
            if `workspace_id` is not one of the person's workspaces.
    """
    name = " ".join(body.name.split())
    if not name:
        raise HTTPException(400, detail="Give the project a name.")
    workspace_id = workspace_for_new_project(session, user, body.workspace_id)
    project = Project(name=name[:200], workspace_id=workspace_id)
    session.add(project)
    session.flush()
    rule_seed.seed_project_rules(session, project.id)
    session.commit()
    session.refresh(project)
    return project_out(project)


@router.get("/projects/{project_id}", dependencies=[Depends(require_project)])
def get_project(project_id: str, session: SessionDep) -> dict:
    """Return the project with its documents, sheets and revisions."""
    return project_detail(session, get_project_or_404(session, project_id))


_STRUCT = re.compile(r"STRUCT|ENGINEER|(?:^|[^A-Z])S-?\d{2,4}(?:[^0-9]|$)|^S-")
_ARCH = re.compile(r"ARCH|(?:^|[^A-Z])A-?\d{2,4}(?:[^0-9]|$)|^A-")


def suggest_discipline(file_name: str) -> tuple[str | None, str]:
    """Return (discipline, reason) guessed from a file name; (None, reason) if unsure (R1.3).

    Words ("STRUCT", "ARCH") win over sheet-number patterns ("S-101", "A-101").
    """
    name = file_name.upper()
    words = [
        ("structural", "STRUCT" in name or "ENGINEER" in name),
        ("architectural", "ARCH" in name),
    ]
    found = [d for d, hit in words if hit]
    if len(found) == 1:
        word = "STRUCT" if found[0] == "structural" else "ARCH"
        return found[0], f'The file name contains "{word}".'
    struct, arch = bool(_STRUCT.search(name)), bool(_ARCH.search(name))
    if struct and not arch:
        return "structural", "The file name looks like a structural sheet number (S-...)."
    if arch and not struct:
        return "architectural", "The file name looks like an architectural sheet number (A-...)."
    return None, "Could not tell from the file name; please choose."


@router.post("/projects/{project_id}/suggest-discipline", dependencies=[Depends(require_project)])
def suggest(project_id: str, body: SuggestIn, session: SessionDep) -> dict:
    """Suggest architectural or structural for a file about to be uploaded."""
    get_project_or_404(session, project_id)
    discipline, reason = suggest_discipline(body.file_name)
    return {"discipline": discipline, "reason": reason}
