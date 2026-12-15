"""Write extraction proposals into the company context graph, merged by type and key.

Extraction (structural or AI) produces `Proposals`: entities and relations,
each with the quote, page and line that back it. `GraphWriter` writes them
into one workspace's graph:

    - An entity is looked up by (`type`, `entity_key(type, name)`), then by
      its aliases; a merged entity redirects to the one it was merged into.
      Found: its new name becomes an alias, missing attributes are added,
      and a mention is added. Not found: a new "proposed" entity.
    - A relation is looked up by (source, type, target). Its endpoints are
      found or created the same way; a relation to a rejected entity, or
      from an entity to itself, is not made.
    - People's decisions stand: a confirmed or rejected entity keeps its
      status when it is proposed again.

`clear_document_graph()` takes one document's part out of the graph (for a
re-run or a delete); `merge_entities()` is a person merging two entities.

Callers hold `workspace_lock(workspace_id)` while writing, so two documents
of one workspace never create the same entity at once (one API process; with
several processes a clash fails one document, which can be tried again).
Quotes are never logged.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlmodel import Session, col, delete, func, select

from company.ingest import normalise
from company.lexicon import clean_name, entity_key
from index.models import (
    ENTITY_TYPES,
    RELATION_TYPES,
    CompanyEntity,
    CompanyRelation,
    EntityMention,
    utcnow,
)

QUOTE_CHARS = 300
MAX_MENTIONS_PER_ENTITY = 25  # per document; a word on every line needs no more evidence
MAX_ALIASES = 20
MAX_ATTRIBUTES = 40
_BATCH = 400


@dataclass
class EntityProposal:
    """One entity a document suggests, with the quote that backs it.

    Attributes:
        type: One of `ENTITY_TYPES`, e.g. "standard".
        name: As written, e.g. "AS 1288-2021".
        page: Page of the quote, from 1.
        line: Line of the quote on that page, from 1.
        quote: Words found exactly in the document (cut to 300 characters).
        description: A short description, e.g. a clause's text.
        attributes: Details, e.g. a spreadsheet row's columns.
        confidence: How sure the extraction is, 0 to 1.
    """

    type: str
    name: str
    page: int
    line: int
    quote: str
    description: str = ""
    attributes: dict = field(default_factory=dict)
    confidence: float = 0.6


@dataclass
class RelationProposal:
    """One relation a document suggests between two named entities.

    Attributes:
        source_type: e.g. "clause".
        source_name: e.g. "Office QA checklist, clause 3".
        type: One of `RELATION_TYPES`; anything else becomes "related_to".
        target_type: e.g. "standard".
        target_name: e.g. "Office QA checklist".
        page: Page of the quote, from 1.
        line: Line of the quote on that page, from 1.
        quote: Words found exactly in the document.
        confidence: How sure the extraction is, 0 to 1.
    """

    source_type: str
    source_name: str
    type: str
    target_type: str
    target_name: str
    page: int
    line: int
    quote: str
    confidence: float = 0.6


@dataclass
class Proposals:
    """What one extraction pass suggests: entities first, then relations."""

    entities: list[EntityProposal] = field(default_factory=list)
    relations: list[RelationProposal] = field(default_factory=list)


def cut_quote(quote: str) -> str:
    """Return a quote with spacing normalised, cut to 300 characters at a word.

    A cut quote is the start of the original, so it is still found word for
    word in the document.
    """
    text = normalise(quote)
    if len(text) <= QUOTE_CHARS:
        return text
    cut = text[:QUOTE_CHARS]
    space = cut.rfind(" ")
    return cut[:space] if space > QUOTE_CHARS // 2 else cut


_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
_locks_guard = threading.Lock()


def workspace_lock(workspace_id: str) -> threading.Lock:
    """Return the lock to hold while writing one workspace's graph (one per process)."""
    with _locks_guard:
        return _locks[workspace_id]


def _batches(ids: Iterable[str]) -> list[list[str]]:
    items = list(ids)
    return [items[i : i + _BATCH] for i in range(0, len(items), _BATCH)]


