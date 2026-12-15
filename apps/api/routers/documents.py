"""Document endpoints: register an upload, read each page, and finalize.

The browser registers a stored PDF (one sheet revision per page), ingests
each page with one request, then calls finalize once (contract B7), which
rebuilds the project's links and runs the cross-discipline check for the
document's new revisions.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from auth.access import require_document, require_project, require_revision
from checks import cross_discipline
from db import get_session
from index.documents import register_document
from index.links import build_project_links
from index.models import Document, SheetRevision
from index.serialize import document_out, sheet_revision_out
from reader.pipeline import ingest_sheet_revision
from routers.projects import get_project_or_404

log = logging.getLogger(__name__)
router = APIRouter(tags=["documents"])
SessionDep = Annotated[Session, Depends(get_session)]


class DocumentIn(BaseModel):
    """Body of POST /projects/{id}/documents."""

    blob_url: str
    file_name: str
    discipline: str


class FinalizeIn(BaseModel):
    """Body of POST /documents/{id}/finalize."""

    visitor_id: str | None = None


@router.post("/projects/{project_id}/documents", dependencies=[Depends(require_project)])
def create_document(project_id: str, body: DocumentIn, session: SessionDep) -> dict:
    """Register a stored PDF as a document with one waiting sheet revision per page."""
    get_project_or_404(session, project_id)
    try:
        document, revisions = register_document(
            session, project_id, body.blob_url, body.file_name, body.discipline
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    session.commit()
    return {
        "document": document_out(document),
        "sheet_revisions": [sheet_revision_out(session, r, document=document) for r in revisions],
    }


@router.post("/sheet-revisions/{revision_id}/ingest", dependencies=[Depends(require_revision)])
def ingest(revision_id: str, session: SessionDep) -> dict:
    """Read one page; a failure sets status "failed" with a reason and still returns 200."""
    if session.get(SheetRevision, revision_id) is None:
        raise HTTPException(404, detail="Sheet not found.")
    rev = ingest_sheet_revision(session, revision_id)
    return sheet_revision_out(session, rev)


@router.post("/documents/{document_id}/finalize", dependencies=[Depends(require_document)])
def finalize(document_id: str, session: SessionDep, body: FinalizeIn | None = None) -> dict:
    """Rebuild links, then run the cross-discipline check for this document's ready pages."""
    document = session.get(Document, document_id)
    if document is None:
        raise HTTPException(404, detail="Document not found.")
    links = build_project_links(session, document.project_id)
    session.commit()
    ready = [
        r.id
        for r in session.exec(
            select(SheetRevision).where(
                SheetRevision.document_id == document_id, SheetRevision.status == "ready"
            )
        )
    ]
    visitor = body.visitor_id if body else None
    try:
        result = cross_discipline.run_cross_discipline_check(
            session, document.project_id, ready, visitor
        )
        session.commit()
    except Exception as exc:  # noqa: BLE001 - links stay built even if the check fails
        session.rollback()
        log.warning(
            "cross-discipline check failed for document %s: %s", document_id, type(exc).__name__
        )
        result = {
            "run_id": None,
            "changes": [],
            "findings": [],
            "notices": [],
            "message": "The cross-discipline check could not run. Links between sheets were built; "
            "try the check again from the chat.",
        }
    return {"links": links, "cross_discipline": result}
