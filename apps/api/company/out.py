"""REST shapes of the company knowledge base (`docs/company-knowledge.md` section 4).

`documents_out()` serialises many documents with a fixed number of queries
(counts are grouped, not asked per document); `document_out()` is the same
for one. Entities and relations have a short form (graph nodes, review
items) and a full form (the entity panel).
"""

from __future__ import annotations

from collections import defaultdict

from sqlmodel import Session, col, func, select

import storage
from company.groups import PAST_REVIEWS, document_group
from index.models import (
    CompanyDocument,
    CompanyEntity,
    CompanyRelation,
    EntityMention,
    Project,
    ProjectSourceSetting,
    ReviewComment,
    Rule,
    User,
)


def _iso(value) -> str | None:  # noqa: ANN001
    return value.isoformat() if value is not None else None


def documents_out(session: Session, docs: list[CompanyDocument]) -> list[dict]:
    """Return documents as `CompanyDocumentOut`, in the order given.

    Args:
        session: Open database session.
        docs: The documents, e.g. a workspace's library.

    Returns:
        One dict per document: {id, workspace_id, project_id, project_name,
        file_name, file_url, kind, status, error, progress, page_count,
        row_count, entity_count, relation_count, rule_count, extraction,
        created_at, processed_at, uploaded_by_name, used_by_projects, group,
        learned}. `used_by_projects` counts the workspace's projects that
        have not switched a company-wide document off (1 for a project-only
        one). `group` is "requirements" or "past_reviews"; `learned` is
        {checks_found, checks_on} for requirements and {comments_read,
        reviewers: [names, most comments first], sheets, patterns} for past
        reviews. `file_url` is a signed link that works for about an hour.
    """
    if not docs:
        return []
    ids = [d.id for d in docs]
    entities = dict(
        session.exec(
            select(EntityMention.document_id, func.count(func.distinct(EntityMention.entity_id)))
            .where(col(EntityMention.document_id).in_(ids))
            .group_by(EntityMention.document_id)
        ).all()
    )
    relations = dict(
        session.exec(
            select(EntityMention.document_id, func.count(func.distinct(EntityMention.relation_id)))
            .where(
                col(EntityMention.document_id).in_(ids), col(EntityMention.relation_id).is_not(None)
            )
            .group_by(EntityMention.document_id)
        ).all()
    )
    rules = dict(
        session.exec(
            select(Rule.source_document_id, func.count(col(Rule.id)))
            .where(col(Rule.source_document_id).in_(ids))
            .group_by(Rule.source_document_id)
        ).all()
    )
    project_ids = {d.project_id for d in docs if d.project_id}
    names = (
        dict(
            session.exec(
                select(Project.id, Project.name).where(col(Project.id).in_(project_ids))
            ).all()
        )
        if project_ids
        else {}
    )
    user_ids = {d.uploaded_by for d in docs if d.uploaded_by}
    users = (
        dict(session.exec(select(User.id, User.name).where(col(User.id).in_(user_ids))).all())
        if user_ids
        else {}
    )
    workspaces = {d.workspace_id for d in docs if d.workspace_id and not d.project_id}
    projects_in: dict[str, int] = {}
    switched_off: dict[str, int] = defaultdict(int)
    if workspaces:
        projects_in = dict(
            session.exec(
                select(Project.workspace_id, func.count(col(Project.id)))
                .where(col(Project.workspace_id).in_(workspaces))
                .group_by(Project.workspace_id)
            ).all()
        )
        rows = session.exec(
            select(ProjectSourceSetting.document_id, Project.workspace_id)
            .join(Project, col(Project.id) == col(ProjectSourceSetting.project_id))
            .where(
                col(ProjectSourceSetting.document_id).in_(ids),
                col(ProjectSourceSetting.enabled).is_(False),
            )
        ).all()
        for document_id, workspace_id in rows:
            switched_off[(document_id, workspace_id)] += 1  # type: ignore[index]
    learned = _learned(session, docs, ids)
    out = []
    for d in docs:
        if d.project_id:
            used_by = 1
        else:
            used_by = max(
                0,
                int(projects_in.get(d.workspace_id, 0))  # type: ignore[arg-type]
                - switched_off.get((d.id, d.workspace_id), 0),  # type: ignore[call-overload]
            )
        out.append(
            {
                "id": d.id,
                "workspace_id": d.workspace_id,
                "project_id": d.project_id,
                "project_name": names.get(d.project_id) if d.project_id else None,
                "file_name": d.file_name,
                "file_url": storage.browser_url(d.blob_url),
                "kind": d.kind,
                "status": d.status,
                "error": d.error,
                "progress": dict(d.progress or {}),
                "page_count": d.page_count,
                "row_count": d.row_count,
                "entity_count": int(entities.get(d.id, 0)),
                "relation_count": int(relations.get(d.id, 0)),
                "rule_count": int(rules.get(d.id, 0)),
                "extraction": dict(d.extraction or {}),
                "created_at": _iso(d.created_at),
                "processed_at": _iso(d.processed_at),
                "uploaded_by_name": users.get(d.uploaded_by) if d.uploaded_by else None,
                "used_by_projects": used_by,
                "group": document_group(d.kind, d.tables),
                "learned": learned[d.id],
            }
        )
    return out


