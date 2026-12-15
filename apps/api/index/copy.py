"""Private copies of a project, used for the demo (R20.2).

`copy_project()` copies a project's documents, sheets, revisions, views,
elements, links, snap geometry, company documents, rule lists and rules into
a new project with new random ids, so one visitor's actions never affect
another's. The knowledge chunks of the sheets and company documents are
copied too, so the copy can be searched at once. Findings, comments, runs,
notices and model-call logs are not copied. Uploaded files are shared (they
never change), so the copy points at the same blob URLs.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, SQLModel, select

from index.models import (
    CompanyDocument,
    Document,
    Element,
    Link,
    Project,
    Rule,
    RuleList,
    Sheet,
    SheetRevision,
    SnapGeometry,
    View,
    new_id,
)
from knowledge.indexing import copy_project_chunks

# Columns that hold ids of other copied rows.
_ID_COLUMNS = (
    "project_id",
    "document_id",
    "sheet_id",
    "sheet_revision_id",
    "view_id",
    "from_element_id",
    "to_element_id",
    "rule_list_id",
    "source_document_id",
)


def _remap(value: Any, ids: dict[str, str]) -> Any:
    # Replace any string that is a copied row's id, at any depth of JSON.
    if isinstance(value, str):
        return ids.get(value, value)
    if isinstance(value, list):
        return [_remap(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: _remap(v, ids) for k, v in value.items()}
    return value


def _clone(row: SQLModel, ids: dict[str, str], new_pk: str | None = None) -> SQLModel:
    data = row.model_dump()
    for key, value in list(data.items()):
        if key in _ID_COLUMNS and isinstance(value, str):
            data[key] = ids.get(value, value)
        elif isinstance(value, list | dict):
            data[key] = _remap(value, ids)
    if new_pk is not None:
        data["id"] = new_pk
    return type(row)(**data)


def copy_project(session: Session, source_id: str, name: str | None = None) -> Project:
    """Copy a project's index and rules into a new project.

    Args:
        session: Open database session (flushed, not committed).
        source_id: The project to copy, e.g. the demo template.
        name: The new project's name; the source's name by default.

    Returns:
        The new project, with `copied_from_id` set to the source.

    Raises:
        ValueError: If the source project does not exist.
    """
    source = session.get(Project, source_id)
    if source is None:
        raise ValueError("project to copy not found")
    project = Project(name=name or source.name, copied_from_id=source.id, is_demo_template=False)
    ids: dict[str, str] = {source.id: project.id}

    docs = list(session.exec(select(Document).where(Document.project_id == source_id)))
    sheets = list(session.exec(select(Sheet).where(Sheet.project_id == source_id)))
    revs = list(session.exec(select(SheetRevision).where(SheetRevision.project_id == source_id)))
    rev_ids = [r.id for r in revs]
    views = (
        list(session.exec(select(View).where(View.sheet_revision_id.in_(rev_ids))))
        if rev_ids
        else []
    )  # type: ignore[attr-defined]
    elements = list(session.exec(select(Element).where(Element.project_id == source_id)))
    links = list(session.exec(select(Link).where(Link.project_id == source_id)))
    snaps = (
        list(session.exec(select(SnapGeometry).where(SnapGeometry.sheet_revision_id.in_(rev_ids))))
        if rev_ids
        else []
    )  # type: ignore[attr-defined]
    company_docs = list(
        session.exec(select(CompanyDocument).where(CompanyDocument.project_id == source_id))
    )
    lists = list(session.exec(select(RuleList).where(RuleList.project_id == source_id)))
    rules = list(session.exec(select(Rule).where(Rule.project_id == source_id)))

    # First give every copied row its new id, so references inside JSON
    # (e.g. an element naming another element) can be remapped too.
    for row in [*docs, *sheets, *revs, *views, *elements, *links, *company_docs, *lists, *rules]:
        ids[row.id] = new_id()

    # Parents before children, flushed in stages, so foreign keys hold.
    session.add(project)
    session.flush()
    session.add_all([_clone(r, ids, ids[r.id]) for r in docs + sheets + company_docs])
    session.flush()
    session.add_all([_clone(r, ids, ids[r.id]) for r in revs])
    session.flush()
    session.add_all([_clone(r, ids, ids[r.id]) for r in views + elements + links])
    session.add_all([_clone(r, ids) for r in snaps])  # primary key is the (remapped) revision id
    session.flush()
    for rl in lists:
        clone = _clone(rl, ids, ids[rl.id])
        if rl.key.startswith("company-"):
            old_doc = rl.key.removeprefix("company-")
            clone.key = "company-" + ids.get(old_doc, old_doc)  # type: ignore[attr-defined]
        session.add(clone)
    session.flush()
    session.add_all([_clone(r, ids, ids[r.id]) for r in rules])
    session.flush()
    # The copy is searchable at once: it takes the source's knowledge chunks,
    # embeddings included. A failure is logged there, never raised.
    copy_project_chunks(session, source_id, project.id, ids)
    return project
