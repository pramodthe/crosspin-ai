"""Search the knowledge base: by meaning, by words, then along the graph.

`search()` answers a question in four steps:

1. Semantic: the chunks whose embedding is nearest the question's (cosine
   distance; pgvector's `<=>` on Postgres, in Python on SQLite).
2. Keyword: the chunks that share words with the question (Postgres
   full-text rank on title and text; word overlap on SQLite). Tags and sheet
   numbers named in the question ("W3", "A-501") are matched exactly, and
   a chunk whose own tag or sheet it is counts double, so the W3 row beats
   a row that only reads alike or only mentions W3.
3. Fuse: the lists are merged with reciprocal rank fusion (each list gives a
   chunk 1 / (60 + its rank); the sums are compared).
4. Expand: from those of the three best hits that the search is sure of
   (the question names their tag or sheet, or they are near the top both by
   meaning and by words), the graph (`knowledge.graph`) is followed up to
   two hops. A linked chunk gains a share of its hit's score (less per hop,
   less from the second and third hit), on top of what its own text earned.
   Hits that are on the page because of a link, not their text, come back
   with `via: "graph"` and the path that led there.

Scope is strict. A project search covers that project (its sheets, issues,
lessons and its own company uploads), its workspace's company library (the
documents uploaded once for every project, requirements and past reviews
alike) and the workspace's lessons, including those first seen in its other
projects. A company document the project switched off
(`ProjectSourceSetting.enabled == False`) is left out, with the comments read
from it when it is a past review ("review_comment" chunks), and another
project's own uploads stay private to that project. A
workspace search covers every project in the workspace and the whole
library. Nothing from another workspace is ever returned; a search with
neither id is refused.

Company passages come back with the company context graph's entities they
mention (same document, page and line) and one hop of those entities'
relations (`knowledge.company_context.link_passages`): rejected ones never,
proposed ones marked unconfirmed.

    answer = search(session, "lintel over the kitchen window", project_id=pid)
    answer["hits"][0]["title"]        # "A-101 window tag W3"

Limits: on SQLite every chunk in scope is read for each search (fine for
tests and small projects; use Postgres beyond that). Scores are relative to
one search and cannot be compared between searches. The query text is never
logged.
"""

from __future__ import annotations

import logging
import math
import time
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
from sqlalchemy import (
    Float,
    Text,
    and_,
    bindparam,
    cast,
    false,
    func,
    literal_column,
    not_,
    or_,
    text,
)
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlmodel import Session, col, select

import storage
from index.models import (
    CompanyDocument,
    EmbeddingType,
    KnowledgeChunk,
    Lesson,
    Project,
    ReviewComment,
    Workspace,
)
from knowledge.embeddings import HASH_MODEL, embed_query, embedding_status
from knowledge.graph import Edge, Node, ProjectGraph, Reach, graph_out, passage_node_id
from knowledge.text import identifiers, mentions, snippet, words
from rules.selection import switched_off_documents

log = logging.getLogger("drc.knowledge.search")

KINDS = ("element", "company_document", "review_comment", "issue", "lesson")
# Chunks that come from a company document: left out when it is switched off.
DOCUMENT_KINDS = ("company_document", "review_comment")
# What a project search sees of the workspace's other projects: their
# lessons. Their own company uploads are private to them; the company
# library (chunks with no project) is shared by every project.
SHARED_KINDS = ("lesson",)
MODES = ("hybrid", "semantic", "keyword")
RRF_K = 60
CANDIDATES = 40  # chunks taken from each list before fusing
EXACT_WEIGHT = 2.0  # an exact match with a chunk's own tag or sheet number counts double
MAX_LIMIT = 50
GRAPH_SEEDS = 3  # how many of the best hits the graph is followed from
GRAPH_PER_SEED = 6  # the most chunks one hit may add that the text search did not find
GRAPH_DECAY = 0.8  # what a link passes on, per hop
# A link to the best hit is worth as much as being found by one more list
# (half of a full score); links to the second and third hits count for less.
GRAPH_BOOST = 0.5
GRAPH_SEED_SHARE = (1.0, 0.5, 0.25)
# Below this cosine similarity a chunk is not "near" the question at all.
MIN_SIMILARITY = {HASH_MODEL: 0.1}
MIN_SIMILARITY_DEFAULT = 0.5
# The text the full-text index is built on (see the first migration's GIN index).
_TSV_TEXT = "knowledgechunk.title || ' ' || knowledgechunk.text"


