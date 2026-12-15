"""Run reports (contract 3.2; R19.4, R19.7)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from agents.report import report_for
from auth.access import require_project, require_run
from db import get_session
from index.models import Project, Run

router = APIRouter(tags=["runs"])
SessionDep = Annotated[Session, Depends(get_session)]


@router.get("/runs/{run_id}", dependencies=[Depends(require_run)])
def get_run(run_id: str, session: SessionDep) -> dict:
    """Return a run's report (`RunReport`); built live while the run is going.

    Raises:
        HTTPException: 404 if the run does not exist.
    """
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, detail="Run not found.")
    return report_for(session, run)


@router.get("/projects/{project_id}/runs/latest", dependencies=[Depends(require_project)])
def latest_run(project_id: str, session: SessionDep) -> dict | None:
    """Return the report of the project's most recent run of any kind, or null if none.

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    if session.get(Project, project_id) is None:
        raise HTTPException(404, detail="Project not found.")
    run = session.exec(
        select(Run).where(Run.project_id == project_id).order_by(Run.started_at.desc())  # type: ignore[attr-defined]
    ).first()
    return report_for(session, run) if run else None
