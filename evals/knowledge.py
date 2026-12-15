"""Retrieval evaluation: does a knowledge search bring back the right chunks?

Run from `apps/api`:

    DRC_DOTENV=0 uv run python ../../evals/knowledge.py

For each embedding provider (`hash`, then `local`) it builds sample set A in
a fresh temporary database, the way a practice would use the app, and asks
the questions in `QUESTIONS`:

1. Create a project in a workspace and read the revision A drawings.
2. Add the practice checklist as a company document and confirm its rules.
3. Run a review, read the revision B drawings, run the cross-discipline
   check, close two issues with a comment, and generate lessons.
4. Rebuild the knowledge index from nothing (timed), then search.

Each question lists the chunks that should come back, described by what
they are (source kind plus tag, sheet, line or words), never by id. Recall@5
is the share of those chunks found in the first five hits, averaged over the
questions, and is printed for three ways of searching:

    semantic        nearest embeddings only
    hybrid          embeddings and words, fused (reciprocal rank fusion)
    hybrid + graph  hybrid, then the links of the best hits are followed

Everything runs offline (no model key): issues come from the lookup rules,
lessons from the template. `--providers hash` runs one provider; `local` is
skipped with a note when its model cannot be loaded (no network on the first
run). `--database-url` runs on another database, e.g. Postgres with pgvector;
the default is a temporary SQLite file. `--verbose` prints the hits of every
question and `--show-chunks` lists what was indexed.

Limits: 17 questions over one made-up set is a smoke test of the ranking,
not a benchmark; the numbers move when the chunk texts or the questions do.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
API_DIR = REPO / "apps" / "api"
SET = "set-a"
TOP_K = 5
MODES = (
    ("semantic", {"mode": "semantic", "expand": False}),
    ("hybrid", {"mode": "hybrid", "expand": False}),
    ("hybrid + graph", {"mode": "hybrid", "expand": True}),
)


@dataclass(frozen=True)
class Want:
    """One chunk a question should bring back, described by what it is.

    Attributes:
        kind: The source kind: "element", "company_document", "issue" or "lesson".
        meta: Values the hit's `meta` must have, e.g. {"type": "schedule_row",
            "tag": "W3"} or {"line": 5}. Text values compare without case.
        sheet: The hit's sheet number, e.g. "A-501"; None accepts any.
        words: Words the hit's title or text must all contain, e.g.
            ("W6", "schedule row"); case does not matter.
    """

    kind: str
    meta: dict = field(default_factory=dict)
    sheet: str | None = None
    words: tuple[str, ...] = ()

    def matches(self, hit: dict) -> bool:
        """Return whether a `KnowledgeHit` is the chunk this describes."""
        if hit["source_kind"] != self.kind:
            return False
        if self.sheet and (hit.get("sheet_number") or "").upper() != self.sheet.upper():
            return False
        for key, value in self.meta.items():
            found = hit["meta"].get(key)
            if isinstance(value, str):
                if str(found or "").lower() != value.lower():
                    return False
            elif found != value:
                return False
        text = f"{hit['title']} {hit['text']}".lower()
        return all(word.lower() in text for word in self.words)

    def label(self) -> str:
        """Return a short description for the printed report."""
        parts = [self.kind]
        parts += [f"{k}={v}" for k, v in self.meta.items()]
        if self.sheet:
            parts.append(f"sheet={self.sheet}")
        if self.words:
            parts.append("words=" + "+".join(self.words))
        return " ".join(parts)


def _row(tag: str, sheet: str) -> Want:
    return Want("element", {"type": "schedule_row", "tag": tag}, sheet)


def _tag(tag: str, sheet: str) -> Want:
    return Want("element", {"type": "tag", "tag": tag}, sheet)


def _line(line: int) -> Want:
    return Want("company_document", {"line": line})


# The questions, each with the chunks that should be among the first five
# hits. Lines are those of samples/set-a/practice-qa-checklist.md, counting
# its non-blank lines from 1.
QUESTIONS: list[tuple[str, list[Want]]] = [
    # A tag named in the question: the schedule row that holds the answer.
    ("How wide is W3?", [_row("W3", "A-501")]),
    ("What size is door D2?", [_row("D2", "A-501")]),
    # Links: the answer is one or two relations away from what the words name.
    ("Which lintel is over window W3?", [_row("L3", "S-501")]),
    ("the lintel over the kitchen window", [_tag("W3", "A-101"), _row("L3", "S-501")]),
    ("What does lintel L1 support?", [_row("L1", "S-501"), _row("W1", "A-501")]),
    ("window in the bathroom", [_tag("W4", "A-101")]),
    # Sheet text.
    (
        "What is the scale of the ground floor plan?",
        [Want("element", {"type": "title_block"}, "A-101")],
    ),
    ("Are the lintels galvanised?", [Want("element", {"type": "note"}, words=("galvanis",))]),
    ("Where are window sizes and types shown?", [Want("element", {"type": "note"}, "A-201")]),
    # The practice's own document, by line.
    ("What does our checklist say about the drawing date?", [_line(5)]),
    ("waterproofing note for wet areas", [_line(8)]),
    ("Must lintel schedules match the opening widths?", [_line(11)]),
    ("revision clouds and the revision letter", [_line(12)]),
    # Issues and how they ended, and the lesson drawn from them.
    (
        "Have we seen a tag without a schedule row before?",
        [Want("issue", words=("W6", "schedule row")), Want("issue", words=("D4", "schedule row"))],
    ),
    (
        "Was anything dismissed as intended by the architect?",
        [Want("issue", {"status": "dismissed"})],
    ),
    (
        "W3 widened to 1800: what about the lintel?",
        [Want("issue", words=("W3", "L3")), _row("L3", "S-501")],
    ),
    ("lessons about tags without schedule rows", [Want("lesson", words=("schedule rows",))]),
]


def _prepare_environment(work: Path, database_url: str | None) -> None:
    # Settings are read once, so the environment is set before any app import.
    os.environ["DATABASE_URL"] = database_url or f"sqlite:///{work / 'eval.db'}"
    os.environ["STORAGE_DIR"] = str(work / "files")
    os.environ["LLM_API_KEY"] = ""  # offline: lookup rules and template lessons only
    os.environ.pop("ANTHROPIC_API_KEY", None)
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
    if str(API_DIR) not in sys.path:
        sys.path.insert(0, str(API_DIR))


def _discipline(file_name: str) -> str:
    return "structural" if "struct" in file_name.lower() else "architectural"


def _ingest(project_id: str, paths: list[Path]) -> list[str]:
    import storage
    from db import session_scope
    from index.documents import register_document
    from index.links import build_project_links
    from reader.pipeline import ingest_sheet_revision

    revision_ids: list[str] = []
    with session_scope() as session:
        for path in paths:
            blob = storage.save_bytes(path.read_bytes(), path.name)
            _doc, revs = register_document(
                session, project_id, blob, path.name, _discipline(path.name)
            )
            session.flush()
            for rev in revs:
                ingest_sheet_revision(session, rev.id)
                revision_ids.append(rev.id)
        build_project_links(session, project_id)
    return revision_ids


def _close(project_id: str, words: tuple[str, ...], status: str, comment: str) -> None:
    # Resolve or dismiss the first issue whose title has all the words, as a
    # person would in the app, with a closing comment.
    from sqlmodel import select

    from db import session_scope
    from index.models import Comment, Finding, utcnow
    from knowledge.indexing import index_finding

    with session_scope() as session:
        findings = session.exec(
            select(Finding).where(Finding.project_id == project_id).order_by(Finding.number)
        )
        for finding in findings:
            if all(w.lower() in finding.title.lower() for w in words):
                finding.status, finding.status_by, finding.status_at = status, "Sam", utcnow()
                session.add(finding)
                session.add(Comment(finding_id=finding.id, author_name="Sam", body=comment))
                session.flush()
                index_finding(session, finding.id)
                return
    raise RuntimeError(f"no issue titled like {words}; the sample set or the rules changed")


async def build_project(name: str) -> str:
    """Build sample set A as a reviewed project and return its id.

    Reads revision A, adds the checklist and confirms its rules, runs a
    review, reads revision B, runs the cross-discipline check, closes two
    issues with a comment and generates lessons. Offline throughout.

    Args:
        name: The project's name, e.g. "Knowledge evaluation (hash)".

    Returns:
        The project's id. Its knowledge index is up to date.
    """
    from sqlmodel import select

    import storage
    from agents.events import EventSink
    from agents.review import run_review
    from checks.cross_discipline import run_cross_discipline_check
    from company.rules_from_docs import ingest_company_document
    from config import get_settings
    from db import session_scope
    from index.models import Project, Rule, Workspace
    from knowledge.lessons import generate_lessons
    from rules.seed import seed_project_rules

    set_dir = get_settings().samples_dir / SET
    with session_scope() as session:
        workspace = Workspace(name=f"{name} workspace")
        session.add(workspace)
        session.flush()
        project = Project(name=name, workspace_id=workspace.id)
        session.add(project)
        session.flush()
        seed_project_rules(session, project.id)
        project_id = project.id

    _ingest(project_id, sorted(set_dir.glob("*-rev-a-*.pdf")))
    checklist = set_dir / "practice-qa-checklist.md"
    data = checklist.read_bytes()
    blob = storage.save_bytes(data, checklist.name)
    await ingest_company_document(project_id, blob, checklist.name, data)
    with session_scope() as session:
        for rule in session.exec(select(Rule).where(Rule.project_id == project_id)):
            if rule.source_document_id:
                rule.confirmed = True  # a person confirms proposed rules before a review
                session.add(rule)
    await run_review(project_id, ["architecture", "company-assistant"], None, EventSink())
    new_revisions = _ingest(project_id, sorted(set_dir.glob("*-rev-b-*.pdf")))
    with session_scope() as session:
        run_cross_discipline_check(session, project_id, new_revisions, "eval")
    _close(project_id, ("D4", "schedule row"), "resolved", "Row added to the door schedule.")
    _close(
        project_id,
        ("W6", "schedule row"),
        "dismissed",
        "Intended by the architect: W6 is a fixed pane detailed on the elevation.",
    )
    await generate_lessons(project_id)
    return project_id


def reindex_from_nothing(project_id: str) -> tuple[int, float]:
    """Delete a project's chunks, index it again and time it.

    Args:
        project_id: The project.

    Returns:
        (chunks, seconds): how many chunks were embedded and how long the
        whole rebuild took (chunking, embedding and writing).
    """
    from sqlmodel import col, delete

    from db import session_scope
    from index.models import KnowledgeChunk
    from knowledge.indexing import rebuild_project

    with session_scope() as session:
        session.exec(delete(KnowledgeChunk).where(col(KnowledgeChunk.project_id) == project_id))
    started = time.perf_counter()
    with session_scope() as session:
        result = rebuild_project(session, project_id)
    return result["indexed"], time.perf_counter() - started


def recall_at_k(hits: list[dict], wanted: list[Want], k: int = TOP_K) -> float:
    """Return the share of the wanted chunks found in the first `k` hits.

    Args:
        hits: `KnowledgeHit` dicts, best first.
        wanted: The chunks the question should bring back.
        k: How many hits count, e.g. 5.

    Returns:
        0.0 to 1.0; 1.0 when every wanted chunk is among the first `k` hits.
    """
    top = hits[:k]
    found = sum(1 for want in wanted if any(want.matches(hit) for hit in top))
    return found / len(wanted) if wanted else 1.0


def evaluate(project_id: str, verbose: bool = False) -> tuple[dict[str, float], float]:
    """Ask every question in the three search modes.

    Args:
        project_id: The project built by `build_project`.
        verbose: True prints each question's hits and what was missed.

    Returns:
        (recall, seconds): mean recall@5 per mode name, and the median time
        of one hybrid search with graph expansion.
    """
    from db import session_scope
    from knowledge.search import search

    scores: dict[str, list[float]] = {name: [] for name, _ in MODES}
    timings: list[float] = []
    with session_scope() as session:
        search(session, "warm up", project_id=project_id, limit=TOP_K)  # first-query costs
        for question, wanted in QUESTIONS:
            line = []
            for name, options in MODES:
                started = time.perf_counter()
                answer = search(session, question, project_id=project_id, limit=TOP_K, **options)
                if name == MODES[-1][0]:
                    timings.append(time.perf_counter() - started)
                score = recall_at_k(answer["hits"], wanted)
                scores[name].append(score)
                line.append(f"{name} {score:.2f}")
                if verbose and name == MODES[-1][0]:
                    print(f"\n  Q: {question}")
                    for hit in answer["hits"]:
                        mark = "+" if any(w.matches(hit) for w in wanted) else " "
                        print(f"   {mark} {hit['score']:.3f} {hit['via']:8s} {hit['title']}")
                    for want in wanted:
                        if not any(want.matches(hit) for hit in answer["hits"][:TOP_K]):
                            print(f"     missed: {want.label()}")
            if verbose:
                print("     " + ", ".join(line))
    means = {name: statistics.fmean(values) for name, values in scores.items()}
    return means, statistics.median(timings)


def show_chunks(project_id: str) -> None:
    """Print the title and meta of every chunk a project search can see."""
    from sqlmodel import select

    from db import session_scope
    from index.models import KnowledgeChunk

    with session_scope() as session:
        chunks = session.exec(
            select(KnowledgeChunk)
            .where(KnowledgeChunk.project_id == project_id)
            .order_by(KnowledgeChunk.source_kind, KnowledgeChunk.title)
        )
        for chunk in chunks:
            meta = {k: v for k, v in (chunk.meta or {}).items() if k != "bbox_pt" and v}
            print(f"  [{chunk.source_kind}] {chunk.title} {meta}")


async def run_provider(provider: str, verbose: bool, chunks: bool) -> dict | None:
    """Build the project with one embedding provider and evaluate it.

    Args:
        provider: "hash" or "local".
        verbose: Print each question's hits.
        chunks: Print what was indexed.

    Returns:
        {"provider", "model", "chunks", "index_s", "search_s", "recall"},
        or None when the provider could not be used (its model did not load).
    """
    from knowledge.embeddings import embed, embedding_status, set_embedding_provider

    set_embedding_provider(provider)
    started = time.perf_counter()
    embed(["warm up"])  # loads the model, so indexing below is timed without it
    load_s = time.perf_counter() - started
    status = embedding_status()
    if status.provider != provider:
        print(f"\n{provider}: skipped, {status.reason or 'the provider could not be used'}.")
        return None
    project_id = await build_project(f"Knowledge evaluation ({provider})")
    count, index_s = reindex_from_nothing(project_id)
    if chunks:
        show_chunks(project_id)
    recall, search_s = evaluate(project_id, verbose)
    if embedding_status().provider != provider:
        print(f"\n{provider}: skipped, it stopped working part way ({embedding_status().reason}).")
        return None
    return {
        "provider": provider,
        "model": status.model,
        "load_s": load_s,
        "chunks": count,
        "index_s": index_s,
        "search_s": search_s,
        "recall": recall,
    }


async def main() -> int:
    """Run the evaluation and print the table; return 0, or 1 if nothing ran."""
    parser = argparse.ArgumentParser(description="Recall@5 of the knowledge search on set A.")
    parser.add_argument(
        "--providers", default="hash,local", help="embedding providers to compare, comma separated"
    )
    parser.add_argument(
        "--database-url", default=None, help="run on this database instead of a temporary SQLite"
    )
    parser.add_argument("--verbose", action="store_true", help="print the hits of every question")
    parser.add_argument("--show-chunks", action="store_true", help="list what was indexed")
    args = parser.parse_args()

    work = Path(tempfile.mkdtemp(prefix="drc-knowledge-eval-"))
    _prepare_environment(work, args.database_url)

    from db import get_engine, init_db

    init_db()
    database = get_engine().dialect.name
    print(
        f"Knowledge retrieval on {SET}: {len(QUESTIONS)} questions, recall@{TOP_K}, "
        f"database {database}; work folder {work}"
    )
    results = []
    for provider in [p.strip() for p in args.providers.split(",") if p.strip()]:
        result = await run_provider(provider, args.verbose, args.show_chunks)
        if result is not None:
            results.append(result)
    if not results:
        print("No provider could be evaluated.")
        return 1

    names = [name for name, _ in MODES]
    print(f"\n=== Recall@{TOP_K} (mean over {len(QUESTIONS)} questions) ===")
    print("  " + "provider".ljust(10) + "".join(n.rjust(16) for n in names))
    for r in results:
        print(
            "  "
            + r["provider"].ljust(10)
            + "".join(f"{r['recall'][n]:.2f}".rjust(16) for n in names)
        )
    print("\n=== Time ===")
    for r in results:
        print(
            f"  {r['provider']:10s} index {r['chunks']} chunks in {r['index_s']:.2f} s; "
            f"one search (hybrid + graph) {r['search_s'] * 1000:.0f} ms; "
            f"model {r['model']} ready in {r['load_s']:.1f} s"
        )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