@dataclass
class Scope:
    """Which chunks a search may see.

    Attributes:
        kind: "project" or "workspace".
        own: Projects searched in full.
        shared: Other projects of the workspace; only their lessons are
            searched.
        workspace_id: The workspace, if there is one; its company library
            and workspace lessons (chunks with no project) are searched.
        excluded_documents: Company documents switched off for the project
            searched; their passages are left out.
        excluded_comments: The comments read from those documents when they
            are past reviews; their chunks are left out too.
    """

    kind: str
    own: list[str]
    shared: list[str] = field(default_factory=list)
    workspace_id: str | None = None
    excluded_documents: frozenset[str] = frozenset()
    excluded_comments: frozenset[str] = frozenset()

    def condition(self):  # noqa: ANN201 - a SQLAlchemy boolean expression
        """Return the SQL condition that keeps only the chunks in scope."""
        parts = []
        if self.own:
            parts.append(col(KnowledgeChunk.project_id).in_(self.own))
        if self.shared:
            parts.append(
                and_(
                    col(KnowledgeChunk.project_id).in_(self.shared),
                    col(KnowledgeChunk.source_kind).in_(SHARED_KINDS),
                )
            )
        if self.workspace_id:
            parts.append(
                and_(
                    KnowledgeChunk.workspace_id == self.workspace_id,
                    col(KnowledgeChunk.project_id).is_(None),
                )
            )
        if not parts:
            return false()
        visible = or_(*parts)
        hidden = sorted(self.excluded_documents | self.excluded_comments)
        if hidden:
            switched_off = and_(
                col(KnowledgeChunk.source_kind).in_(DOCUMENT_KINDS),
                col(KnowledgeChunk.source_id).in_(hidden),
            )
            return and_(visible, not_(switched_off))
        return visible

    def allows(self, chunk: KnowledgeChunk) -> bool:
        """Return whether a chunk is in scope (the same rule as `condition`)."""
        if chunk.source_kind in DOCUMENT_KINDS and (
            chunk.source_id in self.excluded_documents
            or chunk.source_id in self.excluded_comments
            or (chunk.meta or {}).get("document_id") in self.excluded_documents
        ):
            return False
        if chunk.project_id in self.own:
            return True
        if chunk.project_id in self.shared:
            return chunk.source_kind in SHARED_KINDS
        return bool(
            self.workspace_id
            and chunk.project_id is None
            and chunk.workspace_id == self.workspace_id
        )


def resolve_scope(
    session: Session, workspace_id: str | None = None, project_id: str | None = None
) -> Scope:
    """Work out what a search for a project or a workspace may see.

    Args:
        session: Open database session.
        workspace_id: Search the whole workspace (when no project is given).
        project_id: Search this project, plus its workspace's shared knowledge.

    Returns:
        The scope. For a project, the company documents it switched off are
        listed in `excluded_documents`.

    Raises:
        LookupError: If the project or workspace does not exist, or the
            project is not in the given workspace.
        ValueError: If neither id is given (a search is never unscoped).
    """
    if project_id:
        project = session.get(Project, project_id)
        if project is None:
            raise LookupError("Project not found.")
        if workspace_id and project.workspace_id != workspace_id:
            raise LookupError("Project not found in this workspace.")
        shared: list[str] = []
        if project.workspace_id:
            shared = [
                p
                for p in session.exec(
                    select(Project.id).where(Project.workspace_id == project.workspace_id)
                )
                if p != project_id
            ]
        off = frozenset(switched_off_documents(session, project_id))
        comments: frozenset[str] = frozenset()
        if off:
            comments = frozenset(
                session.exec(
                    select(ReviewComment.id).where(col(ReviewComment.document_id).in_(sorted(off)))
                )
            )
        return Scope("project", [project_id], shared, project.workspace_id, off, comments)
    if workspace_id:
        if session.get(Workspace, workspace_id) is None:
            raise LookupError("Workspace not found.")
        own = list(session.exec(select(Project.id).where(Project.workspace_id == workspace_id)))
        return Scope("workspace", own, [], workspace_id)
    raise ValueError("Give a project or a workspace to search.")


# ---------------------------------------------------------------------------
# Candidate lists
# ---------------------------------------------------------------------------


@dataclass
class _Candidates:
    semantic: list[tuple[str, float]]  # (chunk id, cosine similarity), best first
    keyword: list[tuple[str, float]]  # (chunk id, rank), best first
    exact: list[tuple[str, int, bool]]  # (chunk id, identifiers matched, is its own tag)
    chunks: dict[str, KnowledgeChunk]


def _kind_condition(kinds: list[str] | None):  # noqa: ANN202
    return col(KnowledgeChunk.source_kind).in_(kinds) if kinds else None


def _own(chunk: KnowledgeChunk, wanted: list[str]) -> bool:
    meta = chunk.meta or {}
    own = {str(meta.get("tag") or "").upper(), str(meta.get("sheet_number") or "").upper()}
    return any(w in own for w in wanted)


def _exact_matches(chunks: list[KnowledgeChunk], wanted: list[str]) -> list[tuple[str, int, bool]]:
    out = []
    for chunk in chunks:
        body = f"{chunk.title} {chunk.text}"
        count = sum(1 for w in wanted if mentions(body, w))
        if count:
            out.append((chunk.id, count, _own(chunk, wanted)))
    return out


