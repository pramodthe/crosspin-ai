"""The company knowledge base: library, context graph, review queue, project switches.

`docs/company-knowledge.md` section 4. Every route checks that the person
belongs to the workspace that holds what its path names (404 otherwise, the
same as for an id that does not exist).

Uploading is two steps: `POST /uploads` stores the file, then
`POST /workspaces/{id}/company-documents` registers it. Processing runs in the
background (`company.worker`); poll `GET /workspaces/{id}/company-documents`
or `GET /company-documents/{id}` for `status` and `progress`.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlmodel import Session

from auth.access import (
    UserDep,
    require_company_document,
    require_company_entity,
    require_company_relation,
    require_project,
    require_workspace,
)
from company import graph_query as graph
from company.library import (
    delete_document,
    project_sources,
    set_project_source,
    workspace_documents,
)
from company.out import document_detail, document_out
from company.pipeline import WORKING, create_document
from company.readers import SUPPORTED_SUFFIXES, SUPPORTED_TEXT, suffix_of
from company.worker import worker
from db import get_session
from index.models import (
    ENTITY_TYPES,
    CompanyDocument,
    CompanyEntity,
    CompanyRelation,
    Project,
    Workspace,
)

router = APIRouter(tags=["company"])
SessionDep = Annotated[Session, Depends(get_session)]

Kind = Literal[
    "requirements", "past_review",
    "standard", "specification", "details", "spreadsheet", "past_project", "other",
]  # fmt: skip
EntityType = Literal[
    "standard", "clause", "requirement", "element_type", "material", "product", "detail",
    "discipline", "organisation", "project", "issue_pattern", "term",
]  # fmt: skip
RelationType = Literal[
    "part_of", "requires", "applies_to", "cites", "uses", "supplied_by", "detail_for",
    "seen_in", "caused_by", "responsible", "supersedes", "related_to",
]  # fmt: skip
Status = Literal["proposed", "confirmed", "rejected"]

_BUSY = "This document is being processed; wait until it is ready or failed."


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------


class CompanyDocumentIn(BaseModel):
    """A file stored with `POST /uploads`, to add to the company library."""

    blob_url: str = Field(min_length=1, description="The `blob_url` from `POST /uploads`.")
    file_name: str = Field(min_length=1, max_length=255, description="e.g. qa-checklist.md")
    kind: Kind | None = Field(
        default=None, description="What it is; left out, it is guessed from the name and text."
    )


class CompanyDocumentPatch(BaseModel):
    """A change to a company document."""

    kind: Kind = Field(description="What it is; a change processes the document again.")


def _document(session: Session, document_id: str) -> CompanyDocument:
    doc = session.get(CompanyDocument, document_id)
    if doc is None:
        raise HTTPException(404, detail="Company document not found.")
    return doc


@router.post(
    "/workspaces/{workspace_id}/company-documents", dependencies=[Depends(require_workspace)]
)
def add_document(
    workspace_id: str, body: CompanyDocumentIn, session: SessionDep, user: UserDep
) -> dict:
    """Add an uploaded file to the company library and queue it for processing.

    Answers at once with status "queued". `kind` "requirements" (what to
    follow) or "past_review" (marked-up PDFs, review letters, RFI and
    comment registers) picks the group; older kinds still work, and with no
    kind it is guessed from the name and contents. The background worker
    then reads it: a requirement is indexed, its entities and relations
    extracted and its checks proposed; a past review has its comments read,
    grouped into recurring problems with suggested checks, and indexed.
    Every project of the workspace uses it unless a project switches it off.

    Args:
        workspace_id: The workspace (the company).
        body: The stored file and, optionally, its kind.
        session: Database session.
        user: The person uploading it.

    Returns:
        `CompanyDocumentOut`, status "queued".

    Raises:
        HTTPException: 404 if the workspace does not exist; 400 if the file
            type cannot be read.
    """
    if session.get(Workspace, workspace_id) is None:
        raise HTTPException(404, detail="Workspace not found. Check the link.")
    if suffix_of(body.file_name) not in SUPPORTED_SUFFIXES:
        raise HTTPException(400, detail=f"Company documents must be {SUPPORTED_TEXT}.")
    doc = create_document(
        session,
        workspace_id=workspace_id,
        project_id=None,
        blob_url=body.blob_url,
        file_name=body.file_name,
        kind=body.kind,
        uploaded_by=user.id if user else None,
    )
    session.commit()
    worker.enqueue(doc.id)
    return document_out(session, doc)


@router.get(
    "/workspaces/{workspace_id}/company-documents", dependencies=[Depends(require_workspace)]
)
def list_documents(
    workspace_id: str,
    session: SessionDep,
    group: Annotated[
        Literal["requirements", "past_reviews"] | None,
        Query(description="List one group only: requirements or past_reviews."),
    ] = None,
) -> list[dict]:
    """List the company library: company-wide documents and projects' own uploads.

    Args:
        workspace_id: The workspace.
        session: Database session.
        group: "requirements" or "past_reviews" to list one group; both when
            left out.

    Returns:
        `CompanyDocumentOut[]`, newest first, each with its `group`, signed
        `file_url` and `learned` counts; a project-only upload has
        `project_id` and `project_name`; `used_by_projects` counts the
        projects that use each. Empty if there are none.

    Raises:
        HTTPException: 404 if the workspace does not exist.
    """
    try:
        return workspace_documents(session, workspace_id, group)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc


@router.get(
    "/company-documents/{company_document_id}",
    dependencies=[Depends(require_company_document)],
)
def get_document(company_document_id: str, session: SessionDep) -> dict:
    """Return a company document with its text, page by page.

    Returns:
        `CompanyDocumentOut` plus `pages` ([{page, lines, title?,
        title_block?, thumbnail_url?}]) and `tables` (spreadsheets).

    Raises:
        HTTPException: 404 if the document does not exist.
    """
    return document_detail(session, _document(session, company_document_id))


@router.post(
    "/company-documents/{company_document_id}/retry",
    dependencies=[Depends(require_company_document)],
)
def retry_document(company_document_id: str, session: SessionDep) -> dict:
    """Process a document again (after a failure, or to refresh it).

    People's confirmed and rejected entities, relations and rules are kept;
    unconfirmed proposals from the earlier run are replaced.

    Returns:
        `CompanyDocumentOut`, status "queued".

    Raises:
        HTTPException: 404 if the document does not exist; 409 while it is
            being processed.
    """
    doc = _document(session, company_document_id)
    if doc.status in WORKING:
        raise HTTPException(409, detail=_BUSY)
    doc.status, doc.error, doc.progress = "queued", None, {"step": "queued"}
    session.add(doc)
    session.commit()
    worker.enqueue(doc.id)
    return document_out(session, doc)


@router.patch(
    "/company-documents/{company_document_id}",
    dependencies=[Depends(require_company_document)],
)
def patch_document(
    company_document_id: str, body: CompanyDocumentPatch, session: SessionDep
) -> dict:
    """Change what kind of document it is; a new kind processes it again.

    Returns:
        `CompanyDocumentOut`; status "queued" when the kind changed.

    Raises:
        HTTPException: 404 if the document does not exist; 409 while it is
            being processed.
    """
    doc = _document(session, company_document_id)
    if doc.status in WORKING:
        raise HTTPException(409, detail=_BUSY)
    changed = doc.kind != body.kind
    doc.kind = body.kind
    doc.extraction = {**(doc.extraction or {}), "kind_given": True}
    if changed:
        doc.status, doc.error, doc.progress = "queued", None, {"step": "queued"}
    session.add(doc)
    session.commit()
    if changed:
        worker.enqueue(doc.id)
    return document_out(session, doc)


@router.delete(
    "/company-documents/{company_document_id}",
    dependencies=[Depends(require_company_document)],
)
def remove_document(company_document_id: str, session: SessionDep) -> dict:
    """Delete a company document and what only it backed.

    Its passages, quotes, the entities and relations only it backed (unless
    a person made or confirmed them), its unconfirmed rules and the projects'
    switches for it go; confirmed rules stay with their quote text.

    Returns:
        {"deleted": id, "chunks", "entities", "relations", "rules_deleted",
        "rules_kept"} (counts removed or kept).

    Raises:
        HTTPException: 404 if the document does not exist; 409 while it is
            being processed.
    """
    doc = _document(session, company_document_id)
    if doc.status in WORKING:
        raise HTTPException(409, detail=_BUSY)
    result = delete_document(session, doc)
    session.commit()
    return result


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------


def _split(value: str | None) -> list[str] | None:
    items = [v.strip() for v in (value or "").split(",") if v.strip()]
    return items or None


@router.get("/workspaces/{workspace_id}/company-graph", dependencies=[Depends(require_workspace)])
def get_graph(
    workspace_id: str,
    session: SessionDep,
    types: Annotated[
        str | None, Query(description="Entity types, comma-separated, e.g. standard,clause.")
    ] = None,
    status: Annotated[
        str | None, Query(description="Statuses, comma-separated; default proposed,confirmed.")
    ] = None,
    q: Annotated[str, Query(max_length=200, description="Name contains, e.g. lintel.")] = "",
    focus: Annotated[str | None, Query(description="An entity id to centre on.")] = None,
    hops: Annotated[int, Query(ge=1, le=2, description="Relations away from focus.")] = 1,
    limit: Annotated[int, Query(ge=1, le=2000, description="Most nodes returned.")] = 300,
) -> dict:
    """Return the company context graph, or the neighbourhood of one entity.

    Args:
        workspace_id: The workspace.
        session: Database session.
        types: Entity types to show; all when left out.
        status: Statuses to show; proposed and confirmed when left out
            (rejected ones are hidden unless asked for).
        q: Show entities whose name or an alias contains this.
        focus: Centre on this entity and show what is up to `hops` away.
        hops: 1 or 2.
        limit: The most nodes to return.

    Returns:
        {"nodes": [{id, type, name, status, mention_count}], "edges": [{id,
        source, target, type, status}], "truncated": bool}; most-mentioned
        first.

    Raises:
        HTTPException: 404 if the workspace or the focus entity does not
            exist; 422 for an unknown type or status.
    """
    if session.get(Workspace, workspace_id) is None:
        raise HTTPException(404, detail="Workspace not found. Check the link.")
    wanted_types = _split(types)
    wanted_status = _split(status)
    bad = [t for t in wanted_types or [] if t not in ENTITY_TYPES] + [
        s for s in wanted_status or [] if s not in ("proposed", "confirmed", "rejected")
    ]
    if bad:
        raise HTTPException(422, detail=f"Unknown type or status: {', '.join(bad)}.")
    try:
        return graph.workspace_graph(
            session,
            workspace_id,
            types=wanted_types,
            statuses=wanted_status,
            q=q,
            focus=focus,
            hops=hops,
            limit=limit,
        )
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc


def _entity(session: Session, entity_id: str) -> CompanyEntity:
    entity = session.get(CompanyEntity, entity_id)
    if entity is None:
        raise HTTPException(404, detail="Entity not found.")
    return entity


@router.get("/company-entities/{entity_id}", dependencies=[Depends(require_company_entity)])
def get_entity(entity_id: str, session: SessionDep) -> dict:
    """Return one entity with every quote that backs it, its relations and its projects.

    A merged entity is returned as it is, with `merged_into` naming the one
    it joined.

    Returns:
        The entity's fields plus `mentions` [{document_id, file_name, page,
        line, quote}], `relations` [{id, type, direction, other, status,
        mentions}] and `projects` [{id, name}] (where its name appears in
        drawings).

    Raises:
        HTTPException: 404 if the entity does not exist.
    """
    return graph.entity_detail(session, _entity(session, entity_id))


class EntityIn(BaseModel):
    """An entity a person adds by hand."""

    type: EntityType
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)
    attributes: dict[str, str] = Field(default_factory=dict)


class EntityPatch(BaseModel):
    """A person's change to an entity; leave out what stays the same."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    type: EntityType | None = None
    description: str | None = Field(default=None, max_length=1000)
    status: Status | None = None
    merge_into: str | None = Field(
        default=None, description="Merge this entity into that one (its quotes and relations move)."
    )


