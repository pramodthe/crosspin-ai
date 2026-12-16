"""Inspectors: checks from an uploaded document, run over a project's sheets.

An uploaded requirements document (a code, a standard, a checklist) gives a
team of inspectors, one per topic the document names (`inspectors.specs`).
A run has each inspector look at each sheet with the vision model and
submit findings; every finding is verified against the document before it
is stored as an issue (`inspectors.runner`). The run's live state is held
in memory (`inspectors.runs`) and polled by the panel.

    GET  /projects/{id}/inspector-documents   the project's documents that give inspectors
    POST /projects/{id}/inspectors/run        start a run for one document
    GET  /projects/{id}/inspectors/run        the latest run, or ?run_id= one run
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlmodel import Session

from auth.access import require_project
from db import get_session
from index.models import CompanyDocument
from inspectors import runs
from inspectors.specs import derive_inspectors
from knowledge.company_context import company_scope

router = APIRouter(tags=["inspectors"])
SessionDep = Annotated[Session, Depends(get_session)]


class InspectorRunIn(BaseModel):
    """Body of POST /projects/{id}/inspectors/run."""

    document_id: str = Field(description="The company document whose topics are the inspectors.")
    disciplines: list[Literal["architectural", "structural"]] | None = Field(
        default=None,
        description="Only sheets of these disciplines; every discipline when left out.",
    )
    sheet_revision_ids: list[str] | None = Field(
        default=None,
        description="Only these sheet revisions; every current read sheet in scope when left out.",
    )


@router.get(
    "/projects/{project_id}/inspector-documents", dependencies=[Depends(require_project)]
)
def get_inspector_documents(project_id: str, session: SessionDep) -> list[dict]:
    """List the project's uploaded documents that give inspectors, and their topics.

    Only ready documents of the project's company knowledge (the workspace
    library and the project's own uploads, minus those the project switched
    off) with requirement passages are listed. No topic is written by the
    app: each one is a heading of the document itself.

    Args:
        project_id: The project.
        session: Database session.

    Returns:
        [{"document_id", "file_name", "kind", "inspectors": [{"key", "title",
        "passages"}]}], newest first. Empty when there is no such document.
    """
    return runs.inspector_documents(session, project_id)


@router.post("/projects/{project_id}/inspectors/run", dependencies=[Depends(require_project)])
async def start_inspector_run(
    project_id: str, body: InspectorRunIn, session: SessionDep
) -> dict:
    """Start a document's inspectors over the project's sheets.

    The run happens in the background: this answers at once with the run's
    state, and the panel polls `GET /projects/{id}/inspectors/run?run_id=`.
    Each inspector looks at each current, read sheet in scope (the vision
    model reads the sheet in tiles); findings are stored as issues as they
    are verified, pinned where the inspector pointed, and each cites the
    passage of the uploaded document it came from.

    Args:
        project_id: The project to inspect.
        body: Which document, and optionally which disciplines or sheets.
        session: Database session.

    Returns:
        The run state (`InspectorRunOut`): id, status "running", the
        inspectors with their colours and status "waiting", the sheets.

    Raises:
        HTTPException: 404 if the document is not one of the project's
            company documents; 409 if it is not ready or has no inspectors.
    """
    scope = company_scope(session, project_id=project_id)
    if body.document_id not in scope.documents:
        raise HTTPException(404, detail="That document is not one of this project's documents.")
    doc = session.get(CompanyDocument, body.document_id)
    if doc is None or doc.status != "ready":
        raise HTTPException(
            409, detail="The document is still being read. Try again when it is ready."
        )
    specs = derive_inspectors(doc.text_pages or [], doc.id, doc.file_name)
    if not specs:
        raise HTTPException(
            409, detail="The document has no requirement passages to inspect against."
        )
    state = runs.start_run(
        project_id,
        body.document_id,
        disciplines=body.disciplines,
        sheet_revision_ids=body.sheet_revision_ids,
    )
    return state.to_dict()


@router.get("/projects/{project_id}/inspectors/run", dependencies=[Depends(require_project)])
def get_inspector_run(
    project_id: str,
    session: SessionDep,
    run_id: Annotated[
        str | None, Query(description="A run of this project; the latest when left out.")
    ] = None,
) -> dict | None:
    """Return an inspector run's state: inspectors, progress and findings so far.

    Runs are held in this API process's memory for the life of the process;
    the issues they stored are in the database, so they stay after a restart.

    Args:
        project_id: The project the run belongs to.
        session: Database session.
        run_id: The run to read; the project's latest run when left out.

    Returns:
        The run state (`InspectorRunOut`): status, inspectors with status
        "waiting", "scanning", "done", "stopped" or "failed" and their times
        and counts, the findings stored so far in `FindingOut` shape, the
        number rejected by the referee, and why nothing ran if it did not.
        null when the project has no run in this process yet.

    Raises:
        HTTPException: 404 if `run_id` is given and this process has no such
            run for the project.
    """
    if run_id is None:
        state = runs.latest_run(project_id)
        return state.to_dict() if state is not None else None
    state = runs.get_run(run_id)
    if state is None or state.project_id != project_id:
        raise HTTPException(404, detail="No inspector run found. Start one first.")
    return state.to_dict()