def _candidates_python(
    session: Session,
    scope: Scope,
    query: str,
    vector: list[float],
    model: str,
    kinds: list[str] | None,
) -> _Candidates:
    # SQLite: read the chunks in scope once and compare in Python.
    conditions = [scope.condition()]
    if kinds:
        conditions.append(_kind_condition(kinds))
    rows = list(session.exec(select(KnowledgeChunk).where(*conditions)))
    chunks = {c.id: c for c in rows}

    semantic: list[tuple[str, float]] = []
    embedded = [c for c in rows if c.embedding_model == model and c.embedding]
    if embedded:
        matrix = np.asarray([c.embedding for c in embedded], dtype=np.float32)
        sims = matrix @ np.asarray(vector, dtype=np.float32)
        order = np.argsort(-sims)[:CANDIDATES]
        semantic = [(embedded[i].id, float(sims[i])) for i in order]

    wanted = Counter(words(query))
    keyword: list[tuple[str, float]] = []
    if wanted:
        counts = {c.id: Counter(words(f"{c.title} {c.text}")) for c in rows}
        total = len(rows)
        frequency = {t: sum(1 for bag in counts.values() if t in bag) for t in wanted}
        for chunk_id, bag in counts.items():
            score = 0.0
            for token in wanted:
                seen = bag.get(token, 0)
                if seen:
                    rarity = math.log(
                        1.0 + (total - frequency[token] + 0.5) / (frequency[token] + 0.5)
                    )
                    score += rarity * seen / (seen + 1.2)
            if score > 0:
                keyword.append((chunk_id, score))
        keyword.sort(key=lambda x: (-x[1], x[0]))
        keyword = keyword[:CANDIDATES]

    names = identifiers(query)
    exact = _exact_matches(rows, names) if names else []
    return _Candidates(semantic, keyword, exact, chunks)


def _candidates_postgres(
    session: Session,
    scope: Scope,
    query: str,
    vector: list[float],
    model: str,
    kinds: list[str] | None,
) -> _Candidates:
    # Postgres: nearest vectors with pgvector, words with full-text search.
    base = [scope.condition()]
    if kinds:
        base.append(_kind_condition(kinds))
    connection = session.connection()
    try:
        # With an HNSW index and a scope filter, keep scanning until enough
        # rows pass the filter (pgvector 0.8+); ignored when not available.
        with session.begin_nested():
            connection.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
    except Exception:  # noqa: BLE001 - an older pgvector has no such setting
        log.debug("hnsw.iterative_scan is not available")
    distance = col(KnowledgeChunk.embedding).op("<=>", return_type=Float())(
        cast(vector, EmbeddingType)
    )
    rows = session.exec(
        select(KnowledgeChunk.id, distance.label("distance"))
        .where(*base, KnowledgeChunk.embedding_model == model)
        .order_by(distance)
        .limit(CANDIDATES)
    ).all()
    semantic = sorted(((cid, 1.0 - float(d)) for cid, d in rows), key=lambda x: -x[1])

    # Any word may match (OR), so a long question still finds passages that
    # share only some of its words; the rank orders them.
    document = func.to_tsvector(literal_column("'english'"), literal_column(_TSV_TEXT))
    words_query = cast(
        func.replace(
            cast(func.plainto_tsquery(literal_column("'english'"), bindparam("kq", query)), Text),
            "&",
            "|",
        ),
        TSQUERY,
    )
    # 1: divide the rank by 1 + log(length), so a long chunk that repeats a
    # common word does not outrank a short passage that covers the question.
    rank = func.ts_rank_cd(document, words_query, 1)
    rows = session.exec(
        select(KnowledgeChunk.id, rank.label("rank"))
        .where(*base, document.op("@@")(words_query))
        .order_by(rank.desc(), KnowledgeChunk.id)
        .limit(CANDIDATES)
    ).all()
    keyword = [(cid, float(r)) for cid, r in rows]

    names = identifiers(query)
    named: list[KnowledgeChunk] = []
    if names:
        likes = []
        for name in names:
            pattern = f"%{name.lower()}%"
            likes.append(func.lower(KnowledgeChunk.title).like(pattern))
            likes.append(func.lower(KnowledgeChunk.text).like(pattern))
        named = list(session.exec(select(KnowledgeChunk).where(*base, or_(*likes)).limit(400)))
    exact = _exact_matches(named, names) if names else []

    chunks = {c.id: c for c in named}
    missing = [cid for cid, _ in semantic + keyword if cid not in chunks]
    if missing:
        for chunk in session.exec(
            select(KnowledgeChunk).where(col(KnowledgeChunk.id).in_(missing))
        ):
            chunks[chunk.id] = chunk
    return _Candidates(semantic, keyword, exact, chunks)


# ---------------------------------------------------------------------------
# Fusion
# ---------------------------------------------------------------------------


@dataclass
class _Hit:
    chunk: KnowledgeChunk
    score: float
    via: str
    path: list[Edge] = field(default_factory=list)
    graph: ProjectGraph | None = None
    # True when the question names this chunk's own tag or sheet, or it is
    # near the top by meaning and by words alike: sure enough to follow its links.
    sure: bool = False


