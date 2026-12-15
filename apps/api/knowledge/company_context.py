"""Company knowledge as one project's agents see it: sources, entities, citations.

The workspace's company library (its documents, and the company context
graph built from them: `CompanyEntity`, `CompanyRelation`, `EntityMention`)
is shared by every project of the workspace. This module answers, for one
project, what its agents may use and how to cite it:

- `company_scope()`: the company documents a project may use, i.e. the
  workspace's library documents plus the project's own uploads, without the
  ones switched off for the project (`ProjectSourceSetting`).
- `link_passages()`: the entities a search hit's passage mentions (same
  document, page and line), with one hop of relations. Used by
  `knowledge.search.search`.
- `search_company()`: what the `search_company_knowledge` tool returns.
- `company_context()`: what the `company_context` tool returns: what the
  company knows about a tag, an element type or a product.
- `FindingCitations`: the citations a review attaches to an issue when a
  requirement, clause or past issue pattern names the issue's element type
  (the "raised before" comments of past reviews come from
  `knowledge.past_reviews`).
- `element_company_links()`: the company entities shown next to an element
  in the project's graph view (`knowledge.graph`).

What may be used, everywhere here:
    - Rejected entities and relations never appear; merged entities neither
      (their mentions now belong to the entity they were merged into).
    - Proposed entities and relations are used like confirmed ones: nobody
      is asked to confirm them any more, and a citation's evidence is its
      quote (found word for word in the document). Tool results carry no
      confirmed or unconfirmed status.
    - An entity is visible to a project when one of its mentions is in a
      document the project may use, or when it has no mention at all (a
      person added it by hand). A relation likewise, and both its ends must
      be visible.
    - Quotes are at most 300 characters and always carry the document, the
      page and the line.

Limits: entity matching is by words (lower case, crude stems), not by
meaning, so "glazing" does not find "glass". Each call reads the matching
entities of the workspace and their mentions; fine for the few thousand
entities a practice has, not tuned beyond that.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from index.models import (
    CompanyDocument,
    CompanyEntity,
    CompanyRelation,
    EntityMention,
    Project,
)
from knowledge.text import identifiers, stem, words
from rules.selection import switched_off_documents

ENTITY_TYPES = (
    "standard",
    "clause",
    "requirement",
    "element_type",
    "material",
    "product",
    "detail",
    "discipline",
    "organisation",
    "project",
    "issue_pattern",
    "term",
)
QUOTE_CHARS = 300
MAX_PASSAGES = 6  # passages one search_company_knowledge call returns
MAX_COMMENTS = 4  # past review comments one search_company_knowledge call returns
MAX_LINKED = 6  # entities, and relations, listed with one passage
MAX_MATCHED = 6  # entities found by name in one search
MAX_PER_GROUP = 5  # items per group in company_context
MAX_CONTEXT = 20  # items in all in company_context
MAX_CITED = 8  # hits in one knowledge.cited event
_BATCH = 400

# How a citation names a document, by its kind.
_KIND_WORDS = {
    "requirements": "your requirements",
    "past_review": "your past review",
    "standard": "your standard",
    "specification": "your specification",
    "details": "your typical details",
    "spreadsheet": "your schedule",
    "past_project": "your past project notes",
}
# Entity types an issue's citation may come from (offline, by keyword).
CITED_TYPES = ("requirement", "clause", "issue_pattern")
# Groups of company_context, by entity type.
_GROUPS = {
    "requirement": "requirements",
    "clause": "requirements",
    "standard": "standards",
    "detail": "details",
    "product": "products",
    "material": "products",
    "issue_pattern": "past_issues",
}
# Schedule row attributes that name a product or a type, e.g. {"type": "WT-02"}.
_PRODUCT_KEYS = ("type", "product", "window_type", "door_type", "model", "code", "frame")


# ---------------------------------------------------------------------------
# Which documents a project may use
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceDoc:
    """A company document a scope may use.

    Attributes:
        id: The document id.
        file_name: e.g. "practice-qa-checklist.md".
        kind: "standard", "specification", "details", "spreadsheet",
            "past_project" or "other".
        project_id: The project it was uploaded to; None for the library.
        many_pages: True when it has more than one page (or worksheet).
    """

    id: str
    file_name: str
    kind: str
    project_id: str | None
    many_pages: bool


@dataclass
class CompanyScope:
    """The company documents a project (or a whole workspace) may use.

    Attributes:
        workspace_id: The workspace; None for a project in no workspace,
            which then has only its own uploads and no company graph.
        project_id: The project; None for a workspace-wide scope.
        documents: The documents it may use, by id.
        switched_off: Documents the project switched off (left out above).
    """

    workspace_id: str | None
    project_id: str | None
    documents: dict[str, SourceDoc] = field(default_factory=dict)
    switched_off: set[str] = field(default_factory=set)


def company_scope(
    session: Session, *, project_id: str | None = None, workspace_id: str | None = None
) -> CompanyScope:
    """Return the company documents a project, or a whole workspace, may use.

    Args:
        session: Open database session.
        project_id: The project: its workspace's library documents and its
            own uploads, without the ones it switched off.
        workspace_id: Used when no project is given: every company document
            of the workspace, library and project uploads alike.

    Returns:
        The scope. Its documents are empty when nothing is uploaded.

    Raises:
        LookupError: If the project does not exist.
        ValueError: If neither id is given.
    """
    if project_id:
        project = session.get(Project, project_id)
        if project is None:
            raise LookupError("Project not found.")
        workspace_id = project.workspace_id
        condition = CompanyDocument.project_id == project_id
        if workspace_id:
            library = and_(
                CompanyDocument.workspace_id == workspace_id,
                col(CompanyDocument.project_id).is_(None),
            )
            condition = or_(condition, library)
        off = switched_off_documents(session, project_id)
    elif workspace_id:
        projects = list(
            session.exec(select(Project.id).where(Project.workspace_id == workspace_id))
        )
        condition = CompanyDocument.workspace_id == workspace_id
        if projects:
            condition = or_(condition, col(CompanyDocument.project_id).in_(projects))
        off = set()
    else:
        raise ValueError("Give a project or a workspace.")
    rows = session.exec(
        select(
            CompanyDocument.id,
            CompanyDocument.file_name,
            CompanyDocument.kind,
            CompanyDocument.project_id,
            CompanyDocument.page_count,
        ).where(condition)
    ).all()
    documents = {
        doc_id: SourceDoc(doc_id, name, kind or "other", owner, int(pages or 0) > 1)
        for doc_id, name, kind, owner, pages in rows
        if doc_id not in off
    }
    return CompanyScope(workspace_id, project_id, documents, off)


# ---------------------------------------------------------------------------
# Small shapes
# ---------------------------------------------------------------------------


def clip(text: str | None, limit: int = QUOTE_CHARS) -> str:
    """Return text on one line, at most `limit` characters, double quotes made single.

    Quotes sit inside "..." in replies and issue bodies, where the wording
    guard treats them as quoted data, so they must not close the quotes early.
    """
    flat = " ".join((text or "").split()).replace('"', "'")
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def where_text(doc: SourceDoc | None, page: int, line: int) -> str:
    """Return where a passage is, e.g. "page 3, line 12" or "line 12" for one page."""
    many = (doc.many_pages if doc else False) or page > 1
    return f"page {page}, line {line}" if many else f"line {line}"


def _key(text: str) -> str:
    return " ".join(re.sub(r"[^\w/.-]+", " ", (text or "").lower()).split())


def _stems(text: str) -> set[str]:
    return set(words(text or ""))


def _confirmed(entity_or_relation: Any) -> bool:
    return getattr(entity_or_relation, "status", "") == "confirmed"


def entity_brief(entity: CompanyEntity) -> dict:
    """Return an entity for an API answer: {"id", "type", "name", "status", "confirmed"}."""
    return {
        "id": entity.id,
        "type": entity.type,
        "name": entity.name,
        "status": entity.status,
        "confirmed": _confirmed(entity),
    }


def _for_model(entity: CompanyEntity) -> dict:
    # An entity as a tool result: what it is. Its quote is its evidence, so
    # no confirmed or unconfirmed status goes with it.
    return {"id": entity.id, "type": entity.type, "name": clip(entity.name, 120)}


# ---------------------------------------------------------------------------
# Reading the visible part of the company graph
# ---------------------------------------------------------------------------


class _Reader:
    """Reads the part of a workspace's company graph a scope may see, with caches."""

    def __init__(self, session: Session, scope: CompanyScope):
        self.session = session
        self.scope = scope
        self.visible_rows: dict[str, CompanyEntity] = {}
        self._hidden: set[str] = set()
        self._sources: dict[str, dict | None] = {}

    def rows(self, types: tuple[str, ...] | list[str] | None = None) -> list[CompanyEntity]:
        """Return the workspace's entities that are not rejected or merged (unchecked)."""
        if not self.scope.workspace_id:
            return []
        query = select(CompanyEntity).where(
            CompanyEntity.workspace_id == self.scope.workspace_id,
            CompanyEntity.status != "rejected",
            col(CompanyEntity.merged_into).is_(None),
        )
        if types:
            query = query.where(col(CompanyEntity.type).in_(list(types)))
        return list(self.session.exec(query))

    def by_ids(self, ids: list[str]) -> dict[str, CompanyEntity]:
        """Return the visible entities among some ids."""
        wanted = [i for i in dict.fromkeys(ids) if i and i not in self._hidden]
        missing = [i for i in wanted if i not in self.visible_rows]
        rows: list[CompanyEntity] = []
        for batch in _batches(missing):
            rows += list(
                self.session.exec(
                    select(CompanyEntity).where(
                        col(CompanyEntity.id).in_(batch),
                        CompanyEntity.workspace_id == self.scope.workspace_id,
                        CompanyEntity.status != "rejected",
                        col(CompanyEntity.merged_into).is_(None),
                    )
                )
            )
        self._hidden.update(set(missing) - {r.id for r in rows})
        self.visible(rows)
        return {i: self.visible_rows[i] for i in wanted if i in self.visible_rows}

    def visible(self, entities: list[CompanyEntity]) -> list[CompanyEntity]:
        """Keep the entities the scope may see (see the module docstring), in order."""
        if not self.scope.workspace_id:
            return []
        todo = [
            e
            for e in entities
            if e.id not in self.visible_rows
            and e.id not in self._hidden
            and e.workspace_id == self.scope.workspace_id
            and e.status != "rejected"
            and not e.merged_into
        ]
        if todo:
            mentions: dict[str, list[EntityMention]] = defaultdict(list)
            for batch in _batches([e.id for e in todo]):
                for m in self.session.exec(
                    select(EntityMention).where(col(EntityMention.entity_id).in_(batch))
                ):
                    mentions[m.entity_id].append(m)
            for e in todo:
                found = mentions.get(e.id, [])
                seen = [m for m in found if m.document_id in self.scope.documents]
                if found and not seen:
                    self._hidden.add(e.id)
                    continue
                self.visible_rows[e.id] = e
                self._sources[e.id] = self._source(seen)
        return [e for e in entities if e.id in self.visible_rows]

    def _source(self, mentions: list[EntityMention]) -> dict | None:
        # The mention to quote: about the entity itself before one that backs
        # a relation, then the earliest in the document.
        if not mentions:
            return None
        best = min(mentions, key=lambda m: (m.relation_id is not None, m.page, m.line, m.id))
        return self.source_of(best)

    def source_of(self, mention: EntityMention) -> dict:
        """Return a mention as a citation source: document, page, line and quote."""
        doc = self.scope.documents.get(mention.document_id)
        page, line = int(mention.page or 1), int(mention.line or 1)
        return {
            "document_id": mention.document_id,
            "document": doc.file_name if doc else "",
            "document_kind": doc.kind if doc else "other",
            "page": page,
            "line": line,
            "where": where_text(doc, page, line),
            "quote": clip(mention.quote),
        }

    def source(self, entity_id: str) -> dict | None:
        """Return the quote that backs a visible entity; None if a person added it."""
        return self._sources.get(entity_id)

    def relations(self, entity_ids: list[str]) -> list[CompanyRelation]:
        """Return the visible relations touching some entities; both ends visible.

        The entities at the other ends are loaded into `visible_rows`.
        """
        ids = [i for i in dict.fromkeys(entity_ids) if i]
        if not ids or not self.scope.workspace_id:
            return []
        found: dict[str, CompanyRelation] = {}
        for batch in _batches(ids):
            for r in self.session.exec(
                select(CompanyRelation).where(
                    CompanyRelation.workspace_id == self.scope.workspace_id,
                    CompanyRelation.status != "rejected",
                    or_(
                        col(CompanyRelation.source_id).in_(batch),
                        col(CompanyRelation.target_id).in_(batch),
                    ),
                )
            ):
                found[r.id] = r
        if not found:
            return []
        ends = self.by_ids([x for r in found.values() for x in (r.source_id, r.target_id)])
        backed: dict[str, list[EntityMention]] = defaultdict(list)
        for batch in _batches(list(found)):
            for m in self.session.exec(
                select(EntityMention).where(col(EntityMention.relation_id).in_(batch))
            ):
                backed[m.relation_id or ""].append(m)
        out = []
        for r in found.values():
            if r.source_id not in ends or r.target_id not in ends:
                continue
            quotes = backed.get(r.id, [])
            if quotes and not any(m.document_id in self.scope.documents for m in quotes):
                continue  # backed only by documents this project does not use
            out.append(r)
        out.sort(key=lambda r: (not _confirmed(r), r.type, r.id))
        return out

    def relation_source(self, relation: CompanyRelation) -> dict | None:
        """Return the quote that backs a relation, if one is in a visible document."""
        rows = self.session.exec(
            select(EntityMention).where(EntityMention.relation_id == relation.id)
        )
        seen = [m for m in rows if m.document_id in self.scope.documents]
        if not seen:
            return None
        return self.source_of(min(seen, key=lambda m: (m.page, m.line, m.id)))