class GraphWriter:
    """Writes one document's proposals into one workspace's graph.

    Use it inside one session and call `finish()` at the end:

        writer = GraphWriter(session, workspace_id, document_id, origin="structural")
        writer.write(proposals)
        writer.finish()

    Attributes:
        entities_touched: Ids of the entities this document backs now.
        relations_touched: Ids of the relations this document backs now.
        dropped: Proposals left out (bad type, empty name, rejected endpoint).
    """

    def __init__(self, session: Session, workspace_id: str, document_id: str, origin: str):
        self.session = session
        self.workspace_id = workspace_id
        self.document_id = document_id
        self.origin = origin
        self.entities_touched: set[str] = set()
        self.relations_touched: set[str] = set()
        self.dropped = 0
        self._by_id: dict[str, CompanyEntity] = {}
        self._by_key: dict[tuple[str, str], CompanyEntity] = {}
        self._by_alias: dict[tuple[str, str], CompanyEntity] = {}
        for entity in session.exec(
            select(CompanyEntity).where(CompanyEntity.workspace_id == workspace_id)
        ):
            self._index(entity)
        self._relations: dict[tuple[str, str, str], CompanyRelation] = {
            (r.source_id, r.type, r.target_id): r
            for r in session.exec(
                select(CompanyRelation).where(CompanyRelation.workspace_id == workspace_id)
            )
        }
        self._mentions: set[tuple[str, str | None, int, int]] = {
            (m.entity_id, m.relation_id, m.page, m.line)
            for m in session.exec(
                select(EntityMention).where(EntityMention.document_id == document_id)
            )
        }
        self._per_entity: dict[str, int] = defaultdict(int)
        self._pending: list[EntityMention] = []
        self._unflushed = False

    def _index(self, entity: CompanyEntity) -> None:
        self._by_id[entity.id] = entity
        live = entity.merged_into is None
        if live or (entity.type, entity.key) not in self._by_key:
            self._by_key[(entity.type, entity.key)] = entity
        if live:
            # Its name's key as the rules give it now, in case it was stored under older rules.
            recomputed = entity_key(entity.type, entity.name)
            if recomputed:
                self._by_alias.setdefault((entity.type, recomputed), entity)
            for alias in entity.aliases or []:
                key = entity_key(entity.type, alias)
                if key:
                    self._by_alias.setdefault((entity.type, key), entity)

    def _live(self, entity: CompanyEntity | None) -> CompanyEntity | None:
        hops = 0
        while entity is not None and entity.merged_into and hops < 10:
            entity = self._by_id.get(entity.merged_into)
            hops += 1
        return entity

    def find(self, type_: str, name: str) -> CompanyEntity | None:
        """Return the live entity a (type, name) means in this workspace, if any."""
        key = entity_key(type_, name)
        if not key:
            return None
        return self._live(self._by_key.get((type_, key)) or self._by_alias.get((type_, key)))

    def entity(self, proposal: EntityProposal) -> CompanyEntity | None:
        """Find or create the entity a proposal names and add its mention.

        Returns:
            The entity; None if the proposal was dropped (unknown type, a
            name with no letters or digits, or an empty quote).
        """
        name = clean_name(proposal.name)
        quote = cut_quote(proposal.quote)
        if proposal.type not in ENTITY_TYPES or not entity_key(proposal.type, name) or not quote:
            self.dropped += 1
            return None
        entity = self.find(proposal.type, name)
        confidence = max(0.0, min(1.0, float(proposal.confidence)))
        if entity is None:
            entity = CompanyEntity(
                workspace_id=self.workspace_id,
                type=proposal.type,
                name=name,
                key=entity_key(proposal.type, name),
                aliases=[],
                description=normalise(proposal.description)[:1000],
                attributes=_attributes(proposal.attributes),
                status="proposed",
                origin=self.origin,
                confidence=confidence,
            )
            self.session.add(entity)
            self._index(entity)
            self._unflushed = True
        else:
            self._update(entity, name, proposal, confidence)
        self._mention(entity.id, None, proposal.page, proposal.line, quote)
        return entity

    def _update(
        self, entity: CompanyEntity, name: str, proposal: EntityProposal, confidence: float
    ) -> None:
        changed = False
        known = {entity.name.lower(), *(a.lower() for a in entity.aliases or [])}
        if name.lower() not in known and len(entity.aliases or []) < MAX_ALIASES:
            entity.aliases = [*(entity.aliases or []), name]
            changed = True
        extra = {
            k: v
            for k, v in _attributes(proposal.attributes).items()
            if k not in (entity.attributes or {})
        }
        if extra and len(entity.attributes or {}) < MAX_ATTRIBUTES:
            entity.attributes = {**(entity.attributes or {}), **extra}
            changed = True
        if not entity.description and proposal.description:
            entity.description = normalise(proposal.description)[:1000]
            changed = True
        if entity.origin != "person" and confidence > entity.confidence:
            entity.confidence = confidence
            changed = True
        if changed:
            entity.updated_at = utcnow()
            self.session.add(entity)

    def relation(self, proposal: RelationProposal) -> CompanyRelation | None:
        """Find or create the relation a proposal names and add its mention.

        Endpoints that do not exist yet are created, with the relation's quote
        as their mention; existing ones are only linked.

        Returns:
            The relation; None if dropped (an endpoint dropped or rejected,
            or the relation would link an entity to itself).
        """
        quote = cut_quote(proposal.quote)
        source = self._endpoint(proposal.source_type, proposal.source_name, proposal, quote)
        target = self._endpoint(proposal.target_type, proposal.target_name, proposal, quote)
        if source is None or target is None or source.id == target.id:
            self.dropped += 1
            return None
        if "rejected" in (source.status, target.status):
            self.dropped += 1
            return None
        type_ = proposal.type if proposal.type in RELATION_TYPES else "related_to"
        confidence = max(0.0, min(1.0, float(proposal.confidence)))
        relation = self._relations.get((source.id, type_, target.id))
        if relation is None:
            if self._unflushed:
                self.session.flush()  # the endpoints exist before the relation
                self._unflushed = False
            relation = CompanyRelation(
                workspace_id=self.workspace_id,
                source_id=source.id,
                target_id=target.id,
                type=type_,
                status="proposed",
                origin=self.origin,
                confidence=confidence,
            )
            self.session.add(relation)
            self._relations[(source.id, type_, target.id)] = relation
        elif relation.origin != "person" and confidence > relation.confidence:
            relation.confidence = confidence
            self.session.add(relation)
        self._mention(source.id, relation.id, proposal.page, proposal.line, quote)
        self.relations_touched.add(relation.id)
        return relation

    def _endpoint(
        self, type_: str, name: str, proposal: RelationProposal, quote: str
    ) -> CompanyEntity | None:
        # An entity that exists is only linked; a new one needs evidence of
        # its own, so it is made with the relation's quote as its mention.
        found = self.find(type_, clean_name(name)) if type_ in ENTITY_TYPES else None
        if found is not None:
            return found
        return self.entity(
            EntityProposal(
                type_, name, proposal.page, proposal.line, quote, confidence=proposal.confidence
            )
        )

    def _mention(
        self, entity_id: str, relation_id: str | None, page: int, line: int, quote: str
    ) -> None:
        self.entities_touched.add(entity_id)
        key = (entity_id, relation_id, int(page), int(line))
        if key in self._mentions:
            return
        if relation_id is None:
            if self._per_entity[entity_id] >= MAX_MENTIONS_PER_ENTITY:
                return
            self._per_entity[entity_id] += 1
        self._mentions.add(key)
        self._pending.append(
            EntityMention(
                entity_id=entity_id,
                relation_id=relation_id,
                document_id=self.document_id,
                page=int(page),
                line=int(line),
                quote=quote,
            )
        )

    def write(self, proposals: Proposals) -> None:
        """Write a pass's entities, then its relations."""
        for entity in proposals.entities:
            self.entity(entity)
        for relation in proposals.relations:
            self.relation(relation)

    def finish(self) -> None:
        """Store the mentions and bring the touched entities' mention counts up to date."""
        self.session.flush()
        self._unflushed = False
        if self._pending:
            self.session.add_all(self._pending)
            self._pending = []
            self.session.flush()
        recount_mentions(self.session, self.entities_touched)