def _learned(session: Session, docs: list[CompanyDocument], ids: list[str]) -> dict[str, dict]:
    # What each document taught the Company agent, in two grouped queries.
    checks: dict[str, list[bool]] = defaultdict(list)
    for document_id, enabled, confirmed in session.exec(
        select(Rule.source_document_id, Rule.enabled, Rule.confirmed).where(
            col(Rule.source_document_id).in_(ids)
        )
    ).all():
        checks[document_id].append(bool(enabled and confirmed))  # type: ignore[index]
    comments: dict[str, list[tuple]] = defaultdict(list)
    for row in session.exec(
        select(
            ReviewComment.document_id,
            ReviewComment.reviewer,
            ReviewComment.sheet_number,
            ReviewComment.pattern_id,
        ).where(col(ReviewComment.document_id).in_(ids))
    ).all():
        comments[row[0]].append(row[1:])
    out: dict[str, dict] = {}
    for d in docs:
        if document_group(d.kind, d.tables) == PAST_REVIEWS:
            mine = comments.get(d.id, [])
            reviewers: dict[str, int] = defaultdict(int)
            for reviewer, _sheet, _pattern in mine:
                reviewers[reviewer] += 1
            out[d.id] = {
                "comments_read": len(mine),
                "reviewers": sorted(reviewers, key=lambda r: (-reviewers[r], r)),
                "sheets": len({sheet for _r, sheet, _p in mine if sheet}),
                "patterns": len({pattern for _r, _s, pattern in mine if pattern}),
            }
        else:
            found = checks.get(d.id, [])
            out[d.id] = {"checks_found": len(found), "checks_on": sum(found)}
    return out


def document_out(session: Session, doc: CompanyDocument) -> dict:
    """Return one document as `CompanyDocumentOut` (see `documents_out`)."""
    return documents_out(session, [doc])[0]


def document_detail(session: Session, doc: CompanyDocument) -> dict:
    """Return a document with its text: `CompanyDocumentOut` + `pages` and `tables`.

    Each page is {"page", "lines", "title"?, "title_block"?, "thumbnail_url"?};
    a thumbnail is a link that works for about an hour.
    """
    pages = []
    for page in doc.text_pages or []:
        entry = {k: v for k, v in page.items() if k != "thumbnail"}
        if page.get("thumbnail"):
            entry["thumbnail_url"] = storage.browser_url(page["thumbnail"])
        pages.append(entry)
    return {**document_out(session, doc), "pages": pages, "tables": list(doc.tables or [])}


def entity_node(e: CompanyEntity) -> dict:
    """Return an entity as a graph node: {id, type, name, status, mention_count}."""
    return {
        "id": e.id,
        "type": e.type,
        "name": e.name,
        "status": e.status,
        "mention_count": e.mention_count,
    }


def entity_brief(e: CompanyEntity) -> dict:
    """Return an entity without its evidence: every column of `companyentity`."""
    return {
        **entity_node(e),
        "workspace_id": e.workspace_id,
        "key": e.key,
        "aliases": list(e.aliases or []),
        "description": e.description,
        "attributes": dict(e.attributes or {}),
        "origin": e.origin,
        "confidence": round(float(e.confidence), 3),
        "created_at": _iso(e.created_at),
        "updated_at": _iso(e.updated_at),
        "merged_into": e.merged_into,
    }


def relation_brief(r: CompanyRelation) -> dict:
    """Return a relation as a graph edge plus its origin: {id, source, target, type, ...}."""
    return {
        "id": r.id,
        "source": r.source_id,
        "target": r.target_id,
        "type": r.type,
        "status": r.status,
        "origin": r.origin,
        "confidence": round(float(r.confidence), 3),
        "created_at": _iso(r.created_at),
    }


def mentions_out(session: Session, mentions: list[EntityMention]) -> list[dict]:
    """Return mentions as [{id, document_id, file_name, page, line, quote}], in the order given."""
    doc_ids = {m.document_id for m in mentions}
    names = (
        dict(
            session.exec(
                select(CompanyDocument.id, CompanyDocument.file_name).where(
                    col(CompanyDocument.id).in_(doc_ids)
                )
            ).all()
        )
        if doc_ids
        else {}
    )
    return [
        {
            "id": m.id,
            "document_id": m.document_id,
            "file_name": names.get(m.document_id, ""),
            "page": m.page,
            "line": m.line,
            "quote": m.quote,
        }
        for m in mentions
    ]
