"""Sheet endpoints: title fields, scale, views, elements, snap geometry, changes.

See docs/contract.md section 3.1.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlmodel import Session, select

from auth.access import require_element, require_revision, require_sheet
from db import get_session
from index import sheets as sheet_ops
from index.diff import compare_revisions
from index.models import Element, Sheet, SheetRevision, SnapGeometry
from index.serialize import element_out, sheet_revision_out

router = APIRouter(tags=["sheets"])
SessionDep = Annotated[Session, Depends(get_session)]

MAX_NOTE_CHARS = 2000


class TitleFieldsIn(BaseModel):
    """Title block values typed by the user."""

    sheet_number: str | None = None
    title: str | None = None
    revision: str | None = None
    scale: str | None = None


class PatchIn(BaseModel):
    """Body of PATCH /sheet-revisions/{id}."""

    title_fields: TitleFieldsIn | None = None
    confirm_revision: bool | None = None


class CalibrateIn(BaseModel):
    """Body of POST /sheet-revisions/{id}/calibrate."""

    p1_pt: list[float]
    p2_pt: list[float]
    distance_mm: float


class ViewIn(BaseModel):
    """Body of POST /sheet-revisions/{id}/views."""

    bbox_pt: list[float]
    scale_denominator: float
    name: str = "View"


def get_revision_or_404(session: Session, revision_id: str) -> SheetRevision:
    """Return the sheet revision, or raise 404."""
    rev = session.get(SheetRevision, revision_id)
    if rev is None:
        raise HTTPException(404, detail="Sheet not found.")
    return rev


def _ready(rev: SheetRevision) -> None:
    if rev.status != "ready":
        raise HTTPException(400, detail="This sheet has not been read yet.")


@router.patch("/sheet-revisions/{revision_id}", dependencies=[Depends(require_revision)])
def patch_revision(revision_id: str, body: PatchIn, session: SessionDep) -> dict:
    """Store typed title block values (R2.7, R3.6) or confirm a conflicting revision (R10.6)."""
    rev = get_revision_or_404(session, revision_id)
    if body.title_fields is not None:
        _ready(rev)
        fields = body.title_fields.model_dump(exclude_none=True)
        try:
            sheet_ops.update_title_fields(session, rev, fields)
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
    if body.confirm_revision:
        if not rev.sheet_id:
            raise HTTPException(400, detail="Type the sheet number before confirming the revision.")
        sheet_ops.confirm_revision(session, rev)
    session.commit()
    session.refresh(rev)
    return sheet_revision_out(session, rev)


@router.post("/sheet-revisions/{revision_id}/calibrate", dependencies=[Depends(require_revision)])
def calibrate(revision_id: str, body: CalibrateIn, session: SessionDep) -> dict:
    """Set the scale of the view containing the first point from a known distance (R3.3)."""
    rev = get_revision_or_404(session, revision_id)
    _ready(rev)
    if len(body.p1_pt) != 2 or len(body.p2_pt) != 2:
        raise HTTPException(400, detail="Points are [x, y] in page points.")
    try:
        sheet_ops.calibrate(session, rev, body.p1_pt, body.p2_pt, body.distance_mm)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    session.commit()
    session.refresh(rev)
    return sheet_revision_out(session, rev)


@router.post("/sheet-revisions/{revision_id}/views", dependencies=[Depends(require_revision)])
def add_view(revision_id: str, body: ViewIn, session: SessionDep) -> dict:
    """Add a view with its own scale; elements inside it move to it (R3.5)."""
    rev = get_revision_or_404(session, revision_id)
    _ready(rev)
    if len(body.bbox_pt) != 4:
        raise HTTPException(400, detail="The view box is [x0, y0, x1, y1] in page points.")
    try:
        sheet_ops.add_view(session, rev, body.bbox_pt, body.scale_denominator, body.name)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    session.commit()
    session.refresh(rev)
    return sheet_revision_out(session, rev)


@router.get("/sheet-revisions/{revision_id}/elements", dependencies=[Depends(require_revision)])
def list_elements(
    revision_id: str,
    session: SessionDep,
    type: str | None = None,  # noqa: A002 - the query parameter is named "type" in the contract
) -> list[dict]:
    """Return a sheet's elements, optionally of one type; very long notes are left out."""
    get_revision_or_404(session, revision_id)
    query = select(Element).where(Element.sheet_revision_id == revision_id)
    if type:
        query = query.where(Element.type == type)
    out = []
    for el in session.exec(query):
        if el.type == "note" and len(el.text or "") > MAX_NOTE_CHARS:
            continue
        out.append(element_out(el))
    return out


@router.get("/elements/{element_id}", dependencies=[Depends(require_element)])
def get_element(element_id: str, session: SessionDep) -> dict:
    """Return one element."""
    el = session.get(Element, element_id)
    if el is None:
        raise HTTPException(404, detail="Element not found.")
    return element_out(el)


@router.get("/sheet-revisions/{revision_id}/snap", dependencies=[Depends(require_revision)])
def snap(revision_id: str, session: SessionDep) -> dict:
    """Return the sheet's line segments in page points, for snapping."""
    get_revision_or_404(session, revision_id)
    geo = session.get(SnapGeometry, revision_id)
    return {"segments": (geo.data or {}).get("segments", []) if geo else []}


@router.get("/sheets/{sheet_id}/changes", dependencies=[Depends(require_sheet)])
def changes(
    sheet_id: str,
    session: SessionDep,
    from_id: Annotated[str | None, Query(alias="from")] = None,
    to_id: Annotated[str | None, Query(alias="to")] = None,
) -> dict:
    """Compare two revisions of a sheet; by default the current one with the one before it."""
    if session.get(Sheet, sheet_id) is None:
        raise HTTPException(404, detail="Sheet not found.")
    revs = [r for r in sheet_ops.revisions_of(session, sheet_id) if r.status == "ready"]
    if len(revs) < 2 and not (from_id and to_id):
        raise HTTPException(
            400, detail="This sheet has only one revision; there is nothing to compare."
        )
    to_rev = (
        next((r for r in revs if r.id == to_id), None)
        if to_id
        else (next((r for r in revs if r.is_current), None) or revs[-1])
    )
    if to_rev is None:
        raise HTTPException(404, detail="Revision not found on this sheet.")
    if from_id:
        from_rev = next((r for r in revs if r.id == from_id), None)
        if from_rev is None:
            raise HTTPException(404, detail="Revision not found on this sheet.")
    else:
        earlier = revs[: revs.index(to_rev)]
        if not earlier:
            raise HTTPException(400, detail="There is no earlier revision to compare with.")
        from_rev = earlier[-1]
    try:
        return compare_revisions(session, to_rev.id, from_rev.id).to_dict()
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