def _min_similarity(model: str) -> float:
    return MIN_SIMILARITY.get(model, MIN_SIMILARITY_DEFAULT)


def _shares_enough(query_words: set[str], chunk: KnowledgeChunk | None) -> bool:
    # A chunk found by words alone must share at least half of the question's
    # words: one common word ("cross" in "zebra crossing") is not a match.
    if chunk is None or not query_words:
        return False
    shared = query_words & set(words(f"{chunk.title} {chunk.text}"))
    return len(shared) >= max(1, math.ceil(len(query_words) / 2))


def _fuse(found: _Candidates, model: str, mode: str, query: str) -> list[_Hit]:
    floor = _min_similarity(model)
    similarity = dict(found.semantic)
    semantic = [cid for cid, sim in found.semantic if sim >= floor] if mode != "keyword" else []
    near = set(semantic) | {cid for cid, _n, _own_tag in found.exact}
    query_words = set(words(query))
    keyword = [
        cid
        for cid, _ in (found.keyword if mode != "semantic" else [])
        if cid in near or _shares_enough(query_words, found.chunks.get(cid))
    ]
    keyword_rank = {cid: i for i, cid in enumerate(keyword)}
    exact: list[str] = []
    if mode != "semantic":
        ordered = sorted(
            found.exact,
            key=lambda x: (
                -x[1],
                not x[2],
                keyword_rank.get(x[0], len(keyword)),
                -similarity.get(x[0], 0.0),
                x[0],
            ),
        )
        exact = [cid for cid, _n, _own_tag in ordered][:CANDIDATES]
    named = {cid for cid, _n, own_tag in found.exact if own_tag} if mode != "semantic" else set()
    lists = [(semantic, 1.0), (keyword, 1.0), (exact, EXACT_WEIGHT)]
    best = sum(weight / (RRF_K + 1) for ids, weight in lists if ids)
    scores: dict[str, float] = {}
    for ids, weight in lists:
        for position, chunk_id in enumerate(ids, start=1):
            # Only the named element itself counts double; a chunk that merely
            # mentions the tag counts once, so it cannot outrank the element
            # by repeating the tag more often.
            if ids is exact and chunk_id not in named:
                weight_here = 1.0
            else:
                weight_here = weight
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight_here / (RRF_K + position)
    in_semantic, in_words = set(semantic), set(keyword) | set(exact)
    leaders = [set(ids[:GRAPH_SEEDS]) for ids in (semantic, keyword) if ids]
    hits = []
    for chunk_id, score in scores.items():
        chunk = found.chunks.get(chunk_id)
        if chunk is None:
            continue
        if chunk_id in in_semantic and chunk_id in in_words:
            via = "hybrid"
        elif chunk_id in in_semantic:
            via = "semantic"
        else:
            via = "keyword"
        sure = chunk_id in named or (bool(leaders) and all(chunk_id in top for top in leaders))
        hits.append(_Hit(chunk, score / best if best else 0.0, via, sure=sure))
    hits.sort(key=lambda h: (-h.score, h.chunk.id))
    return _dedupe(hits)


def _dedupe(hits: list[_Hit]) -> list[_Hit]:
    # Three identical W1 tags on one sheet give three identical chunks: keep the best.
    seen: set[tuple] = set()
    out = []
    for hit in hits:
        key = (
            hit.chunk.project_id,
            hit.chunk.sheet_revision_id,
            hit.chunk.source_kind,
            hit.chunk.text,
        )
        if key not in seen:
            seen.add(key)
            out.append(hit)
    return out


# ---------------------------------------------------------------------------
# Graph expansion
# ---------------------------------------------------------------------------


def node_id_of(chunk: KnowledgeChunk) -> str:
    """Return the graph node a chunk stands for, e.g. the element id or issue id."""
    if chunk.source_kind == "company_document":
        meta = chunk.meta or {}
        return passage_node_id(
            chunk.source_id, int(meta.get("page") or 1), int(meta.get("line") or 1)
        )
    return chunk.source_id


def _node_for(graph: ProjectGraph, chunk: KnowledgeChunk) -> Node | None:
    if chunk.source_kind == "element":
        return graph.element_node(chunk.source_id)
    if chunk.source_kind == "issue":
        return graph.issue_node(chunk.source_id)
    if chunk.source_kind == "lesson":
        return graph.lesson_node(chunk.source_id)
    if chunk.source_kind == "company_document":
        meta = chunk.meta or {}
        return graph.passage_node(
            chunk.source_id, int(meta.get("page") or 1), int(meta.get("line") or 1)
        )
    return None


