"""Demo project: a private, already-read copy of sample set A per visitor (R20.2, R20.3).

`POST /projects/demo` builds the demo template on its first call (stores the
set A revision A sample PDFs, registers them, reads every sheet and builds
the links, using the reader's functions), then returns a fresh copy of it
for the visitor, without findings. The two one-click demo steps register the
revision B drawings and the practice checklist exactly as uploads would. A
new guest's workspace also gets the made-up company library
(`company.demo_pack`), already processed.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import update
from sqlmodel import Session, col, select

import storage
from auth.access import UserDep, require_project
from company.demo_pack import seed_demo_company_pack
from company.rules_from_docs import ingest_company_document
from config import get_settings
from db import get_session, session_scope
from index.copy import copy_project
from index.models import (
    CompanyDocument,
    Document,
    KnowledgeChunk,
    Project,
    Rule,
    RuleList,
    Sheet,
    SheetRevision,
    View,
)
from routers.projects import workspace_for_new_project
from rules.seed import seed_project_rules

router = APIRouter(tags=["demo"])
SessionDep = Annotated[Session, Depends(get_session)]
log = logging.getLogger("drc.demo")

SET = "set-a"
TEMPLATE_NAME = "12 Example Street, Sampleton (made-up sample)"
COPY_NAME = "12 Example Street, Sampleton (demo copy)"
REV_A_FILES = (
    ("set-a-rev-a-architectural.pdf", "architectural"),
    ("set-a-rev-a-structural.pdf", "structural"),
)
REV_B_FILE = "set-a-rev-b-architectural.pdf"
CHECKLIST_FILE = "practice-qa-checklist.md"

_template_lock = threading.Lock()


def _sample(name: str) -> Path:
    path = get_settings().samples_dir / SET / name
    if not path.is_file():
        raise HTTPException(503, detail=f"The sample file {name} is not available on this server.")
    return path


def project_out(project: Project) -> dict:
    """Return a project in the REST shape `Project`."""
    return {
        "id": project.id,
        "workspace_id": project.workspace_id,
        "name": project.name,
        "created_at": project.created_at.isoformat(),
        "is_demo": bool(project.is_demo_template or project.copied_from_id),
    }


def document_out(doc: Document) -> dict:
    """Return a document in the REST shape `DocumentOut`."""
    return {
        "id": doc.id,
        "file_name": doc.file_name,
        "discipline": doc.discipline,
        "page_count": doc.page_count,
        "created_at": doc.created_at.isoformat(),
    }


def revision_out(session: Session, rev: SheetRevision, doc: Document) -> dict:
    """Return a sheet revision in the REST shape `SheetRevisionOut`."""
    sheet = session.get(Sheet, rev.sheet_id) if rev.sheet_id else None
    views = session.exec(select(View).where(View.sheet_revision_id == rev.id))
    return {
        "id": rev.id,
        "sheet_id": rev.sheet_id,
        "document_id": rev.document_id,
        "page_index": rev.page_index,
        "discipline": rev.discipline,
        "sheet_number": sheet.sheet_number if sheet else None,
        "title": sheet.title if sheet else None,
        "revision": rev.revision,
        "status": rev.status,
        "status_reason": rev.status_reason,
        "scale_status": rev.scale_status,
        "needs_confirmation": rev.needs_confirmation,
        "revision_conflict": rev.revision_conflict,
        "width_pt": rev.width_pt,
        "height_pt": rev.height_pt,
        "is_current": rev.is_current,
        "element_counts": dict(rev.element_counts or {}),
        "layers": list(rev.layers or []),
        "warnings": list(rev.warnings or []),
        "file_url": storage.browser_url(doc.blob_url),
        "views": [
            {
                "id": v.id,
                "name": v.name,
                "bbox_pt": v.bbox_pt,
                "scale_denominator": v.scale_denominator,
                "origin_pt": v.origin_pt,
                "source": v.source,
            }
            for v in views
        ],
    }


def ensure_demo_template() -> str:
    """Return the demo template's id, building it on the first call.

    Building stores the set A revision A PDFs, registers them, reads every
    sheet and builds the links (reader functions). Only one request builds
    it at a time, in one transaction, so a failed build leaves nothing behind.

    Returns:
        The template project's id.

    Raises:
        HTTPException: 503 if the sample files are missing or reading failed.
    """
    from index.documents import register_document
    from index.links import build_project_links
    from reader.pipeline import ingest_sheet_revision

    with _template_lock:
        with session_scope() as session:
            existing = session.exec(select(Project).where(Project.is_demo_template == True)).first()  # noqa: E712
            if existing is not None:
                return existing.id
        files = [(_sample(name), discipline) for name, discipline in REV_A_FILES]
        try:
            with session_scope() as session:
                project = Project(name=TEMPLATE_NAME, is_demo_template=False)
                session.add(project)
                session.flush()
                seed_project_rules(session, project.id)
                for path, discipline in files:
                    blob = storage.save_bytes(path.read_bytes(), path.name)
                    _doc, revs = register_document(session, project.id, blob, path.name, discipline)
                    session.flush()
                    for rev in revs:
                        ingest_sheet_revision(session, rev.id)
                        session.flush()
                build_project_links(session, project.id)
                project.is_demo_template = True  # only marked once fully built
                session.add(project)
                template_id = project.id
        except NotImplementedError as exc:
            raise HTTPException(503, detail="The drawing reader is not available yet.") from exc
        log.info("demo template built project=%s", template_id)
        return template_id


class DemoIn(BaseModel):
    """Optional body of POST /projects/demo.

    Attributes:
        workspace_id: The workspace the demo copy joins; leave out for none.
    """

    workspace_id: str | None = None


def copy_demo_into(
    session: Session, template_id: str, workspace_id: str | None, *, company_pack: bool = False
) -> Project:
    """Copy the demo template into a workspace; the caller commits.

    Args:
        session: Open database session.
        template_id: The template's id, from `ensure_demo_template()`.
        workspace_id: The workspace the copy joins; None for no workspace.
        company_pack: Also give the workspace the made-up company library
            (`company.demo_pack`), processed, when it has none yet; for a new
            guest's workspace.

    Returns:
        The new project, flushed.
    """
    project = copy_project(session, template_id, COPY_NAME)
    if workspace_id:
        project.workspace_id = workspace_id
        session.add(project)
        session.flush()
        # The copy may have been indexed for search before it had a
        # workspace; its knowledge chunks, rule lists, rules and company
        # documents join the workspace with it.
        for model in (KnowledgeChunk, RuleList, Rule, CompanyDocument):
            session.exec(
                update(model)
                .where(col(model.project_id) == project.id)
                .values(workspace_id=workspace_id)
            )
        if company_pack:
            seed_demo_company_pack(session, workspace_id)
    return project


@router.post("/projects/demo")
def create_demo_project(user: UserDep, body: DemoIn | None = None) -> dict:
    """Open the demo: a fresh private copy of the sample project, already read (R20.2).

    The copy has no issues yet. The first call on a new database also builds
    the template it copies from, which takes a few seconds.

    Args:
        user: The signed-in person.
        body: Optional; `{"workspace_id": "..."}` puts the copy in that
            workspace, which must be one of the person's. Without it the copy
            joins the person's first workspace (or none, with accounts off).

    Returns:
        The new `Project`, with `workspace_id`.

    Raises:
        HTTPException: 401 without a session; 404 if `workspace_id` is not
            one of the person's workspaces; 400 if they have none; 503 if the
            demo template cannot be built.
    """
    with session_scope() as session:
        workspace_id = workspace_for_new_project(session, user, body.workspace_id if body else None)
    template_id = ensure_demo_template()
    with session_scope() as session:
        return project_out(copy_demo_into(session, template_id, workspace_id))


def _register(session: Session, project_id: str, name: str, discipline: str) -> dict:
    from index.documents import register_document

    if session.get(Project, project_id) is None:
        raise HTTPException(404, detail="Project not found.")
    path = _sample(name)
    blob = storage.save_bytes(path.read_bytes(), path.name)
    try:
        doc, revs = register_document(session, project_id, blob, path.name, discipline)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    session.commit()
    session.refresh(doc)
    return {
        "document": document_out(doc),
        "sheet_revisions": [revision_out(session, r, doc) for r in revs],
    }


@router.post("/projects/{project_id}/demo/revision-b", dependencies=[Depends(require_project)])
def demo_revision_b(project_id: str, session: SessionDep) -> dict:
    """Register the revision B drawings (A-101 rev B and A-501 rev B) as an upload (B9).

    The browser then reads each page and finalizes, as for any upload.

    Returns:
        {"document": DocumentOut, "sheet_revisions": SheetRevisionOut[]}.

    Raises:
        HTTPException: 404 if the project does not exist; 503 if the sample is missing.
    """
    return _register(session, project_id, REV_B_FILE, "architectural")


@router.post("/projects/{project_id}/demo/checklist", dependencies=[Depends(require_project)])
async def demo_checklist(project_id: str) -> dict:
    """Add the made-up practice QA checklist as a project document (same as an upload).

    Returns:
        {"company_document": CompanyDocumentOut, "rule_list": RuleListOut, "discarded": int}.

    Raises:
        HTTPException: 404 if the project does not exist; 503 if the sample is missing.
    """
    with session_scope() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(404, detail="Project not found.")
    path = _sample(CHECKLIST_FILE)
    data = path.read_bytes()
    blob = storage.save_bytes(data, path.name)
    return await ingest_company_document(project_id, blob, path.name, data)
