"""Read and change the company context graph: the graph view, the entity panel, the review queue.

Every function works inside one workspace; ids from another workspace are
treated as missing (`LookupError`), so the routers answer 404 for them.
Rejected entities and relations are hidden unless asked for; merged entities
are always hidden (their row only redirects to the entity they joined).
"""

from __future__ import annotations

import re
from collections import defaultdict

from sqlmodel import Session, col, func, select

from company.lexicon import clean_name, entity_key
from company.merge import delete_relations, merge_entities
from company.out import entity_brief, entity_node, mentions_out, relation_brief
from index.models import (
    CompanyEntity,
    CompanyRelation,
    EntityMention,
    KnowledgeChunk,
    Project,
    utcnow,
)

DEFAULT_STATUSES = ("proposed", "confirmed")
MAX_ENTITY_MENTIONS = 200
MAX_RELATION_MENTIONS = 10
PREVIEW_MENTIONS = 2


class Conflict(ValueError):
    """The change would clash with another entity or relation; the message says how."""


def live_entity(session: Session, workspace_id: str, entity_id: str) -> CompanyEntity:
    """Return an entity of this workspace, following merges to the one that remains.

    Raises:
        LookupError: If it is not in the workspace.
    """
    entity = session.get(CompanyEntity, entity_id)
    hops = 0
    while entity is not None and entity.merged_into and hops < 10:
        entity = session.get(CompanyEntity, entity.merged_into)
        hops += 1
    if entity is None or entity.workspace_id != workspace_id:
        raise LookupError("Entity not found.")
    return entity


def _matches(entity: CompanyEntity, q: str) -> bool:
    if not q:
        return True
    names = [entity.name, entity.key, *(entity.aliases or [])]
    return any(q in n.lower() for n in names)


def workspace_graph(
    session: Session,
    workspace_id: str,
    *,
    types: list[str] | None = None,
    statuses: list[str] | None = None,
    q: str = "",
    focus: str | None = None,
    hops: int = 1,
    limit: int = 300,
) -> dict:
    """Return part of a workspace's graph: the most-mentioned entities, or one's neighbourhood.

    Not limited by size before the cut: it reads every live entity and
    relation of the workspace with the given statuses, then keeps `limit`.

    Args:
        session: Open database session.
        workspace_id: The workspace.
        types: Entity types to show, e.g. ["standard", "clause"]; None shows all.
        statuses: Statuses to show; None shows proposed and confirmed.
        q: Show entities whose name, key or an alias contains this, e.g. "lintel".
        focus: An entity id: show it and what is up to `hops` relations away.
        hops: 1 or 2.
        limit: The most nodes to return, e.g. 300.

    Returns:
        {"nodes": [{id, type, name, status, mention_count}], "edges": [{id,
        source, target, type, status}], "truncated": bool}. Nodes are the
        focus first, then nearest and most-mentioned first; edges join two
        returned nodes. Empty lists when nothing matches.

    Raises:
        LookupError: If `focus` is not an entity of the workspace.
    """
    wanted = list(statuses or DEFAULT_STATUSES)
    needle = q.strip().lower()
    entities = session.exec(
        select(CompanyEntity).where(
            CompanyEntity.workspace_id == workspace_id,
            col(CompanyEntity.merged_into).is_(None),
            col(CompanyEntity.status).in_(wanted),
        )
    ).all()
    by_id = {e.id: e for e in entities}
    relations = [
        r
        for r in session.exec(
            select(CompanyRelation).where(
                CompanyRelation.workspace_id == workspace_id,
                col(CompanyRelation.status).in_(wanted),
            )
        )
    ]
    distance: dict[str, int] = {}
    if focus:
        center = live_entity(session, workspace_id, focus)
        by_id[center.id] = center
        neighbours: dict[str, set[str]] = defaultdict(set)
        for r in relations:
            if r.source_id in by_id and r.target_id in by_id:
                neighbours[r.source_id].add(r.target_id)
                neighbours[r.target_id].add(r.source_id)
        distance = {center.id: 0}
        frontier = [center.id]
        for step in range(1, max(1, min(hops, 2)) + 1):
            frontier = [n for f in frontier for n in neighbours[f] if n not in distance]
            for n in frontier:
                distance.setdefault(n, step)
        candidates = [
            by_id[i]
            for i in distance
            if i == center.id
            or ((not types or by_id[i].type in types) and _matches(by_id[i], needle))
        ]
    else:
        candidates = [e for e in entities if (not types or e.type in types) and _matches(e, needle)]
    candidates.sort(key=lambda e: (distance.get(e.id, 0), -e.mention_count, e.name.lower(), e.id))
    nodes = candidates[:limit]
    shown = {e.id for e in nodes}
    edges = [r for r in relations if r.source_id in shown and r.target_id in shown]
    return {
        "nodes": [entity_node(e) for e in nodes],
        "edges": [
            {
                "id": r.id,
                "source": r.source_id,
                "target": r.target_id,
                "type": r.type,
                "status": r.status,
            }  # fmt: skip
            for r in sorted(edges, key=lambda r: r.id)
        ],
        "truncated": len(candidates) > limit,
    }