class _Graphs:
    # One `ProjectGraph` per project touched by a search.
    def __init__(self, session: Session, scope: Scope):
        self.session = session
        self.scope = scope
        self._by_project: dict[str, ProjectGraph] = {}

    def of(self, chunk: KnowledgeChunk) -> ProjectGraph | None:
        project_id = chunk.project_id
        shared = chunk.source_kind in ("company_document", "lesson")
        if shared and project_id not in self.scope.own and self.scope.kind == "project":
            # A library document or a shared lesson is linked from the searched project.
            project_id = self.scope.own[0]
        if not project_id:
            return None
        if project_id not in self._by_project:
            self._by_project[project_id] = ProjectGraph(self.session, project_id)
        return self._by_project[project_id]

    def all(self) -> list[ProjectGraph]:
        return list(self._by_project.values())


def _chunks_for_nodes(
    session: Session, scope: Scope, reaches: list[Reach], kinds: list[str] | None
) -> dict[str, list[KnowledgeChunk]]:
    # Node id -> the chunks that stand for it, in scope only.
    sources: dict[str, list[Reach]] = {}
    for reach in reaches:
        if reach.node.kind in ("sheet", "rule"):
            continue
        source = reach.node.id.split("#", 1)[0]
        sources.setdefault(source, []).append(reach)
    if not sources:
        return {}
    conditions = [scope.condition(), col(KnowledgeChunk.source_id).in_(list(sources))]
    if kinds:
        conditions.append(_kind_condition(kinds))
    out: dict[str, list[KnowledgeChunk]] = {}
    for chunk in session.exec(select(KnowledgeChunk).where(*conditions)):
        out.setdefault(node_id_of(chunk), []).append(chunk)
    return out


def _expand(
    session: Session,
    scope: Scope,
    hits: list[_Hit],
    graphs: _Graphs,
    kinds: list[str] | None,
    limit: int,
) -> list[_Hit]:
    # Reinforce along the graph. Each of the best hits that the search is
    # sure of (see `_Hit.sure`) passes a share of its score to the chunks it
    # is linked to: less per hop, and less from the second and third hit
    # than from the first. A chunk the text search also found adds that to
    # its own score, so the lintel that supports the window asked about
    # outranks lintels that merely share the word; a chunk only the links
    # found comes in with the passed-on share alone.
    # `hits` is every fused hit, best first; returns the best `limit`.
    by_chunk = {h.chunk.id: h for h in hits}
    text_rank = {h.chunk.id: rank for rank, h in enumerate(hits)}
    gained: dict[str, float] = {}
    reached_by: dict[str, tuple[float, list[Edge], ProjectGraph]] = {}
    for share, seed in zip(GRAPH_SEED_SHARE, hits[:GRAPH_SEEDS], strict=False):
        if not seed.sure:
            continue  # a hit only one ranking favours could lead its links astray
        passed = GRAPH_BOOST * share * seed.score
        # The hit keeps the same amount itself, so its links never outrank it.
        gained[seed.chunk.id] = gained.get(seed.chunk.id, 0.0) + passed
        graph = graphs.of(seed.chunk)
        node = _node_for(graph, seed.chunk) if graph else None
        if graph is None or node is None:
            continue
        reached, _edges = graph.neighbourhood([node.id], hops=2, max_nodes=40)
        found = [r for r in reached.values() if r.hops > 0]
        chunks = _chunks_for_nodes(session, scope, found, kinds)
        added = 0
        for reach in found:
            gain = passed * (GRAPH_DECAY**reach.hops)
            for chunk in chunks.get(reach.node.id, []):
                if chunk.id == seed.chunk.id:
                    continue
                if chunk.id not in by_chunk:
                    if added >= GRAPH_PER_SEED:
                        continue
                    by_chunk[chunk.id] = _Hit(chunk, 0.0, "graph")
                    added += 1
                gained[chunk.id] = gained.get(chunk.id, 0.0) + gain
                if gain > reached_by.get(chunk.id, (0.0,))[0]:
                    reached_by[chunk.id] = (gain, list(reach.path), graph)
    if not gained:
        return hits[: max(limit, 1)]  # no hit to be sure of: the text ranking stands
    for chunk_id, hit in by_chunk.items():
        hit.score += gained.get(chunk_id, 0.0)
    # Back onto 0 to 1: a sure top hit with nothing linked to it keeps its
    # score, and when hits reinforce each other the best of them scores 1.
    scale = max([1.0 + GRAPH_BOOST, *(h.score for h in by_chunk.values())])
    for hit in by_chunk.values():
        hit.score /= scale
    merged = sorted(by_chunk.values(), key=lambda h: (-h.score, h.chunk.id))
    out = _dedupe(merged)[: max(limit, 1)]
    for hit in out:
        # "graph" tells the reader why a hit is on the page: the links put it
        # there, not its text (it was not found by text, or too far down).
        link = reached_by.get(hit.chunk.id)
        if link is not None and text_rank.get(hit.chunk.id, limit) >= limit:
            hit.via, hit.path, hit.graph = "graph", link[1], link[2]
    return out


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def _hit_out(hit: _Hit, query: str, project_names: dict[str, str]) -> dict:
    chunk = hit.chunk
    meta = {k: v for k, v in (chunk.meta or {}).items() if k != "bbox_pt"}
    meta["node_id"] = node_id_of(chunk)
    path = hit.graph.path_steps(hit.path) if hit.graph and hit.path else []
    return {
        "chunk_id": chunk.id,
        "source_kind": chunk.source_kind,
        "source_id": chunk.source_id,
        "title": chunk.title,
        "text": snippet(chunk.text, query),
        "score": round(max(0.0, min(1.0, hit.score)), 4),
        "via": hit.via,
        "path": path,
        "project_id": chunk.project_id,
        "project_name": project_names.get(chunk.project_id or ""),
        "sheet_revision_id": chunk.sheet_revision_id,
        "sheet_number": (chunk.meta or {}).get("sheet_number"),
        "bbox_pt": (chunk.meta or {}).get("bbox_pt"),
        "meta": meta,
    }


