"""The company library: list, delete and switch off company documents.

`workspace_documents()` lists a workspace's library (company-wide documents
and its projects' own uploads); `delete_document()` removes one with what
only it backed; `project_sources()` and `set_project_source()` are a
project's opt-out switches.
"""

from __future__ import annotations

from sqlmodel import Session, col, or_, select

from company.groups import document_group
from company.learning import remove_document_comments
from company.merge import clear_document_graph, workspace_lock
from company.out import documents_out
from index.models import (
    CompanyDocument,
    Project,
    ProjectSourceSetting,
    Rule,
    RuleList,
    Workspace,
    utcnow,
)
from knowledge.indexing import delete_company_document_chunks


def workspace_documents(
    session: Session, workspace_id: str, group: str | None = None
) -> list[dict]:
    """List a workspace's company documents, newest first.

    Args:
        session: Open database session.
        workspace_id: The workspace.
        group: "requirements" or "past_reviews" to list one group only;
            None lists both.

    Returns:
        `CompanyDocumentOut` dicts: the company-wide documents and every
        project-only upload of its projects (with `project_id` and
        `project_name`). Empty if there are none.

    Raises:
        LookupError: If the workspace does not exist.
    """
    if session.get(Workspace, workspace_id) is None:
        raise LookupError("Workspace not found.")
    projects = list(session.exec(select(Project.id).where(Project.workspace_id == workspace_id)))
    condition = CompanyDocument.workspace_id == workspace_id
    if projects:
        condition = or_(condition, col(CompanyDocument.project_id).in_(projects))
    docs = list(
        session.exec(
            select(CompanyDocument)
            .where(condition)
            .order_by(col(CompanyDocument.created_at).desc(), col(CompanyDocument.id))
        )
    )
    if group:
        docs = [d for d in docs if document_group(d.kind, d.tables) == group]
    return documents_out(session, docs)


def delete_document(session: Session, doc: CompanyDocument) -> dict:
    """Delete a company document and what only it backed; the caller commits.

    Removed: its search chunks, its quotes (mentions), the relations and
    entities they alone backed (unless a person made or confirmed them),
    its unconfirmed rules, its rule list if left empty, projects' switches
    for it, and for a past review its comments (and their chunks), the
    patterns left with no comments and the checks no pattern uses. Confirmed
    rules stay, with their quote text. The file itself stays in the store
    (nothing deletes stored files).

    Returns:
        {"deleted": id, "chunks": n, "entities": n, "relations": n,
        "rules_deleted": n, "rules_kept": n, "comments": n, "patterns": n}.
    """
    graph = {"entities": 0, "relations": 0}
    if doc.workspace_id:
        with workspace_lock(doc.workspace_id):
            graph = clear_document_graph(session, doc.id, keep_rejected=False)
    else:
        graph = clear_document_graph(session, doc.id, keep_rejected=False)
    chunks = delete_company_document_chunks(session, doc.id)
    learned = remove_document_comments(session, doc)
    rules = list(session.exec(select(Rule).where(Rule.source_document_id == doc.id)))
    deleted = [r for r in rules if not r.confirmed]
    for rule in deleted:
        session.delete(rule)
    session.flush()
    rule_list = session.exec(select(RuleList).where(RuleList.key == f"company-{doc.id}")).first()
    if rule_list is not None:
        left = session.exec(select(Rule.id).where(Rule.rule_list_id == rule_list.id)).first()
        if left is None:
            session.delete(rule_list)
    for setting in session.exec(
        select(ProjectSourceSetting).where(ProjectSourceSetting.document_id == doc.id)
    ):
        session.delete(setting)
    session.flush()
    document_id = doc.id
    session.delete(doc)
    session.flush()
    return {
        "deleted": document_id,
        "chunks": chunks,
        "entities": graph["entities"],
        "relations": graph["relations"],
        "rules_deleted": len(deleted),
        "rules_kept": len(rules) - len(deleted),
        "comments": learned["comments"],
        "patterns": learned["patterns"],
    }


def project_sources(session: Session, project: Project) -> list[dict]:
    """List the company-wide documents a project can use, with its switch for each.

    Returns:
        `CompanyDocumentOut` dicts with `enabled` (True unless the project
        switched the document off), newest first. Empty for a project in no
        workspace or a workspace with no company-wide documents.
    """
    if not project.workspace_id:
        return []
    docs = list(
        session.exec(
            select(CompanyDocument)
            .where(
                CompanyDocument.workspace_id == project.workspace_id,
                col(CompanyDocument.project_id).is_(None),
            )
            .order_by(col(CompanyDocument.created_at).desc(), col(CompanyDocument.id))
        )
    )
    off = set(
        session.exec(
            select(ProjectSourceSetting.document_id).where(
                ProjectSourceSetting.project_id == project.id,
                col(ProjectSourceSetting.enabled).is_(False),
            )
        ).all()
    )
    return [{**out, "enabled": out["id"] not in off} for out in documents_out(session, docs)]


def set_project_source(session: Session, project: Project, document_id: str, enabled: bool) -> None:
    """Switch one company-wide document on or off for one project; the caller commits.

    Raises:
        LookupError: If the document is not a company-wide document of the
            project's workspace.
    """
    doc = session.get(CompanyDocument, document_id)
    if (
        doc is None
        or doc.project_id is not None
        or not project.workspace_id
        or doc.workspace_id != project.workspace_id
    ):
        raise LookupError("Company document not found.")
    setting = session.get(ProjectSourceSetting, (project.id, document_id))
    if setting is None:
        setting = ProjectSourceSetting(project_id=project.id, document_id=document_id)
    setting.enabled = enabled
    setting.updated_at = utcnow()
    session.add(setting)
    session.flush()