def entity_projects(session: Session, entity: CompanyEntity, limit: int = 20) -> list[dict]:
    """Return the workspace's projects whose drawings name this entity.

    Looks for the entity's name or an alias, as a whole word and ignoring
    case, in the projects' drawing chunks (tags, schedule rows, notes). A
    name shorter than 2 characters is not looked for.

    Returns:
        [{"id", "name"}, ...] by project name; empty if none.
    """
    names = [n for n in {entity.name, *(entity.aliases or [])} if len(n.strip()) >= 2]
    projects = dict(
        session.exec(
            select(Project.id, Project.name).where(Project.workspace_id == entity.workspace_id)
        ).all()
    )
    if not names or not projects:
        return []
    patterns = [re.compile(rf"(?<!\w){re.escape(n)}(?!\w)", re.IGNORECASE) for n in names]
    found: set[str] = set()
    for name in names:
        rows = session.exec(
            select(KnowledgeChunk.project_id, KnowledgeChunk.text)
            .where(
                col(KnowledgeChunk.project_id).in_(list(projects)),
                KnowledgeChunk.source_kind == "element",
                func.lower(KnowledgeChunk.text).contains(name.lower()),
            )
            .limit(500)
        ).all()
        for project_id, text in rows:
            if project_id not in found and any(p.search(text or "") for p in patterns):
                found.add(project_id)
    ordered = sorted(found, key=lambda p: (projects[p].lower(), p))[:limit]
    return [{"id": p, "name": projects[p]} for p in ordered]


def entity_detail(session: Session, entity: CompanyEntity) -> dict:
    """Return the entity panel: the entity, its quotes, its relations and its projects.

    Returns:
        Every entity field, plus `mentions` [{document_id, file_name, page,
        line, quote}] (its own, by document, page and line; at most 200),
        `relations` [{id, type, direction ("out" or "in"), other: {id, type,
        name, status}, status, origin, confidence, mentions}] (rejected and
        merged neighbours left out; at most 10 quotes each), and `projects`
        [{id, name}] where its name appears in drawings.
    """
    mentions = session.exec(
        select(EntityMention)
        .where(EntityMention.entity_id == entity.id, col(EntityMention.relation_id).is_(None))
        .order_by(col(EntityMention.document_id), col(EntityMention.page), col(EntityMention.line))
        .limit(MAX_ENTITY_MENTIONS)
    ).all()
    relations = session.exec(
        select(CompanyRelation).where(
            (CompanyRelation.source_id == entity.id) | (CompanyRelation.target_id == entity.id)
        )
    ).all()
    other_ids = {r.target_id if r.source_id == entity.id else r.source_id for r in relations}
    others = (
        {
            e.id: e
            for e in session.exec(select(CompanyEntity).where(col(CompanyEntity.id).in_(other_ids)))
        }
        if other_ids
        else {}
    )
    relation_mentions: dict[str, list[EntityMention]] = defaultdict(list)
    if relations:
        for m in session.exec(
            select(EntityMention)
            .where(col(EntityMention.relation_id).in_([r.id for r in relations]))
            .order_by(col(EntityMention.page), col(EntityMention.line))
        ):
            if len(relation_mentions[m.relation_id]) < MAX_RELATION_MENTIONS:  # type: ignore[index]
                relation_mentions[m.relation_id].append(m)  # type: ignore[index]
    out_relations = []
    for r in sorted(relations, key=lambda r: (r.type, r.id)):
        other = others.get(r.target_id if r.source_id == entity.id else r.source_id)
        if other is None or other.merged_into or other.status == "rejected":
            continue
        out_relations.append(
            {
                "id": r.id,
                "type": r.type,
                "direction": "out" if r.source_id == entity.id else "in",
                "other": {
                    "id": other.id,
                    "type": other.type,
                    "name": other.name,
                    "status": other.status,
                },  # fmt: skip
                "status": r.status,
                "origin": r.origin,
                "confidence": round(float(r.confidence), 3),
                "mentions": mentions_out(session, relation_mentions.get(r.id, [])),
            }
        )
    return {
        **entity_brief(entity),
        "mentions": mentions_out(session, list(mentions)),
        "relations": out_relations,
        "projects": entity_projects(session, entity),
    }


