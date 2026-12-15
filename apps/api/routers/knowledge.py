"""Knowledge base endpoints: search, stats, reindex, the link graph (contract-v2 section 2).

The knowledge base holds short searchable chunks of the sheets, the company
documents, the issues and the lessons of a workspace. These endpoints search
it (by meaning and by words, then along the links between elements), report
what it holds, rebuild it for a project, and return the graph around one
element for the interface's link view.

Scope is strict: a project search covers the project plus the company
documents and lessons of its workspace; a workspace search covers every
project in the workspace; nothing from another workspace is ever returned.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlmodel import Session

from auth.access import require_project, require_workspace
from db import get_session
from index.models import Project
from knowledge.graph import element_graph
from knowledge.indexing import rebuild_project
from knowledge.search import knowledge_stats, search

router = APIRouter(tags=["knowledge"])
SessionDep = Annotated[Session, Depends(get_session)]


class SearchIn(BaseModel):
    """A question for the knowledge base.

    Attributes:
        query: The question, e.g. "lintel over the kitchen window".
        limit: The most hits to return, 1 to 50.
        kinds: Only these sources; null searches all four.
        expand: False skips following links from the best hits.
    """

    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=50)
    kinds: list[Literal["element", "company_document", "issue", "lesson"]] | None = None
    expand: bool = True


def _search(session: Session, body: SearchIn, **scope: str) -> dict:
    try:
        return search(
            session, body.query, kinds=body.kinds, limit=body.limit, expand=body.expand, **scope
        )
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.post(
    "/projects/{project_id}/knowledge/search",
    summary="Search a project's knowledge",
    dependencies=[Depends(require_project)],
)
def search_project(project_id: str, body: SearchIn, session: SessionDep) -> dict:
    """Answer a question from one project's knowledge, with citations and links.

    Searches the project's sheets and issues, plus the company documents and
    lessons of its workspace, by meaning and by words; then follows the
    links of the best hits (schedule rows, supporting lintels, issues,
    quoted guidelines) and adds what it finds with the path that led there.

    Args:
        project_id: The project.
        body: The question, how many hits, which sources, and whether to
            follow links.
        session: Database session.

    Returns:
        A `KnowledgeAnswer`: the hits best first, the graph that links them,
        and the embedding provider used. `hits` is empty when nothing matches.

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    return _search(session, body, project_id=project_id)


@router.post(
    "/workspaces/{workspace_id}/knowledge/search",
    summary="Search a workspace's knowledge",
    dependencies=[Depends(require_workspace)],
)
def search_workspace(workspace_id: str, body: SearchIn, session: SessionDep) -> dict:
    """Answer a question from everything a workspace knows, across its projects.

    Args:
        workspace_id: The workspace.
        body: The question, how many hits, which sources, and whether to
            follow links.
        session: Database session.

    Returns:
        A `KnowledgeAnswer`; each hit names its project. `hits` is empty
        when nothing matches or the workspace has no projects yet.

    Raises:
        HTTPException: 404 if the workspace does not exist.
    """
    return _search(session, body, workspace_id=workspace_id)


def _stats(session: Session, **scope: str) -> dict:
    try:
        return knowledge_stats(session, **scope)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc


@router.get(
    "/projects/{project_id}/knowledge/stats",
    summary="Count a project's knowledge",
    dependencies=[Depends(require_project)],
)
def project_stats(project_id: str, session: SessionDep) -> dict:
    """Report what a search of this project covers and which embedding model is in use.

    Args:
        project_id: The project.
        session: Database session.

    Returns:
        A `KnowledgeStats`: chunk counts in total and by source, documents,
        lessons, the embedding provider and model, whether hash vectors had
        to stand in for the configured provider (`fallback`), and when the
        index last changed. Counts are 0 for an empty knowledge base.

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    return _stats(session, project_id=project_id)


@router.get(
    "/workspaces/{workspace_id}/knowledge/stats",
    summary="Count a workspace's knowledge",
    dependencies=[Depends(require_workspace)],
)
def workspace_stats(workspace_id: str, session: SessionDep) -> dict:
    """Report what the workspace's knowledge base holds, across its projects.

    Args:
        workspace_id: The workspace.
        session: Database session.

    Returns:
        A `KnowledgeStats` (see the project endpoint). Counts are 0 for a
        workspace with nothing indexed yet.

    Raises:
        HTTPException: 404 if the workspace does not exist.
    """
    return _stats(session, workspace_id=workspace_id)


@router.post(
    "/projects/{project_id}/knowledge/reindex",
    summary="Rebuild a project's knowledge index",
    dependencies=[Depends(require_project)],
)
def reindex(project_id: str, session: SessionDep) -> dict:
    """Rebuild the project's knowledge index from its sheets, documents, issues and lessons.

    Text that has not changed keeps its embedding, so calling this again is
    cheap. Use it after changing the embedding provider, or when the stats
    show a fallback.

    Args:
        project_id: The project.
        session: Database session.

    Returns:
        {"indexed": int, "skipped": int}: chunks embedded now, and chunks
        left as they were.

    Raises:
        HTTPException: 404 if the project does not exist; 500 if the
            rebuild failed (nothing is changed in that case).
    """
    if session.get(Project, project_id) is None:
        raise HTTPException(404, detail="Project not found.")
    try:
        result = rebuild_project(session, project_id)
        session.commit()
    except Exception as exc:  # noqa: BLE001 - reported to the person who asked
        session.rollback()
        raise HTTPException(
            500, detail="The knowledge index could not be rebuilt. Nothing was changed; try again."
        ) from exc
    return result


@router.get(
    "/projects/{project_id}/graph",
    summary="Show what an element is linked to",
    dependencies=[Depends(require_project)],
)
def project_graph(
    project_id: str,
    session: SessionDep,
    element_id: Annotated[str | None, Query()] = None,
    tag: Annotated[str | None, Query(max_length=40)] = None,
    hops: Annotated[int, Query(ge=1, le=3)] = 2,
) -> dict:
    """Return the graph around one element, or around every element with a tag.

    Follows recorded links (scheduled by, dimension of, references,
    supports, same position), the sheet each element is on, the issues
    pinned on it, the rules behind those issues, the guideline passages the
    rules quote, and the lessons drawn from the issues.

    Args:
        project_id: The project.
        element_id: The element to centre on.
        tag: A mark such as "W3", used when no element id is given: the
            graph starts from its tags and schedule rows on the current sheets.
        hops: How many links to follow from the centre, 1 to 3.
        session: Database session.

    Returns:
        A `KnowledgeGraph`: `center`, `nodes` and `edges`. Edges keep their
        true direction (`from` supports `to`). Empty, with a null center,
        when no current sheet has the tag.

    Raises:
        HTTPException: 404 if the project does not exist or the element is
            not in it; 400 if neither `element_id` nor `tag` is given.
    """
    if session.get(Project, project_id) is None:
        raise HTTPException(404, detail="Project not found.")
    try:
        return element_graph(session, project_id, element_id=element_id, tag=tag, hops=hops)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