def _answer_graph(hits: list[_Hit], graphs: _Graphs) -> dict:
    # The hits, the things on the paths between them, and their sheets.
    nodes: dict[str, Node] = {}
    edges: dict[tuple[str, str, str], Edge] = {}
    per_graph: dict[int, tuple[ProjectGraph, list[str]]] = {}
    for hit in hits:
        graph = hit.graph or graphs.of(hit.chunk)
        node = _node_for(graph, hit.chunk) if graph else None
        if graph is None or node is None:
            continue
        nodes[node.id] = node
        per_graph.setdefault(id(graph), (graph, []))[1].append(node.id)
        for edge in hit.path:
            edges[(edge.source, edge.target, edge.relation)] = edge
            for end in (edge.source, edge.target):
                if end in graph.nodes:
                    nodes[end] = graph.nodes[end]
                    per_graph[id(graph)][1].append(end)
    for graph, node_ids in per_graph.values():
        wanted = list(dict.fromkeys(node_ids))
        for found in graph.edges_of(wanted).values():
            for edge in found:
                if edge.relation == "on_sheet":
                    sheet = graph.sheet_node(edge.target)
                    if sheet is not None and edge.source in nodes:
                        nodes[sheet.id] = sheet
                        edges[(edge.source, edge.target, edge.relation)] = edge
                elif edge.source in nodes and edge.target in nodes:
                    edges[(edge.source, edge.target, edge.relation)] = edge
    return graph_out(list(nodes.values()), list(edges.values()))


def search(
    session: Session,
    query: str,
    *,
    workspace_id: str | None = None,
    project_id: str | None = None,
    kinds: list[str] | None = None,
    limit: int = 8,
    expand: bool = True,
    mode: str = "hybrid",
    link_entities: bool = True,
) -> dict:
    """Answer a question from the knowledge base, with citations and links.

    Finds chunks by meaning and by words and fuses the two rankings. Then
    it follows the graph from the best hits it is sure of: what they are
    linked to (their schedule rows, the lintel that supports a window, the
    issue pinned on them, the guideline a rule quotes) moves up, and a hit
    that is in the answer because of a link carries the path that led to
    it. When no top hit is sure enough, the fused ranking is returned as is.

    Args:
        session: Open database session.
        query: The question, e.g. "lintel over the kitchen window".
        workspace_id: Search every project of this workspace.
        project_id: Search this project, plus the company documents and
            lessons of its workspace. Wins when both ids are given.
        kinds: Only these sources, e.g. ["company_document"]; None is all
            of "element", "company_document", "review_comment" (a comment
            of a past review), "issue", "lesson".
        limit: The most hits to return, 1 to 50, e.g. 8.
        expand: False skips the graph step (no `via: "graph"` hits).
        mode: "hybrid" (both rankings), "semantic" or "keyword" alone; the
            retrieval evaluation compares them.
        link_entities: Add to each company passage the company entities it
            mentions and one hop of their relations (True by default).

    Returns:
        A `KnowledgeAnswer` dict: {"query", "hits", "graph",
        "embedding_provider"}. Hits are best first, each a `KnowledgeHit`
        with a snippet, a 0 to 1 score that only ranks hits within this
        answer, `via` ("semantic", "keyword", "hybrid" or "graph") and, for
        graph hits, `path`. A "company_document" hit also has `entities`
        ([{"id", "type", "name", "status", "confirmed"}]) and `related`
        ([{"id", "type", "status", "confirmed", "source", "target"}]),
        empty when nothing is linked. `hits` is empty (and the graph has no
        nodes) when nothing in scope shares words with the question or is
        near it in meaning, or the question is blank.

    Raises:
        LookupError: If the project or workspace does not exist.
        ValueError: If neither id is given, or `kinds` or `mode` names
            something unknown.
    """
    started = time.perf_counter()
    scope = resolve_scope(session, workspace_id, project_id)
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}.")
    kinds = list(dict.fromkeys(kinds)) if kinds else None
    if kinds and any(k not in KINDS for k in kinds):
        raise ValueError(f"kinds must be among {', '.join(KINDS)}.")
    limit = max(1, min(int(limit), MAX_LIMIT))
    question = " ".join((query or "").split())
    empty_graph = graph_out([], [])
    if not question:
        return {
            "query": question,
            "hits": [],
            "graph": empty_graph,
            "embedding_provider": embedding_status().provider,
        }
    vector, model = embed_query(question)
    dialect = session.get_bind().dialect.name
    finder = _candidates_postgres if dialect == "postgresql" else _candidates_python
    found = finder(session, scope, question, vector, model, kinds)
    hits = _fuse(found, model, mode, question)
    graphs = _Graphs(session, scope)
    if expand and hits:
        hits = _expand(session, scope, hits, graphs, kinds, limit)
    hits = [h for h in hits[:limit] if scope.allows(h.chunk)]
    names = _project_names(session, {h.chunk.project_id for h in hits if h.chunk.project_id})
    out = [_hit_out(h, question, names) for h in hits]
    if link_entities:
        _link_company(session, scope, out)
    answer = {
        "query": question,
        "hits": out,
        "graph": _answer_graph(hits, graphs) if hits else empty_graph,
        "embedding_provider": embedding_status().provider,
    }
    log.info(
        "knowledge search scope=%s projects=%d hits=%d graph_hits=%d in %.3fs",
        scope.kind,
        len(scope.own),
        len(hits),
        sum(1 for h in hits if h.via == "graph"),
        time.perf_counter() - started,
    )
    return answer