def _attributes(raw: dict | None) -> dict:
    out: dict[str, str] = {}
    for key, value in (raw or {}).items():
        name = normalise(str(key))[:80]
        text = normalise(str(value))[:300] if value is not None else ""
        if name and text:
            out[name] = text
        if len(out) >= MAX_ATTRIBUTES:
            break
    return out


def recount_mentions(session: Session, entity_ids: Iterable[str]) -> None:
    """Set `mention_count` of these entities to the number of their own mentions."""
    for batch in _batches(set(entity_ids)):
        counts = dict(
            session.exec(
                select(EntityMention.entity_id, func.count(col(EntityMention.id)))
                .where(
                    col(EntityMention.entity_id).in_(batch),
                    col(EntityMention.relation_id).is_(None),
                )
                .group_by(EntityMention.entity_id)
            ).all()
        )
        for entity in session.exec(select(CompanyEntity).where(col(CompanyEntity.id).in_(batch))):
            count = int(counts.get(entity.id, 0))
            if entity.mention_count != count:
                entity.mention_count = count
                session.add(entity)
    session.flush()


def delete_relations(session: Session, relation_ids: Iterable[str]) -> int:
    """Delete relations and the mentions that back them; return how many went."""
    ids = list(set(relation_ids))
    for batch in _batches(ids):
        session.exec(delete(EntityMention).where(col(EntityMention.relation_id).in_(batch)))
        session.exec(delete(CompanyRelation).where(col(CompanyRelation.id).in_(batch)))
    return len(ids)


