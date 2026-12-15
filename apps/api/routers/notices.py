"""Draft notices: list, edit, approve or discard (contract 3.2; R18).

There is no endpoint that sends a notice, by design (R18.5): the user copies
it or opens it in their own email program.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from auth.access import require_notice, require_project
from checks.notices import notice_out, set_notice_status
from db import get_session
from index.models import Notice, Project, utcnow

router = APIRouter(tags=["notices"])
SessionDep = Annotated[Session, Depends(get_session)]


class NoticePatch(BaseModel):
    """Edits to a notice and/or its approval."""

    subject: str | None = Field(default=None, min_length=1, max_length=300)
    body: str | None = Field(default=None, min_length=1, max_length=20000)
    status: Literal["draft", "approved", "discarded"] | None = None


@router.get("/projects/{project_id}/notices", dependencies=[Depends(require_project)])
def list_notices(project_id: str, session: SessionDep) -> list[dict]:
    """Return the project's notices (`NoticeOut[]`), newest first; empty if none.

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    if session.get(Project, project_id) is None:
        raise HTTPException(404, detail="Project not found.")
    rows = session.exec(
        select(Notice).where(Notice.project_id == project_id).order_by(Notice.created_at.desc())  # type: ignore[attr-defined]
    )
    return [notice_out(n) for n in rows]


@router.patch("/notices/{notice_id}", dependencies=[Depends(require_notice)])
def update_notice(notice_id: str, body: NoticePatch, session: SessionDep) -> dict:
    """Edit a notice, or approve or discard it; the outcome is recorded on its findings (R18.6).

    Raises:
        HTTPException: 404 if the notice does not exist.
    """
    notice = session.get(Notice, notice_id)
    if notice is None:
        raise HTTPException(404, detail="Notice not found.")
    if body.subject is not None:
        notice.subject = body.subject
    if body.body is not None:
        notice.body = body.body
    notice.updated_at = utcnow()
    session.add(notice)
    if body.status is not None:
        set_notice_status(session, notice, body.status)
    session.commit()
    session.refresh(notice)
    return notice_out(notice)