def _link_company(session: Session, scope: Scope, hits: list[dict]) -> None:
    # Add the company entities each company passage mentions. The passages
    # are what the answer is for, so a failure here leaves them unlinked
    # (logged) rather than failing the search.
    from knowledge.company_context import company_scope, link_passages

    if not any(h["source_kind"] == "company_document" for h in hits):
        return

    def link() -> None:
        if scope.kind == "project":
            company = company_scope(session, project_id=scope.own[0])
        else:
            company = company_scope(session, workspace_id=scope.workspace_id)
        link_passages(session, company, hits)

    try:
        if session.get_bind().dialect.name == "postgresql":
            # A savepoint, so a failed query does not spoil the session's transaction.
            with session.begin_nested():
                link()
        else:
            link()
    except Exception as exc:  # noqa: BLE001 - see above
        log.warning("company entity linking failed: %s", type(exc).__name__)
        for h in hits:
            if h["source_kind"] == "company_document":
                h.setdefault("entities", [])
                h.setdefault("related", [])


def _project_names(session: Session, project_ids: set[str]) -> dict[str, str]:
    if not project_ids:
        return {}
    rows = session.exec(
        select(Project.id, Project.name).where(col(Project.id).in_(list(project_ids)))
    ).all()
    return dict(rows)


# ---------------------------------------------------------------------------
# Stats, documents, context for judged rules
# ---------------------------------------------------------------------------


def knowledge_stats(
    session: Session, *, workspace_id: str | None = None, project_id: str | None = None
) -> dict:
    """Count what the knowledge base holds for a project or a workspace.

    Args:
        session: Open database session.
        workspace_id: Count the whole workspace.
        project_id: Count what a search of this project would cover.

    Returns:
        A `KnowledgeStats` dict: {"chunks", "chunks_by_kind" ("element",
        "company_document", "issue" and "lesson", 0 when none, and
        "review_comment" when past review comments are indexed), "documents",
        "lessons", "embedding_provider", "embedding_model", "fallback",
        "last_indexed_at"}. `fallback` is
        true when the configured provider could not be used and hash vectors
        took its place, now or for chunks already stored. All counts are 0
        and `last_indexed_at` is None for an empty knowledge base.

    Raises:
        LookupError: If the project or workspace does not exist.
        ValueError: If neither id is given.
    """
    scope = resolve_scope(session, workspace_id, project_id)
    rows = session.exec(
        select(
            KnowledgeChunk.source_kind,
            KnowledgeChunk.embedding_model,
            func.count(KnowledgeChunk.id),
            func.max(KnowledgeChunk.created_at),
        )
        .where(scope.condition())
        .group_by(KnowledgeChunk.source_kind, KnowledgeChunk.embedding_model)
    ).all()
    # The four kinds always; "review_comment" only once past reviews are indexed.
    by_kind = {k: 0 for k in KINDS if k != "review_comment"}
    latest = None
    hashed = 0
    for kind, model, count, newest in rows:
        by_kind[kind] = by_kind.get(kind, 0) + int(count)
        hashed += int(count) if model == HASH_MODEL else 0
        if newest is not None and (latest is None or newest > latest):
            latest = newest
    documents = len(_visible_documents(session, scope))
    status = embedding_status()
    return {
        "chunks": sum(by_kind.values()),
        "chunks_by_kind": by_kind,
        "documents": int(documents or 0),
        "lessons": len(visible_lessons(session, scope)),
        "embedding_provider": status.provider,
        "embedding_model": status.model,
        "fallback": bool(status.fallback or (status.configured != "hash" and hashed > 0)),
        "last_indexed_at": latest.isoformat() if latest else None,
    }