def delete_entities(session: Session, entity_ids: Iterable[str]) -> tuple[int, int]:
    """Delete entities with their relations, mentions and merged-in stubs.

    Returns:
        (entities deleted, relations deleted).
    """
    ids = set(entity_ids)
    if not ids:
        return 0, 0
    # Entities merged into these go too: they only redirect here.
    todo = list(ids)
    while todo:
        stubs = set()
        for batch in _batches(todo):
            stubs |= set(
                session.exec(
                    select(CompanyEntity.id).where(col(CompanyEntity.merged_into).in_(batch))
                ).all()
            )
        todo = list(stubs - ids)
        ids |= stubs
    relations: set[str] = set()
    for batch in _batches(ids):
        relations |= set(
            session.exec(
                select(CompanyRelation.id).where(
                    col(CompanyRelation.source_id).in_(batch)
                    | col(CompanyRelation.target_id).in_(batch)
                )
            ).all()
        )
    removed_relations = delete_relations(session, relations)
    for batch in _batches(ids):
        session.exec(delete(EntityMention).where(col(EntityMention.entity_id).in_(batch)))
        session.exec(delete(CompanyEntity).where(col(CompanyEntity.id).in_(batch)))
    session.flush()
    return len(ids), removed_relations


def clear_document_graph(session: Session, document_id: str, *, keep_rejected: bool) -> dict:
    """Take one document's evidence out of the graph, and what only it backed.

    Its mentions go. A relation or entity left with no mention goes too,
    unless a person made it or confirmed it (or rejected it, with
    `keep_rejected`, so a re-run does not propose it again).

    Args:
        session: Open database session (flushed, not committed).
        document_id: The company document.
        keep_rejected: Keep rejected entities and relations (a re-run);
            False removes them like proposed ones (deleting the document).

    Returns:
        {"mentions": n, "entities": n, "relations": n} removed.
    """
    keep = {"confirmed", "rejected"} if keep_rejected else {"confirmed"}
    rows = session.exec(
        select(EntityMention.id, EntityMention.entity_id, EntityMention.relation_id).where(
            EntityMention.document_id == document_id
        )
    ).all()
    entity_ids = {entity_id for _, entity_id, _ in rows}
    relation_ids = {relation_id for _, _, relation_id in rows if relation_id}
    for batch in _batches([mention_id for mention_id, _, _ in rows]):
        session.exec(delete(EntityMention).where(col(EntityMention.id).in_(batch)))
    session.flush()

    still_backed = _with_mentions(session, EntityMention.relation_id, relation_ids)
    doomed_relations = [
        r.id
        for batch in _batches(relation_ids)
        for r in session.exec(select(CompanyRelation).where(col(CompanyRelation.id).in_(batch)))
        if r.id not in still_backed and r.origin != "person" and r.status not in keep
    ]
    removed_relations = delete_relations(session, doomed_relations)

    still_mentioned = _with_mentions(session, EntityMention.entity_id, entity_ids)
    doomed_entities = [
        e.id
        for batch in _batches(entity_ids)
        for e in session.exec(select(CompanyEntity).where(col(CompanyEntity.id).in_(batch)))
        if e.id not in still_mentioned and e.origin != "person" and e.status not in keep
    ]
    removed_entities, more_relations = delete_entities(session, doomed_entities)
    recount_mentions(session, entity_ids - set(doomed_entities))
    return {
        "mentions": len(rows),
        "entities": removed_entities,
        "relations": removed_relations + more_relations,
    }