def _batches(ids: list[str]) -> list[list[str]]:
    return [ids[i : i + _BATCH] for i in range(0, len(ids), _BATCH)]


def _relation_brief(relation: CompanyRelation, entities: dict[str, CompanyEntity]) -> dict:
    return {
        "id": relation.id,
        "type": relation.type,
        "status": relation.status,
        "confirmed": _confirmed(relation),
        "source": entity_brief(entities[relation.source_id]),
        "target": entity_brief(entities[relation.target_id]),
    }


# ---------------------------------------------------------------------------
# Search hits: the entities a passage mentions
# ---------------------------------------------------------------------------


def link_passages(
    session: Session, scope: CompanyScope, hits: list[dict], *, hop: bool = True
) -> None:
    """Add the entities each company passage mentions, and one hop of relations.

    A passage mentions an entity when one of the entity's own mentions (not
    one that backs a relation) is in the same document and page, on one of
    the passage's lines.

    Args:
        session: Open database session.
        scope: What the search may see (`company_scope`).
        hits: `KnowledgeHit` dicts; only "company_document" ones are changed.
        hop: Also add the relations of those entities (one hop).

    Returns:
        None. Each company hit gains `entities` ([{"id", "type", "name",
        "status", "confirmed"}], at most 6, confirmed first) and `related`
        ([{"id", "type", "status", "confirmed", "source", "target"}], at
        most 6, the relations the passage itself backs first). Both are
        empty when nothing is linked.
    """
    passages = [h for h in hits if h.get("source_kind") == "company_document"]
    if not passages:
        return
    for h in passages:
        h["entities"], h["related"] = [], []
    if not scope.workspace_id:
        return
    reader = _Reader(session, scope)
    docs = sorted({h["source_id"] for h in passages if h["source_id"] in scope.documents})
    mentions: dict[tuple[str, int], list[EntityMention]] = defaultdict(list)
    for batch in _batches(docs):
        for m in session.exec(
            select(EntityMention).where(col(EntityMention.document_id).in_(batch))
        ):
            mentions[(m.document_id, int(m.page or 1))].append(m)
    linked: dict[int, list[str]] = {}
    backed: dict[int, set[str]] = {}  # relations the passage's own lines back
    for i, h in enumerate(passages):
        meta = h.get("meta") or {}
        page = int(meta.get("page") or 1)
        first = int(meta.get("line") or 1)
        last = int(meta.get("line_end") or first)
        here = [m for m in mentions.get((h["source_id"], page), []) if first <= int(m.line) <= last]
        linked[i] = list(dict.fromkeys(m.entity_id for m in here if m.relation_id is None))
        backed[i] = {m.relation_id for m in here if m.relation_id}
    visible = reader.by_ids([e for ids in linked.values() for e in ids])
    for i, h in enumerate(passages):
        found = [visible[e] for e in linked[i] if e in visible]
        found.sort(key=lambda e: (not _confirmed(e), -(e.mention_count or 0), e.name))
        h["entities"] = [entity_brief(e) for e in found[:MAX_LINKED]]
        if hop and found:
            ids = [e.id for e in found[:MAX_LINKED]]
            rels = sorted(reader.relations(ids), key=lambda r: r.id not in backed[i])
            h["related"] = [_relation_brief(r, reader.visible_rows) for r in rels[:MAX_LINKED]]