def create_entity(
    session: Session,
    workspace_id: str,
    *,
    type_: str,
    name: str,
    description: str = "",
    attributes: dict | None = None,
) -> CompanyEntity:
    """Add an entity by hand: origin "person", confirmed, confidence 1.

    Raises:
        ValueError: If the name has no letters or digits.
        Conflict: If a live entity of this type and name already exists.
    """
    clean = clean_name(name)
    key = entity_key(type_, clean)
    if not key:
        raise ValueError("Give the entity a name.")
    _check_free(session, workspace_id, type_, key, None)
    entity = CompanyEntity(
        workspace_id=workspace_id,
        type=type_,
        name=clean,
        key=key,
        aliases=[],
        description=description.strip()[:1000],
        attributes={str(k)[:80]: str(v)[:300] for k, v in (attributes or {}).items()},
        status="confirmed",
        origin="person",
        confidence=1.0,
    )
    session.add(entity)
    session.flush()
    return entity


def _check_free(
    session: Session, workspace_id: str, type_: str, key: str, own_id: str | None
) -> None:
    clash = session.exec(
        select(CompanyEntity).where(
            CompanyEntity.workspace_id == workspace_id,
            CompanyEntity.type == type_,
            CompanyEntity.key == key,
            col(CompanyEntity.merged_into).is_(None),
        )
    ).first()
    if clash is not None and clash.id != own_id:
        raise Conflict(
            f'There is already a {type_.replace("_", " ")} called "{clash.name}" '
            f"(id {clash.id}). Merge the two instead."
        )


def update_entity(
    session: Session,
    entity: CompanyEntity,
    *,
    name: str | None = None,
    type_: str | None = None,
    description: str | None = None,
    status: str | None = None,
    merge_into: str | None = None,
) -> CompanyEntity:
    """Rename, retype, describe, confirm or reject an entity, or merge it into another.

    A rename keeps the old name as an alias. Other changes are applied
    before a merge.

    Returns:
        The entity that remains: this one, or the merge target.

    Raises:
        ValueError: If the new name is empty, or an entity is merged into itself.
        Conflict: If the new name and type belong to another entity.
        LookupError: If the merge target is not a live entity of the workspace.
    """
    new_type = type_ or entity.type
    new_name = clean_name(name) if name is not None else entity.name
    if name is not None and not entity_key(new_type, new_name):
        raise ValueError("Give the entity a name.")
    if name is not None or type_ is not None:
        key = entity_key(new_type, new_name)
        _check_free(session, entity.workspace_id, new_type, key, entity.id)
        if new_name != entity.name and entity.name.lower() not in {
            a.lower() for a in entity.aliases or []
        }:
            entity.aliases = [*(entity.aliases or []), entity.name]
        entity.name, entity.type, entity.key = new_name, new_type, key
    if description is not None:
        entity.description = description.strip()[:1000]
    if status is not None:
        entity.status = status
    entity.updated_at = utcnow()
    session.add(entity)
    session.flush()
    if merge_into:
        target = live_entity(session, entity.workspace_id, merge_into)
        if target.id == entity.id:
            raise ValueError("An entity cannot be merged into itself.")
        merge_entities(session, entity, target)
        return target
    return entity