def _with_mentions(session: Session, column, ids: set[str]) -> set[str]:  # noqa: ANN001
    found: set[str] = set()
    for batch in _batches(ids):
        found |= {
            value
            for value in session.exec(select(column).where(col(column).in_(batch)).distinct())
            if value
        }
    return found


def merge_entities(session: Session, source: CompanyEntity, target: CompanyEntity) -> None:
    """Merge one entity into another, as a person asked.

    The source's mentions and relations move to the target (a relation the
    target already has keeps one copy with both sets of mentions; one that
    would link the target to itself is dropped). The source's name and
    aliases become the target's aliases, its attributes fill gaps, and the
    source stays as a hidden row with `merged_into` set, so a later
    extraction of its name finds the target.

    Args:
        session: Open database session (flushed, not committed).
        source: The entity merged away.
        target: The entity that remains; same workspace, not merged itself.
    """
    session.exec(
        EntityMention.__table__.update()  # type: ignore[attr-defined]
        .where(EntityMention.__table__.c.entity_id == source.id)  # type: ignore[attr-defined]
        .values(entity_id=target.id)
    )
    existing = {
        (r.source_id, r.type, r.target_id): r
        for r in session.exec(
            select(CompanyRelation).where(
                (CompanyRelation.source_id == target.id) | (CompanyRelation.target_id == target.id)
            )
        )
    }
    moving = session.exec(
        select(CompanyRelation).where(
            (CompanyRelation.source_id == source.id) | (CompanyRelation.target_id == source.id)
        )
    ).all()
    for relation in moving:
        new_source = target.id if relation.source_id == source.id else relation.source_id
        new_target = target.id if relation.target_id == source.id else relation.target_id
        twin = existing.get((new_source, relation.type, new_target))
        if new_source == new_target:
            delete_relations(session, [relation.id])
        elif twin is not None and twin.id != relation.id:
            session.exec(
                EntityMention.__table__.update()  # type: ignore[attr-defined]
                .where(EntityMention.__table__.c.relation_id == relation.id)  # type: ignore[attr-defined]
                .values(relation_id=twin.id, entity_id=new_source)
            )
            if relation.status == "confirmed" and twin.status != "confirmed":
                twin.status = "confirmed"
                session.add(twin)
            session.exec(delete(CompanyRelation).where(CompanyRelation.id == relation.id))
        else:
            relation.source_id, relation.target_id = new_source, new_target
            session.add(relation)
            existing[(new_source, relation.type, new_target)] = relation
            session.exec(
                EntityMention.__table__.update()  # type: ignore[attr-defined]
                .where(EntityMention.__table__.c.relation_id == relation.id)  # type: ignore[attr-defined]
                .values(entity_id=new_source)
            )
    names = [source.name, *(source.aliases or [])]
    known = {target.name.lower(), *(a.lower() for a in target.aliases or [])}
    target.aliases = [*(target.aliases or []), *[n for n in names if n.lower() not in known]][
        : MAX_ALIASES * 2
    ]
    target.attributes = {**(source.attributes or {}), **(target.attributes or {})}
    if not target.description:
        target.description = source.description
    target.updated_at = utcnow()
    source.merged_into = target.id
    source.aliases = []
    source.mention_count = 0
    source.updated_at = utcnow()
    session.add_all([source, target])
    # Entities merged into the source now redirect to the target directly.
    for stub in session.exec(select(CompanyEntity).where(CompanyEntity.merged_into == source.id)):
        stub.merged_into = target.id
        session.add(stub)
    session.flush()
    recount_mentions(session, [target.id])
