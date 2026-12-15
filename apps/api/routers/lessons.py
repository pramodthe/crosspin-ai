"""Lessons learned endpoints: list, generate, accept or archive, turn into a rule.

A lesson is drawn from the issues one rule raised: what kept happening,
where, how it ended, and what to do about it (contract-v2 section 2,
`knowledge.lessons`). Lessons belong to the workspace, so every project in
it can find them in a knowledge search.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlmodel import Session

from auth.access import require_lesson, require_project, require_workspace
from db import get_session, session_scope
from index.models import Project, Workspace
from knowledge.lessons import (
    LessonWordingError,
    generate_lessons,
    lesson_to_rule,
    list_lessons,
    update_lesson,
)

router = APIRouter(tags=["lessons"])
SessionDep = Annotated[Session, Depends(get_session)]


class LessonPatch(BaseModel):
    """Changes to a lesson; fields left out are not changed.

    Attributes:
        status: "new", "accepted" or "archived".
        title: A new title.
        body: A new body.
        takeaways: The new list of takeaways (replaces the old list).
    """

    status: Literal["new", "accepted", "archived"] | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=4000)
    takeaways: list[Annotated[str, Field(max_length=400)]] | None = Field(
        default=None, max_length=8
    )


@router.get(
    "/projects/{project_id}/lessons",
    summary="List the lessons that concern a project",
    dependencies=[Depends(require_project)],
)
def project_lessons(
    project_id: str,
    session: SessionDep,
    include_archived: Annotated[bool, Query()] = False,
) -> list[dict]:
    """List the lessons first seen in a project or drawn from one of its issues.

    Args:
        project_id: The project.
        include_archived: Also return archived lessons.
        session: Database session.

    Returns:
        `LessonOut[]`: new proposals first, then accepted lessons, the most
        recently updated first within each. Empty if there are none.

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    if session.get(Project, project_id) is None:
        raise HTTPException(404, detail="Project not found.")
    return list_lessons(session, project_id=project_id, include_archived=include_archived)


@router.get(
    "/workspaces/{workspace_id}/lessons",
    summary="List a workspace's lessons",
    dependencies=[Depends(require_workspace)],
)
def workspace_lessons(
    workspace_id: str,
    session: SessionDep,
    include_archived: Annotated[bool, Query()] = False,
) -> list[dict]:
    """List every lesson of a workspace.

    Args:
        workspace_id: The workspace.
        include_archived: Also return archived lessons.
        session: Database session.

    Returns:
        `LessonOut[]`: new proposals first, then accepted lessons, the most
        recently updated first within each. Empty if there are none.

    Raises:
        HTTPException: 404 if the workspace does not exist.
    """
    if session.get(Workspace, workspace_id) is None:
        raise HTTPException(404, detail="Workspace not found.")
    return list_lessons(session, workspace_id=workspace_id, include_archived=include_archived)


@router.post(
    "/projects/{project_id}/lessons/generate",
    summary="Propose lessons from a project's issues",
    dependencies=[Depends(require_project)],
)
async def generate(project_id: str) -> list[dict]:
    """Propose lessons from the issues that were resolved or dismissed, or that recur.

    There is one lesson per rule and workspace: generating again updates a
    proposal nobody has touched, and leaves accepted, edited and archived
    lessons' wording alone. The model writes the wording when it is
    available, a template otherwise; no lesson states that anything is
    compliant, correct or safe.

    Args:
        project_id: The project whose issues are looked at.

    Returns:
        `LessonOut[]`: the proposals written now, all with status "new".
        Empty if no rule's issues qualify yet.

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    with session_scope() as session:  # nothing is held open while the model writes
        if session.get(Project, project_id) is None:
            raise HTTPException(404, detail="Project not found.")
    return await generate_lessons(project_id)


@router.patch(
    "/lessons/{lesson_id}",
    summary="Accept, archive or edit a lesson",
    dependencies=[Depends(require_lesson)],
)
def patch_lesson(lesson_id: str, body: LessonPatch, session: SessionDep) -> dict:
    """Change a lesson's status or wording.

    An archived lesson leaves the knowledge search and is never proposed
    again; an accepted or edited one keeps its wording when lessons are
    generated again.

    Args:
        lesson_id: The lesson.
        body: The new status, title, body or takeaways.
        session: Database session.

    Returns:
        The updated `LessonOut`.

    Raises:
        HTTPException: 404 if the lesson does not exist; 400 if the new
            wording states that something is compliant, correct or safe, or
            the title or body is blank.
    """
    try:
        return update_lesson(session, lesson_id, body.model_dump(exclude_unset=True))
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except (LessonWordingError, ValueError) as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.post(
    "/lessons/{lesson_id}/rule",
    summary="Turn a lesson into a rule",
    dependencies=[Depends(require_lesson)],
)
async def make_rule(lesson_id: str) -> dict:
    """Add the lesson's first takeaway as a rule in its project's own rule list.

    The rule is compiled like any rule a person types and starts
    unconfirmed, so it runs in no review until someone confirms it in the
    rules panel. Calling this twice returns the same rule.

    Args:
        lesson_id: The lesson.

    Returns:
        The `RuleOut`, with `confirmed` false, its `interpretation` and, for
        lookup rules, `dry_run_count`.

    Raises:
        HTTPException: 404 if the lesson, or the project it came from, does
            not exist.
    """
    try:
        return await lesson_to_rule(lesson_id)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