def create_relation(
    session: Session, workspace_id: str, source_id: str, type_: str, target_id: str
) -> CompanyRelation:
    """Add a relation by hand (origin "person", confirmed), or confirm the one that exists.

    Raises:
        LookupError: If either entity is not a live entity of the workspace.
        ValueError: If both ends are the same entity.
    """
    source = live_entity(session, workspace_id, source_id)
    target = live_entity(session, workspace_id, target_id)
    if source.id == target.id:
        raise ValueError("A relation needs two different entities.")
    relation = session.exec(
        select(CompanyRelation).where(
            CompanyRelation.source_id == source.id,
            CompanyRelation.type == type_,
            CompanyRelation.target_id == target.id,
        )
    ).first()
    if relation is None:
        relation = CompanyRelation(
            workspace_id=workspace_id,
            source_id=source.id,
            target_id=target.id,
            type=type_,
            status="confirmed",
            origin="person",
            confidence=1.0,
        )
    else:
        relation.status = "confirmed"
    session.add(relation)
    session.flush()
    return relation


def relation_out(session: Session, relation: CompanyRelation) -> dict:
    """Return a relation with its two entities and its quotes."""
    ends = {
        e.id: e
        for e in session.exec(
            select(CompanyEntity).where(
                col(CompanyEntity.id).in_([relation.source_id, relation.target_id])
            )
        )
    }
    mentions = session.exec(
        select(EntityMention)
        .where(EntityMention.relation_id == relation.id)
        .order_by(col(EntityMention.page), col(EntityMention.line))
        .limit(MAX_RELATION_MENTIONS)
    ).all()
    return {
        **relation_brief(relation),
        "source_entity": entity_node(ends[relation.source_id])
        if relation.source_id in ends
        else None,
        "target_entity": entity_node(ends[relation.target_id])
        if relation.target_id in ends
        else None,
        "mentions": mentions_out(session, list(mentions)),
    }


def delete_relation(session: Session, relation: CompanyRelation) -> None:
    """Delete a relation and the quotes that back it."""
    delete_relations(session, [relation.id])
    session.flush()


def review_queue(session: Session, workspace_id: str, limit: int = 50) -> dict:
    """Return what waits for review: proposed entities and relations, most-mentioned first.

    A proposed relation whose entity was rejected is not listed (it is never used).

    Returns:
        {"entities": [entity fields + "mentions" (first 2 quotes)],
        "relations": [relation fields + "source_entity", "target_entity",
        "mention_count", "mentions" (first 2)], "total": every proposed
        entity and relation waiting, not only those returned}.
    """
    entities = session.exec(
        select(CompanyEntity).where(
            CompanyEntity.workspace_id == workspace_id,
            col(CompanyEntity.merged_into).is_(None),
            CompanyEntity.status == "proposed",
        )
    ).all()
    relations = session.exec(
        select(CompanyRelation).where(
            CompanyRelation.workspace_id == workspace_id, CompanyRelation.status == "proposed"
        )
    ).all()
    end_ids = {r.source_id for r in relations} | {r.target_id for r in relations}
    ends = (
        {
            e.id: e
            for e in session.exec(select(CompanyEntity).where(col(CompanyEntity.id).in_(end_ids)))
        }
        if end_ids
        else {}
    )
    relations = [
        r
        for r in relations
        if all(
            ends.get(i) is not None and not ends[i].merged_into and ends[i].status != "rejected"
            for i in (r.source_id, r.target_id)
        )
    ]
    relation_counts: dict[str, int] = {}
    if relations:
        relation_counts = dict(
            session.exec(
                select(EntityMention.relation_id, func.count(col(EntityMention.id)))
                .where(col(EntityMention.relation_id).in_([r.id for r in relations]))
                .group_by(EntityMention.relation_id)
            ).all()
        )
    top_entities = sorted(
        entities, key=lambda e: (-e.mention_count, -e.confidence, e.name.lower())
    )[:limit]
    top_relations = sorted(
        relations, key=lambda r: (-relation_counts.get(r.id, 0), -r.confidence, r.id)
    )[:limit]
    previews = _previews(session, [e.id for e in top_entities], [r.id for r in top_relations])
    return {
        "entities": [
            {**entity_brief(e), "mentions": previews.get(("e", e.id), [])} for e in top_entities
        ],
        "relations": [
            {
                **relation_brief(r),
                "source_entity": entity_node(ends[r.source_id]),
                "target_entity": entity_node(ends[r.target_id]),
                "mention_count": int(relation_counts.get(r.id, 0)),
                "mentions": previews.get(("r", r.id), []),
            }
            for r in top_relations
        ],
        "total": len(entities) + len(relations),
    }