# ---------------------------------------------------------------------------
# Finding entities by name
# ---------------------------------------------------------------------------


def _names(entity: CompanyEntity) -> list[str]:
    return [entity.name, entity.key or "", *[str(a) for a in entity.aliases or []]]


def _named_exactly(entity: CompanyEntity, terms: list[str]) -> bool:
    # The entity is the thing a term names: same key, or the same single word
    # up to a plural ("windows" is the element type "window").
    keys = {_key(n) for n in _names(entity) if n}
    for term in terms:
        k = _key(term)
        if not k:
            continue
        if k in keys:
            return True
        if " " not in k and any(" " not in n and stem(n) == stem(k) for n in keys):
            return True
    return False


def _names_word(entity: CompanyEntity, stems: set[str]) -> set[str]:
    # The single-word terms an entity's name or description mentions.
    text = " ".join([*_names(entity), entity.description or ""])
    return stems & _stems(text)


def find_entities(
    reader: _Reader, query: str, types: list[str] | None = None, limit: int = MAX_MATCHED
) -> list[CompanyEntity]:
    """Return visible entities whose name shares the question's words, best first.

    An entity named exactly by the question ("window", "AS 1288") comes
    first; then ones whose name holds most of the question's words. When
    `types` narrows the search, one shared word is enough ("lintel" with
    types ["detail"] finds "TD-14 Lintel over opening up to 2400").
    """
    wanted = _stems(query)
    if not wanted:
        return []
    scored = []
    for e in reader.rows(types):
        named = _stems(" ".join(_names(e)))
        shared = wanted & named
        if not shared:
            continue
        exact = _named_exactly(e, [query])
        # Without types, most of the entity's own name must be in the question,
        # so "window" finds the element type, not every clause with "window" in it.
        if not exact and not types and len(shared) < max(1, (len(named) + 1) // 2):
            continue
        scored.append((not exact, -len(shared), not _confirmed(e), -(e.mention_count or 0), e))
    scored.sort(key=lambda x: x[:4] + (x[4].name,))
    return reader.visible([x[-1] for x in scored])[:limit]


# ---------------------------------------------------------------------------
# The search_company_knowledge tool
# ---------------------------------------------------------------------------


def _check_types(types: list[str] | None) -> list[str] | None:
    if not types:
        return None
    unknown = sorted(set(types) - set(ENTITY_TYPES))
    if unknown:
        raise ValueError(f"types must be among {', '.join(ENTITY_TYPES)}; unknown: {unknown}")
    return list(dict.fromkeys(types))


def _passage_words(hit: dict) -> str:
    # A passage's words without the "file, line N: " label in front.
    text = str(hit.get("text") or "")
    label = f"{hit.get('title')}: "
    return text[len(label) :] if text.startswith(label) else text


def search_company(
    session: Session, project_id: str, query: str, types: list[str] | None = None
) -> dict:
    """Search the company knowledge a project may use: passages, past comments, entities.

    Passages come from the hybrid knowledge search over the company
    documents the project may use (`knowledge.search.search`, kinds
    "company_document"), each with the entities it mentions and one hop of
    their relations. Comments of the past reviews it may use come next (the
    search's "review_comment" hits, then comments sharing the question's
    words: `knowledge.past_reviews.PastReviews.search`). Entities whose name
    matches the question come too, each with its quote.

    Args:
        session: Open database session.
        project_id: The project whose agents ask.
        query: The question, e.g. "wet area set-downs".
        types: Only entities of these types, e.g. ["requirement", "detail"];
            passages that mention one of them come first. None means all.

    Returns:
        {"query", "result", "cited"}: `result` is the tool result for the
        model ({"query", "count", "passages", "past_comments", "entities",
        "note"}, at most 6 passages, 4 past comments and 6 entities, quotes
        at most 300 characters, each with where it came from: document,
        page and line, or for a comment its file, page, sheet, reviewer and
        role); `cited` are `KnowledgeHit` dicts for the `knowledge.cited`
        event (at most 8). The lists are empty when nothing in the project's
        company sources matches.

    Raises:
        ValueError: If `types` names an unknown entity type.
        LookupError: If the project does not exist.
    """
    from knowledge.past_reviews import VOICE_NOTE, PastReviews
    from knowledge.search import search

    wanted = _check_types(types)
    scope = company_scope(session, project_id=project_id)
    answer = search(
        session, query, project_id=project_id, kinds=["company_document"], limit=MAX_PASSAGES
    )
    past = PastReviews(session, project_id, scope)
    ranked = []
    if past.comments and answer["query"]:
        ranked = search(
            session,
            answer["query"],
            project_id=project_id,
            kinds=["review_comment"],
            limit=MAX_COMMENTS,
            expand=False,
            link_entities=False,
        )["hits"]
    comments = past.search(
        answer["query"],
        MAX_COMMENTS,
        [str(h["meta"].get("comment_id") or h["source_id"]) for h in ranked],
    )
    hits = [h for h in answer["hits"] if h["source_kind"] == "company_document"]
    if wanted:
        # Passages that mention an entity of the wanted types first.
        hits.sort(key=lambda h: not any(e["type"] in wanted for e in h.get("entities", [])))
    reader = _Reader(session, scope)
    matched = find_entities(reader, answer["query"], wanted)
    passages = []
    for h in hits[:MAX_PASSAGES]:
        meta = h.get("meta") or {}
        doc = scope.documents.get(h["source_id"])
        page, line = int(meta.get("page") or 1), int(meta.get("line") or 1)
        ents = [e for e in h.get("entities", []) if not wanted or e["type"] in wanted]
        passages.append(
            {
                "source": h["title"],  # e.g. "practice-qa-checklist.md, line 5"
                "document": meta.get("file_name") or (doc.file_name if doc else h["title"]),
                "document_kind": doc.kind if doc else "other",
                "page": page,
                "line": line,
                "quoted_text": clip(_passage_words(h)),
                "entities": [
                    {"id": e["id"], "type": e["type"], "name": clip(e["name"], 120)}
                    for e in ents[:MAX_LINKED]
                ],
                "related": [
                    {
                        "from": clip(r["source"]["name"], 120),
                        "relation": r["type"],
                        "to": clip(r["target"]["name"], 120),
                    }
                    for r in h.get("related", [])[:MAX_LINKED]
                ],
            }
        )
    entities = [_entity_item(reader, e) for e in matched]
    note = (
        "Quote what you use with where it came from. Nothing found means nothing is stored "
        "about it in the sources this project uses, not that the company has no rule on it."
    )
    result = {
        "query": answer["query"],
        "count": len(passages) + len(comments) + len(entities),
        "passages": passages,
        "past_comments": [past.comment_item(c) for c in comments],
        "entities": entities,
        "note": f"{note} {VOICE_NOTE}" if comments else note,
    }
    cited = [_passage_hit(h) for h in hits[:4]]
    cited += [citation_hit(past.citation(c), len(cited) + i) for i, c in enumerate(comments[:2])]
    named = [c for c in (_citation(reader, e) for e in matched) if c is not None]
    cited += [citation_hit(c, rank) for rank, c in enumerate(named, start=len(cited))]
    return {"query": answer["query"], "result": result, "cited": cited[:MAX_CITED]}


def _entity_item(reader: _Reader, entity: CompanyEntity, how: str | None = None) -> dict:
    # An entity for a tool result: what it is, its quote, and how it was found.
    item = _for_model(entity)
    if entity.description:
        item["description"] = clip(entity.description, 200)
    attributes = {
        str(k): clip(str(v), 80)
        for k, v in list((entity.attributes or {}).items())[:8]
        if v not in (None, "")
    }
    if attributes:
        item["attributes"] = attributes
    source = reader.source(entity.id)
    if source is not None:
        item["source"] = {
            "document": source["document"],
            "page": source["page"],
            "line": source["line"],
            "quoted_text": source["quote"],
        }
    else:
        item["source"] = None  # added by a person; there is no passage to quote
    if how:
        item["how"] = how
    return item


def _passage_hit(hit: dict) -> dict:
    # A search hit as a citation: the KnowledgeHit with its document id named.
    out = dict(hit)
    meta = dict(out.get("meta") or {})
    meta.setdefault("document_id", out.get("source_id"))
    out["meta"] = meta
    return out


# ---------------------------------------------------------------------------
# Citations: one entity and the passage that backs it
# ---------------------------------------------------------------------------


def _citation(reader: _Reader, entity: CompanyEntity, seen_on: int = 0) -> dict | None:
    # An entity as a citation; None when it has no passage to quote.
    source = reader.source(entity.id)
    if source is None:
        return None
    out = {
        "source_kind": "company_entity",
        "entity_id": entity.id,
        "entity_type": entity.type,
        "name": entity.name,
        "status": entity.status,
        "confirmed": _confirmed(entity),
        "document_id": source["document_id"],
        "document": source["document"],
        "document_kind": source["document_kind"],
        "page": source["page"],
        "line": source["line"],
        "quote": source["quote"],
        "label": f"{source['document']}, {source['where']}",
    }
    if seen_on:
        out["seen_on"] = seen_on
    return out


def citation_key(citation: dict) -> str:
    """Return what makes a citation one of a kind: its entity, or its past comment."""
    if citation.get("source_kind") == "review_comment":
        return f"comment:{citation.get('comment_id')}"
    return f"entity:{citation.get('entity_id')}"


def citation_hit(citation: dict, rank: int = 0) -> dict:
    """Return a company citation in the `KnowledgeHit` shape, for `knowledge.cited`.

    Args:
        citation: From `FindingCitations` or the tools: an entity and its
            quote, or a past review comment ("review_comment").
        rank: Its place in the list, 0 first; the score falls with it.

    Returns:
        For an entity, a hit with `source_kind` "company_entity",
        `source_id` the entity id, `title` e.g. "Lintel not resized after
        window change (past issue)", `text` the quote and `meta`
        {"document_id", "file_name", "page", "line", "entity_type",
        "status", "confirmed"}. For a past comment, `source_kind`
        "review_comment", `source_id` the comment id, `title` e.g.
        "Certifier, 3 Ridge Lane, A-501 (raised before)", `text` the comment
        and `meta` {"document_id", "file_name", "page", "sheet_number",
        "project_name", "reviewer", "reviewer_role", "comment_id",
        "pattern_id", "pattern_title"}.
    """
    if citation.get("source_kind") == "review_comment":
        return _comment_hit(citation, rank)
    kind = str(citation.get("entity_type") or "").replace("_", " ")
    return {
        "chunk_id": f"entity:{citation['entity_id']}",
        "source_kind": "company_entity",
        "source_id": citation["entity_id"],
        "title": f"{citation['name']} ({kind})" if kind else citation["name"],
        "text": citation["quote"],
        "score": round(1.0 / (1 + rank), 4),
        "via": "graph",
        "path": [],
        "project_id": None,
        "project_name": None,
        "sheet_revision_id": None,
        "sheet_number": None,
        "bbox_pt": None,
        "meta": {
            "document_id": citation["document_id"],
            "file_name": citation["document"],
            "page": citation["page"],
            "line": citation["line"],
            "entity_type": citation.get("entity_type"),
            "status": citation.get("status"),
            "confirmed": bool(citation.get("confirmed")),
            **({"seen_on": citation["seen_on"]} if citation.get("seen_on") else {}),
        },
    }


def _comment_hit(citation: dict, rank: int) -> dict:
    role = str(citation.get("reviewer_role") or "").replace("_", " ")
    who = role.capitalize() if role and role != "other" else citation.get("reviewer") or "Reviewer"
    where = [who, citation.get("project_name"), citation.get("sheet_number")]
    return {
        "chunk_id": f"comment:{citation['comment_id']}",
        "source_kind": "review_comment",
        "source_id": citation["comment_id"],
        "title": ", ".join(str(w) for w in where if w) + " (raised before)",
        "text": citation.get("text") or "",
        "score": round(1.0 / (1 + rank), 4),
        "via": "graph",
        "path": [],
        "project_id": None,
        "project_name": None,
        "sheet_revision_id": None,
        "sheet_number": None,
        "bbox_pt": None,
        "meta": {
            "document_id": citation.get("document_id"),
            "file_name": citation.get("file_name"),
            "page": citation.get("page"),
            "sheet_number": citation.get("sheet_number"),
            "project_name": citation.get("project_name"),
            "reviewer": citation.get("reviewer"),
            "reviewer_role": citation.get("reviewer_role"),
            "comment_id": citation["comment_id"],
            "pattern_id": citation.get("pattern_id"),
            "pattern_title": citation.get("pattern_title"),
        },
    }


def citations_text(citations: list[dict]) -> str:
    """Say in plain words which company knowledge an issue cites.

    Args:
        citations: From `FindingCitations.for_kinds`, `cite_entities` or
            `knowledge.past_reviews.PastReviews.raised_before`.

    Returns:
        e.g. 'Company knowledge: your standard "qa.md", line 7: "Every window
        tag shall appear in the window schedule." Past projects: "Lintel not
        resized after window change" (seen on 2 jobs), from "notes.md", line
        4. Raised before: Certifier "Sample Building Surveying", review of
        "3 Ridge Lane", A-501: "W5 not shown in window schedule."' Quotes and
        names sit in double quotes, so the wording guard treats them as
        quoted data. "" when there are none.
    """
    comments = [c for c in citations if c.get("source_kind") == "review_comment"]
    entities = [c for c in citations if c.get("source_kind") != "review_comment"]
    standards = [c for c in entities if c.get("entity_type") != "issue_pattern"]
    past = [c for c in entities if c.get("entity_type") == "issue_pattern"]
    parts = []
    if standards:
        said = []
        for c in standards:
            words_for = _KIND_WORDS.get(str(c.get("document_kind")), "your document")
            where = c["label"].removeprefix(f"{c['document']}, ")
            said.append(f'{words_for} "{clip(c["document"], 120)}", {where}: "{c["quote"]}"')
        parts.append("Company knowledge: " + "; ".join(said) + ".")
    if past:
        said = []
        for c in past:
            seen = c.get("seen_on")
            extra = f" (seen on {seen} job{'s' if seen != 1 else ''})" if seen else ""
            said.append(f'"{clip(c["name"], 120)}"{extra}, from "{clip(c["label"], 160)}"')
        parts.append("Past projects: " + "; ".join(said) + ".")
    if comments:
        said = [comment_phrase(c) for c in comments]
        parts.append("Raised before: " + "; ".join(said) + ".")
    return " ".join(parts)


def comment_phrase(c: dict) -> str:
    """Say who raised a past comment, where, and what it said.

    Args:
        c: A "review_comment" citation (`knowledge.past_reviews`).

    Returns:
        e.g. 'Certifier "Sample Building Surveying", review of "3 Ridge
        Lane", A-501: "W5 not shown in window schedule."'. Names and the
        comment sit in double quotes: they are quoted data.
    """
    role = str(c.get("reviewer_role") or "").replace("_", " ").strip()
    reviewer = clip(c.get("reviewer"), 80)
    if role and role != "other":
        who = f'{role.capitalize()} "{reviewer}"' if reviewer else role.capitalize()
    else:
        who = f'"{reviewer}"' if reviewer else "A reviewer"
    where = [who]
    if c.get("project_name"):
        where.append(f'review of "{clip(c["project_name"], 80)}"')
    else:
        where.append(f'"{clip(c.get("file_name"), 120)}"')
    if c.get("sheet_number"):
        where.append(clip(c["sheet_number"], 20))
    return f'{", ".join(where)}: "{clip(c.get("text"), 240)}"'


def _seen_on(reader: _Reader, patterns: list[CompanyEntity]) -> dict[str, int]:
    # Issue pattern id -> how many past projects it was seen in.
    counts: dict[str, set[str]] = defaultdict(set)
    for r in reader.relations([p.id for p in patterns]):
        if r.type != "seen_in":
            continue
        for pattern, other in ((r.source_id, r.target_id), (r.target_id, r.source_id)):
            target = reader.visible_rows.get(other)
            if target is not None and target.type == "project":
                counts[pattern].add(other)
    return {k: len(v) for k, v in counts.items()}


def cite_entities(session: Session, project_id: str, entity_ids: list[str]) -> list[dict]:
    """Return citations for entities an agent names, e.g. from company_context.

    Args:
        session: Open database session.
        project_id: The project being reviewed.
        entity_ids: Company entity ids from a tool result.

    Returns:
        One citation per id the project may see and that has a passage to
        quote, in the order given.

    Raises:
        ValueError: If an id is not a company entity this project may use
            (unknown, rejected, from another workspace or only in sources
            switched off for it), naming those ids.
    """
    ids = list(dict.fromkeys(str(i) for i in entity_ids if i))
    scope = company_scope(session, project_id=project_id)
    reader = _Reader(session, scope)
    found = reader.by_ids(ids)
    unknown = [i for i in ids if i not in found]
    if unknown:
        raise ValueError(
            f"not company knowledge this project uses: {unknown[:5]}; use entity ids from "
            "company_context or search_company_knowledge"
        )
    seen = _seen_on(reader, [e for e in found.values() if e.type == "issue_pattern"])
    out = []
    for i in ids:
        citation = _citation(reader, found[i], seen.get(i, 0))
        if citation is not None:
            out.append(citation)
    return out


# ---------------------------------------------------------------------------
# Citations a review attaches to issues (no model)
# ---------------------------------------------------------------------------


@dataclass
class _Citable:
    citation: dict
    kinds_by_relation: set[str]  # element types it is related to (stems)
    words: set[str]  # the stems of its name and description
    rank: tuple


class FindingCitations:
    """The company knowledge a review may cite on an issue, by element type.

    Built once per review run. Requirements, clauses and past issue
    patterns the project may see are cited (never rejected ones); their
    evidence is their quote, found word for word in the document. One a
    person confirmed comes before one that was only extracted. An entity
    names an element type when it is related to that element type's entity
    (`requires`, `applies_to`, `caused_by`, ...) or its name or description
    holds the word.

    Attributes:
        scope: The company documents the project may use.
    """

    def __init__(self, session: Session, project_id: str):
        self.scope = company_scope(session, project_id=project_id)
        self._items: list[_Citable] = []
        self._cache: dict[frozenset[str], list[dict]] = {}
        if not self.scope.workspace_id or not self.scope.documents:
            return
        reader = _Reader(session, self.scope)
        trusted = reader.visible(reader.rows(CITED_TYPES))
        if not trusted:
            return
        related: dict[str, set[str]] = defaultdict(set)
        for r in reader.relations([e.id for e in trusted]):
            for mine, other in ((r.source_id, r.target_id), (r.target_id, r.source_id)):
                target = reader.visible_rows.get(other)
                if target is not None and target.type == "element_type":
                    related[mine] |= {stem(_key(n)) for n in _names(target) if n}
        seen = _seen_on(reader, [e for e in trusted if e.type == "issue_pattern"])
        for e in trusted:
            citation = _citation(reader, e, seen.get(e.id, 0))
            if citation is None:
                continue
            # A person's confirmation first, then requirement before clause.
            rank = (
                not _confirmed(e),
                CITED_TYPES.index(e.type),
                -(e.mention_count or 0),
                e.name,
                e.id,
            )
            text = " ".join([e.name, e.description or ""])
            self._items.append(_Citable(citation, related.get(e.id, set()), _stems(text), rank))

    def __bool__(self) -> bool:
        return bool(self._items)

    def for_kinds(self, kinds: set[str]) -> list[dict]:
        """Return the citations for an issue about some element types.

        Args:
            kinds: Element types the issue's evidence shows, e.g. {"window", "lintel"}.

        Returns:
            At most one requirement or clause and one past issue pattern:
            the ones naming most of the kinds, then one a person confirmed,
            then named by a relation before by a word, then requirements
            before clauses. Empty when none names one of the kinds or the
            project uses no company knowledge.
        """
        stems = frozenset(stem(k.lower()) for k in kinds if k)
        if not stems or not self._items:
            return []
        if stems not in self._cache:
            scored = []
            for item in self._items:
                by_relation = stems & item.kinds_by_relation
                by_word = stems & item.words
                matched = by_relation | by_word
                if not matched:
                    continue
                not_confirmed, *rest = item.rank
                key = (-len(matched), not_confirmed, not by_relation, *rest)
                scored.append((key, item.citation))
            scored.sort(key=lambda x: x[0])
            standard = next((c for _, c in scored if c["entity_type"] != "issue_pattern"), None)
            past = next((c for _, c in scored if c["entity_type"] == "issue_pattern"), None)
            self._cache[stems] = [c for c in (standard, past) if c is not None]
        return [dict(c) for c in self._cache[stems]]


# ---------------------------------------------------------------------------
# The company_context tool
# ---------------------------------------------------------------------------


def _subject(session: Session, project_id: str, subject: str) -> dict:
    # What a subject names: its tag, element type and schedule type, and the
    # terms to look the company knowledge up by.
    from knowledge.graph import current_elements_for_tag, element_kind
    from rules.dsl import MARK_PREFIX_KIND

    text = " ".join((subject or "").split())
    # Tags such as W3; "A-501" or "WT-02" read as sheet numbers and stay words.
    tags = [t for t in identifiers(text) if "-" not in t]
    about: dict[str, Any] = {"subject": text, "tag": None, "element_type": None, "schedule": None}
    terms: list[str] = []
    for tag in tags[:1]:
        about["tag"] = tag
        elements = current_elements_for_tag(session, project_id, tag)
        kinds = [k for k in (element_kind(e) for e in elements) if k]
        kind = kinds[0] if kinds else MARK_PREFIX_KIND.get(tag[:1])
        about["element_type"] = kind
        if kind:
            terms.append(kind)
        for el in elements:
            if el.type != "schedule_row":
                continue
            values = {
                k: str(v)
                for k, v in (el.attributes or {}).items()
                if k in _PRODUCT_KEYS and v not in (None, "") and len(str(v)) <= 30
            }
            if values:
                about["schedule"] = values
                terms += list(values.values())
                break
    rest = text
    for tag in tags:
        rest = re.sub(rf"(?<![\w-]){re.escape(tag)}(?![\w-])", " ", rest, flags=re.IGNORECASE)
    rest = " ".join(rest.split())
    if rest:
        terms.append(rest)
        if not about["element_type"]:
            # "window", "lintels": an element type named by a word.
            for word in _stems(rest):
                if word in {stem(k) for k in MARK_PREFIX_KIND.values()}:
                    about["element_type"] = word
                    break
    about["terms"] = list(dict.fromkeys(t for t in terms if t))
    return about


def company_context(session: Session, project_id: str, subject: str) -> dict:
    """Collect what the company knows about a tag, element type or product.

    A tag ("W3") is looked up on the current sheets first: its element type
    ("window") and its schedule row's type or product ("WT-02") become what
    is looked for. The entities named exactly so are the starting points;
    their relations (one hop) bring the requirements, typical details,
    products and past issue patterns about them. Requirements, clauses and
    past issue patterns that mention the element type by name come too.

    Args:
        session: Open database session.
        project_id: The project whose agents ask.
        subject: e.g. "W3", "window", "lintel L3", "WT-02".

    Returns:
        {"result", "cited"}: `result` is the tool result for the model,
        {"subject", "about", "matched", "requirements", "standards",
        "details", "products", "past_issues", "other", "count", "note"},
        each group at most 5 items and at most 20 in all, each item with
        its id, type, name and its source (document, page, line and a
        quote of at most 300 characters; None for an entity a person added
        by hand). `cited` are
        `KnowledgeHit` dicts for `knowledge.cited` (at most 8). Groups are
        empty when nothing in the project's company sources is about it.

    Raises:
        ValueError: If the subject is blank.
        LookupError: If the project does not exist.
    """
    if not (subject or "").strip():
        raise ValueError("give a subject: a tag, an element type or a product, e.g. 'W3'")
    scope = company_scope(session, project_id=project_id)
    about = _subject(session, project_id, subject)
    reader = _Reader(session, scope)
    rows = reader.rows()
    terms = about["terms"]
    matched = reader.visible([e for e in rows if _named_exactly(e, terms)])
    matched.sort(key=lambda e: (e.type != "element_type", not _confirmed(e), e.name))
    matched = matched[:MAX_PER_GROUP]
    found: dict[str, tuple[CompanyEntity, str, int]] = {}  # id -> (entity, how, order)
    for r in reader.relations([e.id for e in matched]):
        for start, other in ((r.source_id, r.target_id), (r.target_id, r.source_id)):
            if start not in {e.id for e in matched}:
                continue
            entity = reader.visible_rows.get(other)
            if entity is None or other in {e.id for e in matched} or other in found:
                continue
            here = reader.visible_rows[start]
            arrow = f"{r.type} → {here.name}" if r.source_id == other else f"{here.name} {r.type} →"
            found[other] = (entity, f"linked: {arrow}", 0)
    single = {stem(_key(t)) for t in terms if t and " " not in _key(t)}
    if about.get("element_type"):
        single.add(stem(about["element_type"]))
    if single:
        named = [
            e
            for e in rows
            if e.type in ("requirement", "clause", "issue_pattern", "detail")
            and e.id not in found
            and e.id not in {m.id for m in matched}
            and _names_word(e, single)
        ]
        for e in reader.visible(named):
            word = sorted(_names_word(e, single))[0]
            found[e.id] = (e, f"names '{word}'", 1)
    groups: dict[str, list[dict]] = {
        "requirements": [],
        "standards": [],
        "details": [],
        "products": [],
        "past_issues": [],
        "other": [],
    }
    ordered = sorted(
        found.values(),
        key=lambda x: (x[2], not _confirmed(x[0]), -(x[0].mention_count or 0), x[0].name),
    )
    patterns = [e for e, _how, _o in ordered if e.type == "issue_pattern"]
    seen = _seen_on(reader, patterns)
    total = 0
    cited: list[dict] = []
    for entity, how, _order in ordered:
        group = groups[_GROUPS.get(entity.type, "other")]
        if len(group) >= MAX_PER_GROUP or total >= MAX_CONTEXT:
            continue
        item = _entity_item(reader, entity, how)
        if entity.type == "issue_pattern":
            item["seen_on_projects"] = seen.get(entity.id, 0)
        group.append(item)
        total += 1
        citation = _citation(reader, entity, seen.get(entity.id, 0))
        if citation is not None:
            cited.append(citation)
    for e in matched:
        citation = _citation(reader, e)
        if citation is not None:
            cited.insert(0, citation)
    result = {
        "subject": about["subject"],
        "about": {k: v for k, v in about.items() if k != "subject"},
        "matched": [_entity_item(reader, e) for e in matched],
        **groups,
        "count": len(matched) + total,
        "note": (
            "Name what you use with its document, page and line and quote it. Past issues are "
            "what went wrong on earlier jobs, not findings on this set. Nothing found means "
            "nothing is stored about it in the sources this project uses."
        ),
    }
    hits = [citation_hit(c, i) for i, c in enumerate(cited[:MAX_CITED])]
    return {"result": result, "cited": hits}


# ---------------------------------------------------------------------------
# The project graph view: company entities next to an element
# ---------------------------------------------------------------------------


def element_company_links(
    session: Session, project_id: str, kinds_by_element: dict[str, set[str]], limit: int = 12
) -> tuple[list[CompanyEntity], list[tuple[str, str, str, str | None, float | None]]]:
    """Return the company entities to show next to some elements, and the links.

    Each element is linked to the element type entity of its kind ("window"
    for W3) and, through that entity's relations, to the typical details,
    requirements and past issue patterns about it (one hop).

    Args:
        session: Open database session.
        project_id: The project.
        kinds_by_element: Element id to the element types it is, e.g.
            {"<W3 tag id>": {"window"}}.
        limit: The most entities to return, e.g. 12.

    Returns:
        (entities, edges): the visible entities, element types first; edges
        are (source id, target id, relation, basis, confidence): from an
        element to its element type entity ("is_a", basis "element_kind":
        the element's kind is the entity's name), and the company relations
        between the entities in their true direction (basis: the relation's
        status, "confirmed" or "proposed"). Both empty
        when the project uses no company knowledge about these kinds.
    """
    scope = company_scope(session, project_id=project_id)
    if not scope.workspace_id or not kinds_by_element:
        return [], []
    reader = _Reader(session, scope)
    wanted = {k for kinds in kinds_by_element.values() for k in kinds if k}
    types = reader.visible(
        [e for e in reader.rows(("element_type",)) if _named_exactly(e, sorted(wanted))]
    )
    if not types:
        return [], []
    entities: dict[str, CompanyEntity] = {e.id: e for e in types}
    edges: list[tuple[str, str, str, str | None, float | None]] = []
    for element_id, kinds in kinds_by_element.items():
        for e in types:
            if _named_exactly(e, sorted(kinds)):
                edges.append((element_id, e.id, "is_a", "element_kind", None))
    for r in reader.relations(list(entities)):
        # Past the limit no entity is added, but links between shown ones still are.
        for other in (r.source_id, r.target_id):
            if other not in entities and len(entities) < limit:
                entities[other] = reader.visible_rows[other]
        if r.source_id in entities and r.target_id in entities:
            edges.append((r.source_id, r.target_id, r.type, r.status, r.confidence))
    return list(entities.values()), edges
