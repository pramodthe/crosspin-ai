"""A project's own company documents: upload a checklist, get proposed rules (R16).

The company library (`routers/company_graph.py`) is where a practice's
documents usually go; this route keeps a document private to one project
and processes it before answering.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import storage
from auth.access import UserDep, require_project
from company.ingest import UnsupportedDocument
from company.rules_from_docs import ingest_company_document
from db import session_scope
from index.models import Project

router = APIRouter(tags=["company"])


class CompanyDocumentIn(BaseModel):
    """An uploaded company document (from `POST /uploads`)."""

    blob_url: str = Field(min_length=1)
    file_name: str = Field(min_length=1, max_length=255)
    kind: (
        Literal[
            "requirements",
            "past_review",
            "standard",
            "specification",
            "details",
            "spreadsheet",
            "past_project",
            "other",
        ]  # fmt: skip
        | None
    ) = Field(default=None, description="What it is; a standard or checklist when left out.")


@router.post("/projects/{project_id}/company-documents", dependencies=[Depends(require_project)])
async def add_company_document(project_id: str, body: CompanyDocumentIn, user: UserDep) -> dict:
    """Add a document private to one project, process it, and return its proposed rules.

    The same pipeline as the company library, run before answering: the
    text is read and indexed, entities and relations are extracted into the
    company graph, and rules are proposed with quotes. Rules whose passage is
    not found word for word are discarded (R16.3); the rest start
    unconfirmed (R16.4). Only this project's agents use the document; its
    text is never logged (R21.6).

    Args:
        project_id: The project.
        body: Where the file is stored, its name and, optionally, its kind.
        user: The person uploading it.

    Returns:
        {"company_document": CompanyDocumentOut, "rule_list": RuleListOut
        or null (kinds other than a standard get no rules), "discarded": int}.

    Raises:
        HTTPException: 404 if the project or file does not exist; 400 if the
            file type cannot be read.
    """
    with session_scope() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(404, detail="Project not found.")
    try:
        data = storage.read_bytes(body.blob_url)
    except FileNotFoundError as exc:
        raise HTTPException(
            404, detail="The uploaded file was not found; please upload it again."
        ) from exc
    try:
        return await ingest_company_document(
            project_id,
            body.blob_url,
            body.file_name,
            data,
            kind=body.kind or "standard",
            uploaded_by=user.id if user else None,
        )
    except UnsupportedDocument as exc:
        raise HTTPException(400, detail=str(exc)) from exc