@router.post(
    "/workspaces/{workspace_id}/company-entities", dependencies=[Depends(require_workspace)]
)
def add_entity(workspace_id: str, body: EntityIn, session: SessionDep) -> dict:
    """Add an entity by hand; it starts confirmed, with origin "person".

    Returns:
        The entity, as `GET /company-entities/{id}` returns it.

    Raises:
        HTTPException: 404 if the workspace does not exist; 400 for an empty
            name; 409 if an entity of this type and name exists.
    """
    if session.get(Workspace, workspace_id) is None:
        raise HTTPException(404, detail="Workspace not found. Check the link.")
    try:
        entity = graph.create_entity(
            session,
            workspace_id,
            type_=body.type,
            name=body.name,
            description=body.description,
            attributes=body.attributes,
        )
    except graph.Conflict as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    session.commit()
    return graph.entity_detail(session, entity)


@router.patch("/company-entities/{entity_id}", dependencies=[Depends(require_company_entity)])
def patch_entity(entity_id: str, body: EntityPatch, session: SessionDep) -> dict:
    """Rename, retype, describe, confirm or reject an entity, or merge it into another.

    A rename keeps the old name as an alias. With `merge_into`, the other
    changes are made first, then the entity's quotes, relations and names
    move to the target.

    Returns:
        The entity that remains (the target after a merge), as
        `GET /company-entities/{id}` returns it.

    Raises:
        HTTPException: 404 if the entity or merge target does not exist; 400
            for an empty name or a merge into itself; 409 if the new name and
            type belong to another entity.
    """
    entity = _entity(session, entity_id)
    if entity.merged_into:
        raise HTTPException(409, detail="This entity was merged into another; change that one.")
    try:
        result = graph.update_entity(
            session,
            entity,
            name=body.name,
            type_=body.type,
            description=body.description,
            status=body.status,
            merge_into=body.merge_into,
        )
    except graph.Conflict as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, detail="Entity to merge into not found.") from exc
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    session.commit()
    return graph.entity_detail(session, result)


