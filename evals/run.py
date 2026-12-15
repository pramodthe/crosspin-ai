"""Evaluation harness: run the agents on a sample set and score them (R23.1 to R23.3).

Run from `apps/api`:

    uv run python ../../evals/run.py --set set-a

Steps, in a fresh temporary database and file store:

1. Create a project and ingest the set's revision A PDFs with the reader.
2. Add the set's practice checklist as a company document (when it has one)
   and confirm every proposed rule, as a user would before a review.
3. Run a review with the architecture agent and the company assistant.
4. Register and ingest the revision B PDFs, then run the cross-discipline check.
5. Score every finding against `samples/<set>/answer-key.yaml` and print
   found, missed, false alarms and time, per agent, per rule and per served model.

Offline by default (no model key): judged rules are reported as not
completed. `--online` keeps `LLM_API_KEY` from the environment.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
API_DIR = REPO / "apps" / "api"


def _prepare_environment(work: Path, online: bool) -> None:
    # Settings are read once, so the environment is set before any app import.
    os.environ["DATABASE_URL"] = f"sqlite:///{work / 'eval.db'}"
    os.environ["STORAGE_DIR"] = str(work / "files")
    if not online:
        os.environ["LLM_API_KEY"] = ""
    for path in (str(API_DIR), str(Path(__file__).resolve().parent)):
        if path not in sys.path:
            sys.path.insert(0, path)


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
                session.flush()
                revision_ids.append(rev.id)
        build_project_links(session, project_id)
    return revision_ids


async def _company(project_id: str, checklist: Path) -> int:
    from sqlmodel import select

    import storage
    from company.rules_from_docs import ingest_company_document
    from db import session_scope
    from index.models import Rule

    data = checklist.read_bytes()
    blob = storage.save_bytes(data, checklist.name)
    await ingest_company_document(project_id, blob, checklist.name, data)
    with session_scope() as session:
        rules = list(session.exec(select(Rule).where(Rule.source_document_id.is_not(None))))
        for rule in rules:
            rule.confirmed = True  # the user confirms proposed rules before a review (R16.4)
            session.add(rule)
        return len(rules)


def _print_table(title: str, rows: dict, columns: list[str]) -> None:
    print(f"\n{title}")
    width = max([len(k) for k in rows] + [10])
    print("  " + "".ljust(width) + "".join(c.rjust(16) for c in columns))
    for key in sorted(rows):
        print(
            "  " + key.ljust(width) + "".join(str(rows[key].get(c, 0)).rjust(16) for c in columns)
        )


async def main() -> int:
    """Run the evaluation and print the results; return 0, or 1 if a step failed."""
    parser = argparse.ArgumentParser(description="Score the agents on a sample set.")
    parser.add_argument("--set", default="set-a", help="sample set folder in samples/, e.g. set-a")
    parser.add_argument(
        "--online", action="store_true", help="use LLM_API_KEY from the environment"
    )
    args = parser.parse_args()

    work = Path(tempfile.mkdtemp(prefix="drc-eval-"))
    _prepare_environment(work, args.online)

    from score import breakdowns, load_answer_key, score
    from sqlmodel import select

    from agents.events import EventSink
    from agents.review import run_review
    from checks.cross_discipline import run_cross_discipline_check
    from config import get_settings
    from db import init_db, session_scope
    from index.models import Project, SheetRevision
    from rules.seed import seed_project_rules

    set_dir = get_settings().samples_dir / args.set
    key_path = set_dir / "answer-key.yaml"
    if not key_path.is_file():
        print(f"No answer key at {key_path}")
        return 1
    rev_a = sorted(set_dir.glob("*-rev-a-*.pdf"))
    rev_b = sorted(set_dir.glob("*-rev-b-*.pdf"))
    checklists = sorted(set_dir.glob("*checklist*.md"))
    mode = "online" if get_settings().llm_enabled else "offline (no model key)"
    print(f"Evaluating {args.set} in {mode}; work folder {work}")

    init_db()
    with session_scope() as session:
        project = Project(name=f"Evaluation {args.set}")
        session.add(project)
        session.flush()
        seed_project_rules(session, project.id)
        project_id = project.id

    t0 = time.monotonic()
    revs = _ingest(project_id, rev_a)
    t_ingest = time.monotonic() - t0
    with session_scope() as session:
        statuses = [session.get(SheetRevision, r).status for r in revs]
    print(
        f"Ingested {len(rev_a)} files, {len(revs)} sheets "
        f"({statuses.count('ready')} ready) in {t_ingest:.1f} s"
    )

    confirmed = 0
    if checklists:
        confirmed = await _company(project_id, checklists[0])
        print(f"Company document {checklists[0].name}: {confirmed} rules proposed and confirmed")

    t1 = time.monotonic()
    agents = ["architecture"] + (["company-assistant"] if checklists else [])
    outcome = await run_review(project_id, agents, None, EventSink())
    t_review = time.monotonic() - t1
    first = outcome.report.get("first_finding_s")
    print(f"Review: {len(outcome.findings)} findings in {t_review:.2f} s (first after {first} s)")
    print(f"  {outcome.report['scope_statement']}")

    t_cross = 0.0
    if rev_b:
        t2 = time.monotonic()
        new_revs = _ingest(project_id, rev_b)
        with session_scope() as session:
            result = run_cross_discipline_check(session, project_id, new_revs, "eval")
        t_cross = time.monotonic() - t2
        print(f"Revision B: {len(new_revs)} sheets; cross-discipline check in {t_cross:.2f} s")
        print(f"  {result['message']}")

    with session_scope() as session:
        answer_key = load_answer_key(key_path)
        result = score(session, project_id, answer_key)
        tables = breakdowns(session, project_id, result)
        ready = len(
            session.exec(select(SheetRevision).where(SheetRevision.status == "ready")).all()
        )

    total = time.monotonic() - t0
    print("\n=== Result ===")
    print(f"Found:        {len(result.found)} of {len(answer_key)}")
    for item_id, titles in result.found.items():
        print(
            f"  + {item_id}: {titles[0]}"
            + (f" (+{len(titles) - 1} more)" if len(titles) > 1 else "")
        )
    print(f"Missed:       {len(result.missed)}")
    for item in result.missed:
        where = item.get("sheet") or item.get("affected", {}).get("sheet")
        print(f"  - {item['id']} {item['kind']} {where} {item.get('element') or ''}")
    print(f"False alarms: {len(result.false_alarms)}")
    for f in result.false_alarms:
        print(f"  ! [{f.agent}] {f.title}")
    print(f"Low confidence (hidden by default, not scored): {len(result.low_confidence)}")
    print(
        f"Time:         ingest {t_ingest:.1f} s, review {t_review:.2f} s, "
        f"revision B {t_cross:.1f} s, total {total:.1f} s"
    )
    print(f"Sheets ready: {ready}")
    cols = ["findings", "matched", "false_alarms", "low_confidence"]
    _print_table("Per agent", tables["agents"], cols)
    _print_table("Per rule", tables["rules"], cols)
    models = tables["models"] or {"(no model requests: offline)": 0}
    _print_table(
        "Per served model (requests)", {k: {"requests": v} for k, v in models.items()}, ["requests"]
    )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
