"""Alignment endpoint: the transform that stacks one sheet on another (R6).

See `index.alignment.compute_alignment`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from auth.access import UserDep, authorize
from db import get_session
from index.alignment import compute_alignment

router = APIRouter(tags=["alignments"])
SessionDep = Annotated[Session, Depends(get_session)]


class ManualPoints(BaseModel):
    """Two (or more) matching points picked on each sheet, in page points."""

    base: list[list[float]]
    other: list[list[float]]


class AlignIn(BaseModel):
    """Body of POST /alignments."""

    base_id: str
    other_id: str
    manual_points: ManualPoints | None = None


@router.post("/alignments")
def align(body: AlignIn, session: SessionDep, user: UserDep) -> dict:
    """Align `other_id` onto `base_id` by grid, by picked points, or by sheet position.

    Raises:
        HTTPException: 401 without a session; 404 if either sheet revision
            does not exist or is not in one of the person's workspaces; 400
            if the two cannot be aligned.
    """
    authorize(user, "revision_id", body.base_id)
    authorize(user, "revision_id", body.other_id)
    manual = body.manual_points.model_dump() if body.manual_points else None
    try:
        result = compute_alignment(session, body.base_id, body.other_id, manual)
    except LookupError as exc:
        raise HTTPException(404, detail="Sheet not found.") from exc
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    return result.to_dict()