class RelationIn(BaseModel):
    """A relation a person adds by hand between two entities of the workspace."""

    source_id: str
    type: RelationType
    target_id: str


class RelationPatch(BaseModel):
    """A person's decision on a relation."""

    status: Status


def _relation(session: Session, relation_id: str) -> CompanyRelation:
    relation = session.get(CompanyRelation, relation_id)
    if relation is None:
        raise HTTPException(404, detail="Relation not found.")
    return relation


@router.post(
    "/workspaces/{workspace_id}/company-relations", dependencies=[Depends(require_workspace)]
)
def add_relation(workspace_id: str, body: RelationIn, session: SessionDep) -> dict:
    """Add a relation by hand (confirmed, origin "person"), or confirm it if it exists.

    Returns:
        The relation with `source_entity`, `target_entity` and `mentions`.

    Raises:
        HTTPException: 404 if the workspace or either entity is not found in
            it; 400 if both ends are the same entity.
    """
    if session.get(Workspace, workspace_id) is None:
        raise HTTPException(404, detail="Workspace not found. Check the link.")
    try:
        relation = graph.create_relation(
            session, workspace_id, body.source_id, body.type, body.target_id
        )
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    session.commit()
    return graph.relation_out(session, relation)


@router.patch("/company-relations/{relation_id}", dependencies=[Depends(require_company_relation)])
def patch_relation(relation_id: str, body: RelationPatch, session: SessionDep) -> dict:
    """Confirm, reject or re-propose a relation.

    Returns:
        The relation with `source_entity`, `target_entity` and `mentions`.

    Raises:
        HTTPException: 404 if the relation does not exist.
    """
    relation = _relation(session, relation_id)
    relation.status = body.status
    session.add(relation)
    session.commit()
    return graph.relation_out(session, relation)