def _previews(session: Session, entity_ids: list[str], relation_ids: list[str]) -> dict:
    out: dict[tuple[str, str], list] = defaultdict(list)
    rows: list[tuple[tuple[str, str], EntityMention]] = []
    if entity_ids:
        for m in session.exec(
            select(EntityMention)
            .where(
                col(EntityMention.entity_id).in_(entity_ids),
                col(EntityMention.relation_id).is_(None),
            )
            .order_by(col(EntityMention.page), col(EntityMention.line))
        ):
            rows.append((("e", m.entity_id), m))
    if relation_ids:
        for m in session.exec(
            select(EntityMention)
            .where(col(EntityMention.relation_id).in_(relation_ids))
            .order_by(col(EntityMention.page), col(EntityMention.line))
        ):
            rows.append((("r", m.relation_id), m))  # type: ignore[arg-type]
    picked: dict[tuple[str, str], list[EntityMention]] = defaultdict(list)
    for key, m in rows:
        if len(picked[key]) < PREVIEW_MENTIONS:
            picked[key].append(m)
    for key, ms in picked.items():
        out[key] = mentions_out(session, ms)
    return out


def apply_review(
    session: Session, workspace_id: str, confirm: list[str], reject: list[str]
) -> dict:
    """Confirm and reject entities and relations by id, in bulk.

    Confirming a relation also confirms its entities that were still
    proposed. Ids not in this workspace are counted as not found and left alone.

    Returns:
        {"confirmed": n, "rejected": n, "not_found": n}.

    Raises:
        ValueError: If an id is both confirmed and rejected.
    """
    both = set(confirm) & set(reject)
    if both:
        raise ValueError("An id cannot be both confirmed and rejected.")
    counts = {"confirmed": 0, "rejected": 0, "not_found": 0}
    now = utcnow()
    for status, ids in (("confirmed", set(confirm)), ("rejected", set(reject))):
        if not ids:
            continue
        entities = {
            e.id: e
            for e in session.exec(
                select(CompanyEntity).where(
                    col(CompanyEntity.id).in_(ids),
                    CompanyEntity.workspace_id == workspace_id,
                    col(CompanyEntity.merged_into).is_(None),
                )
            )
        }
        relations = {
            r.id: r
            for r in session.exec(
                select(CompanyRelation).where(
                    col(CompanyRelation.id).in_(ids),
                    CompanyRelation.workspace_id == workspace_id,
                )
            )
        }
        for entity in entities.values():
            entity.status, entity.updated_at = status, now
            session.add(entity)
        for relation in relations.values():
            relation.status = status
            session.add(relation)
        if status == "confirmed" and relations:
            end_ids = {r.source_id for r in relations.values()} | {
                r.target_id for r in relations.values()
            }
            for entity in session.exec(
                select(CompanyEntity).where(
                    col(CompanyEntity.id).in_(end_ids), CompanyEntity.status == "proposed"
                )
            ):
                entity.status, entity.updated_at = "confirmed", now
                session.add(entity)
        counts[status] = len(entities) + len(relations)
        counts["not_found"] += len(ids) - len(entities) - len(relations)
    session.flush()
    return counts