def _visible_documents(session: Session, scope: Scope) -> list[CompanyDocument]:
    # The company documents a scope's search covers, newest first: a
    # project's own uploads and its workspace's library (without the ones it
    # switched off); for a workspace, all of its projects' uploads and the library.
    parts = []
    if scope.own:
        parts.append(col(CompanyDocument.project_id).in_(scope.own))
    if scope.workspace_id:
        parts.append(
            and_(
                CompanyDocument.workspace_id == scope.workspace_id,
                col(CompanyDocument.project_id).is_(None),
            )
        )
    if not parts:
        return []
    rows = session.exec(
        select(CompanyDocument)
        .where(or_(*parts))
        .order_by(col(CompanyDocument.created_at).desc(), col(CompanyDocument.id))
    )
    return [d for d in rows if d.id not in scope.excluded_documents]


def visible_lessons(session: Session, scope: Scope) -> list[Lesson]:
    """Return the lessons a scope can see, newest first, archived ones left out.

    Args:
        session: Open database session.
        scope: From `resolve_scope`.

    Returns:
        Lessons of the scope's workspace, or of its projects when it has no
        workspace. Empty if there are none.
    """
    conditions = []
    projects = scope.own + scope.shared
    if scope.workspace_id:
        conditions.append(Lesson.workspace_id == scope.workspace_id)
    if projects:
        conditions.append(col(Lesson.project_id).in_(projects))
    if not conditions:
        return []
    return list(
        session.exec(
            select(Lesson)
            .where(or_(*conditions), Lesson.status != "archived")
            .order_by(col(Lesson.updated_at).desc())
        )
    )


def workspace_documents(session: Session, workspace_id: str) -> list[dict]:
    """List the company documents of a workspace: its library and project uploads.

    Args:
        session: Open database session.
        workspace_id: The workspace.

    Returns:
        `CompanyDocumentOut` dicts with `project_id` and `project_name`
        added (both None for a library document), newest first. Empty if
        the workspace has no documents.

    Raises:
        LookupError: If the workspace does not exist.
    """
    scope = resolve_scope(session, workspace_id=workspace_id)
    names = _project_names(session, set(scope.own))
    return [
        {
            "id": doc.id,
            "file_name": doc.file_name,
            "created_at": doc.created_at.isoformat(),
            "file_url": storage.browser_url(doc.blob_url),
            "project_id": doc.project_id,
            "project_name": names.get(doc.project_id, "") if doc.project_id else None,
        }
        for doc in _visible_documents(session, scope)
    ]


def judge_context(session: Session, project_id: str, rule_text: str) -> dict:
    """Collect what the knowledge base knows that bears on judging one rule.

    The judge sees this as quoted data next to the sheet: how the practice's
    own documents word the requirement, and how similar issues ended before
    (so it does not flag again what a person dismissed as intended).

    Args:
        session: Open database session.
        project_id: The project being reviewed.
        rule_text: The rule, e.g. "Wet areas carry a waterproofing note."

    Returns:
        {"guideline_passages": [{"source", "quoted_text"}, ...] (at most 3),
        "past_issues": [{"issue", "project", "title", "outcome",
        "quoted_text"}, ...] (at most 3, resolved or dismissed only, from
        the project's whole workspace)}. Both lists are empty when nothing
        relevant is stored.

    Raises:
        LookupError: If the project does not exist.
    """
    project = session.get(Project, project_id)
    where = (
        {"workspace_id": project.workspace_id}
        if project is not None and project.workspace_id
        else {"project_id": project_id}
    )
    # Nothing stored that could bear on a rule: answer without embedding the rule.
    scope = resolve_scope(session, **where)
    stored = session.exec(
        select(KnowledgeChunk.id)
        .where(
            scope.condition(), col(KnowledgeChunk.source_kind).in_(["company_document", "issue"])
        )
        .limit(1)
    ).first()
    if stored is None:
        return {"guideline_passages": [], "past_issues": []}
    passages = search(
        session,
        rule_text,
        project_id=project_id,
        kinds=["company_document"],
        limit=3,
        expand=False,
        link_entities=False,  # the judge reads the passages only
    )["hits"]
    issues = search(session, rule_text, kinds=["issue"], limit=12, expand=False, **where)["hits"]
    ended = [h for h in issues if h["meta"].get("status") in ("resolved", "dismissed")][:3]
    return {
        "guideline_passages": [{"source": h["title"], "quoted_text": h["text"]} for h in passages],
        "past_issues": [
            {
                "issue": h["meta"].get("issue_number"),
                "project": h["project_name"],
                "title": h["title"],
                "outcome": h["meta"].get("ending") or h["meta"].get("status"),
                "quoted_text": h["text"],
            }
            for h in ended
        ],
    }