@router.delete("/company-relations/{relation_id}", dependencies=[Depends(require_company_relation)])
def remove_relation(relation_id: str, session: SessionDep) -> dict:
    """Delete a relation and the quotes that back it.

    A later run of the document may propose it again; reject it instead to
    keep it out.

    Returns:
        {"deleted": id}.

    Raises:
        HTTPException: 404 if the relation does not exist.
    """
    relation = _relation(session, relation_id)
    graph.delete_relation(session, relation)
    session.commit()
    return {"deleted": relation_id}


# ---------------------------------------------------------------------------
# Review queue
# ---------------------------------------------------------------------------


class ReviewIn(BaseModel):
    """Ids of entities and relations to confirm or reject."""

    confirm: list[str] = Field(default_factory=list, max_length=2000)
    reject: list[str] = Field(default_factory=list, max_length=2000)


@router.get("/workspaces/{workspace_id}/company-review", dependencies=[Depends(require_workspace)])
def get_review(
    workspace_id: str,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500, description="Most of each kind returned.")] = 50,
) -> dict:
    """Return the proposed entities and relations waiting for review, most-mentioned first.

    Returns:
        {"entities": [...], "relations": [...], "total": int}; each item
        has its first quotes (`mentions`), each relation its two entities.
        `total` counts everything waiting, not only what is returned.

    Raises:
        HTTPException: 404 if the workspace does not exist.
    """
    if session.get(Workspace, workspace_id) is None:
        raise HTTPException(404, detail="Workspace not found. Check the link.")
    return graph.review_queue(session, workspace_id, limit)


