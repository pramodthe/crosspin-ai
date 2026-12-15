"""Kept measurements: list, add and delete (R7.1 to R7.5).

The server computes the value from the sheet's scale: a length in mm with
its horizontal and vertical components, or an area in square metres.
"""

from __future__ import annotations

import math
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlmodel import Session, col, select

from auth.access import require_measurement, require_project, require_revision
from db import get_session
from index.models import Measurement
from index.serialize import measurement_out
from index.sheets import view_for_point, views_of
from reader.scale import MM_PER_PT
from routers.projects import get_project_or_404
from routers.sheets import get_revision_or_404

router = APIRouter(tags=["measurements"])
SessionDep = Annotated[Session, Depends(get_session)]


class MeasurementIn(BaseModel):
    """Body of POST /sheet-revisions/{id}/measurements."""

    kind: str = "length"
    points_pt: list[list[float]]
    author_name: str = ""


def measure(
    points_pt: list[list[float]], kind: str, scale: float
) -> tuple[float, float | None, float | None]:
    """Return (value, dx_mm, dy_mm) for picked page points on a sheet drawn at 1 : `scale`.

    Args:
        points_pt: Picked points [[x, y], ...] in page points.
        kind: "length" (polyline length in mm) or "area" (closed shape in m2).
        scale: The view's scale denominator, e.g. 100.

    Returns:
        For a length: the length in mm and the absolute horizontal and
        vertical distance between the first and last points. For an area:
        the area in square metres, and None for both components.

    Raises:
        ValueError: If there are too few points for the kind, or the kind is unknown.
    """
    k = MM_PER_PT * scale
    if kind == "length":
        if len(points_pt) < 2:
            raise ValueError("Pick two points to measure a length.")
        total = sum(math.dist(a, b) for a, b in zip(points_pt, points_pt[1:], strict=False)) * k
        dx = abs(points_pt[-1][0] - points_pt[0][0]) * k
        dy = abs(points_pt[-1][1] - points_pt[0][1]) * k
        return round(total, 1), round(dx, 1), round(dy, 1)
    if kind == "area":
        if len(points_pt) < 3:
            raise ValueError("Pick at least three points to measure an area.")
        twice = sum(
            a[0] * b[1] - b[0] * a[1]
            for a, b in zip(points_pt, points_pt[1:] + points_pt[:1], strict=True)
        )
        return round(abs(twice) / 2 * k * k / 1_000_000, 3), None, None
    raise ValueError('Measurement kind must be "length" or "area".')


@router.get("/projects/{project_id}/measurements", dependencies=[Depends(require_project)])
def list_measurements(project_id: str, session: SessionDep) -> list[dict]:
    """Return every kept measurement in the project, oldest first."""
    get_project_or_404(session, project_id)
    rows = session.exec(
        select(Measurement)
        .where(Measurement.project_id == project_id)
        .order_by(col(Measurement.created_at))
    )
    return [measurement_out(m) for m in rows]


@router.post(
    "/sheet-revisions/{revision_id}/measurements", dependencies=[Depends(require_revision)]
)
def add_measurement(revision_id: str, body: MeasurementIn, session: SessionDep) -> dict:
    """Keep a measurement; 400 when the sheet has no scale (R7.4)."""
    rev = get_revision_or_404(session, revision_id)
    if not body.points_pt or any(len(p) != 2 for p in body.points_pt):
        raise HTTPException(400, detail="Points are [x, y] in page points.")
    view = view_for_point(views_of(session, rev.id), body.points_pt[0])
    if view is None or not view.scale_denominator:
        raise HTTPException(
            400,
            detail="This sheet has no scale yet, so it cannot be measured. "
            "Calibrate it or type its scale first.",
        )
    try:
        value, dx, dy = measure(body.points_pt, body.kind, view.scale_denominator)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    m = Measurement(
        project_id=rev.project_id,
        sheet_revision_id=rev.id,
        kind=body.kind,
        points_pt=body.points_pt,
        value=value,
        dx_mm=dx,
        dy_mm=dy,
        author_name=body.author_name.strip()[:80],
    )
    session.add(m)
    session.commit()
    session.refresh(m)
    return measurement_out(m)


@router.delete(
    "/measurements/{measurement_id}", status_code=204, dependencies=[Depends(require_measurement)]
)
def delete_measurement(measurement_id: str, session: SessionDep) -> Response:
    """Delete a kept measurement."""
    m = session.get(Measurement, measurement_id)
    if m is None:
        raise HTTPException(404, detail="Measurement not found.")
    session.delete(m)
    session.commit()
    return Response(status_code=204)