@router.post("/workspaces/{workspace_id}/company-review", dependencies=[Depends(require_workspace)])
def post_review(workspace_id: str, body: ReviewIn, session: SessionDep) -> dict:
    """Confirm and reject entities and relations in bulk.

    Confirming a relation also confirms its proposed entities. Ids that are
    not in this workspace are counted in `not_found` and left alone.

    Returns:
        {"confirmed": n, "rejected": n, "not_found": n}.

    Raises:
        HTTPException: 404 if the workspace does not exist; 400 if an id is
            in both lists.
    """
    if session.get(Workspace, workspace_id) is None:
        raise HTTPException(404, detail="Workspace not found. Check the link.")
    try:
        counts = graph.apply_review(session, workspace_id, body.confirm, body.reject)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    session.commit()
    return counts


# ---------------------------------------------------------------------------
# A project's switches
# ---------------------------------------------------------------------------


class SourceSwitch(BaseModel):
    """Whether a project uses one company document."""

    enabled: bool


def _project(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, detail="Project not found.")
    return project


@router.get("/projects/{project_id}/company-sources", dependencies=[Depends(require_project)])
def get_sources(project_id: str, session: SessionDep) -> list[dict]:
    """List the company-wide documents and whether this project uses each.

    Returns:
        `CompanyDocumentOut[]` with `enabled`, newest first. Empty for a
        project in no workspace.

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    return project_sources(session, _project(session, project_id))


@router.put(
    "/projects/{project_id}/company-sources/{company_document_id}",
    dependencies=[Depends(require_project), Depends(require_company_document)],
)
def put_source(
    project_id: str, company_document_id: str, body: SourceSwitch, session: SessionDep
) -> list[dict]:
    """Switch a company document on or off for one project (the opt-out).

    Switched off, the project's agents do not see its passages, entities or
    rules; other projects are not affected.

    Returns:
        The project's list, as `GET /projects/{id}/company-sources`.

    Raises:
        HTTPException: 404 if the project does not exist, or the document is
            not a company-wide document of the project's workspace.
    """
    project = _project(session, project_id)
    try:
        set_project_source(session, project, company_document_id, body.enabled)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    session.commit()
    return project_sources(session, project)
