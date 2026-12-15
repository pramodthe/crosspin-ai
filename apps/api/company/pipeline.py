"""Process one company document: read, index, extract the graph, propose rules, ready.

`docs/company-knowledge.md` section 3 and `docs/company-knowledge-v2.md`
section 3. The steps, and the status the library shows while each runs:

    reading      read the file (`company.readers`), store its pages and tables,
                 guess its kind from the contents when none was given, and,
                 for requirements, index its passages (`knowledge.indexing`)
    extracting   requirements: the structural pass (`company.structural`,
                 always); then the AI pass (`company.extract_ai`) when a
                 model is available; then, for "requirements" and
                 "standard", rule proposal (`company.rules_from_docs`)
                 past reviews (`company.groups`): read the comments (markups,
                 letter items or register rows), group them into recurring
                 problems with the model or offline, give each its
                 suggested check, and index the comments (`company.learning`)
    ready        counts filled in, `processed_at` set
    failed       `error` says why in plain words; "Try again" re-queues it

A re-run first takes the document's earlier evidence out of the graph,
keeping what people confirmed or rejected, and replaces its unconfirmed rules.

`process_document()` is what the worker (`company.worker`) runs; every
database step runs in a thread with its own short session, so model requests
never hold a connection. `process_document_now()` runs the offline steps
inside the caller's session (the demo pack). `ingest_project_document()` is
the in-request path of the older project upload. Document text is never
logged (R21.6); log lines carry ids, counts and step names only.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from sqlmodel import Session, col, func, select

import storage
from company import extract_ai, patterns_ai
from company.groups import PAST_REVIEWS, document_group, proposes_rules
from company.ingest import UnsupportedDocument
from company.learning import (
    apply_learning,
    clear_requirement_traces,
    learn_now,
    read_review_comments,
    remove_document_comments,
    store_comments,
)
from company.merge import GraphWriter, Proposals, clear_document_graph, workspace_lock
from company.patterns import known_patterns
from company.readers import ReadResult, guess_kind, read_document
from company.rules_from_docs import (
    propose_offline,
    propose_rules,
    store_rules,
    verify_quotes,
)
from company.structural import structural_proposals
from db import session_scope
from index.models import (
    COMPANY_DOCUMENT_KINDS,
    CompanyDocument,
    EntityMention,
    Project,
    RuleList,
    utcnow,
)
from knowledge.indexing import delete_company_document_chunks, index_company_document
from rules.compiler import compile_offline, compile_rule

log = logging.getLogger("drc.company.pipeline")


WORKING = ("reading", "extracting")
RESTART_MESSAGE = "Processing stopped when the server restarted. Try again."
MISSING_FILE = "The uploaded file was not found; upload it again."


def create_document(
    session: Session,
    *,
    workspace_id: str | None,
    project_id: str | None,
    blob_url: str,
    file_name: str,
    kind: str | None,
    uploaded_by: str | None,
) -> CompanyDocument:
    """Add a document record, queued; the caller commits and queues it.

    Args:
        session: Open database session.
        workspace_id: The company it belongs to.
        project_id: The project of a project-only upload; None for the company.
        blob_url: Where the file is stored (from `POST /uploads`).
        file_name: The original name, e.g. "preferred-windows.xlsx".
        kind: One of `COMPANY_DOCUMENT_KINDS`; None guesses it from the name
            now and from the text once read.
        uploaded_by: The uploader's account id, if known.

    Returns:
        The new document, flushed, status "queued".
    """
    doc = CompanyDocument(
        workspace_id=workspace_id,
        project_id=project_id,
        blob_url=blob_url,
        file_name=file_name,
        kind=kind if kind in COMPANY_DOCUMENT_KINDS else guess_kind(file_name),
        status="queued",
        progress={"step": "queued"},
        uploaded_by=uploaded_by,
        extraction={"kind_given": kind in COMPANY_DOCUMENT_KINDS},
    )
    session.add(doc)
    session.flush()
    return doc


# ---------------------------------------------------------------------------
# Steps, each inside one session
# ---------------------------------------------------------------------------


def _set(doc: CompanyDocument, session: Session, status: str, progress: dict) -> None:
    doc.status = status
    doc.progress = progress
    session.add(doc)
    session.flush()


def _begin(session: Session, doc: CompanyDocument) -> dict:
    doc.error = None
    _set(doc, session, "reading", {"step": "reading"})
    return {"blob_url": doc.blob_url, "file_name": doc.file_name}


def _store_reading(session: Session, doc: CompanyDocument, result: ReadResult) -> None:
    doc.text_pages = result.pages
    doc.tables = result.tables
    doc.page_count = result.page_count
    doc.row_count = result.row_count
    given = bool((doc.extraction or {}).get("kind_given"))
    if not given:
        doc.kind = guess_kind(
            doc.file_name, result.pages, tables=result.tables, markup_count=result.markup_count
        )
    doc.extraction = {
        "kind_given": given,
        "truncated": result.truncated,
        "notes": list(result.notes),
    }
    _set(doc, session, "reading", {"step": "indexing"})
    if document_group(doc.kind, doc.tables) == PAST_REVIEWS:
        delete_company_document_chunks(session, doc.id)  # its comments are indexed instead
    else:
        index_company_document(session, doc.id)  # logs and swallows its own failures


def _structural(session: Session, doc: CompanyDocument) -> int:
    _set(doc, session, "extracting", {"step": "extracting", "pass": "structural"})
    remove_document_comments(session, doc)  # in case it was a past review before
    if not doc.workspace_id:
        return 0  # a project in no workspace has no company graph
    with workspace_lock(doc.workspace_id):
        clear_document_graph(session, doc.id, keep_rejected=True)
        writer = GraphWriter(session, doc.workspace_id, doc.id, origin="structural")
        writer.write(
            structural_proposals(doc.file_name, doc.kind, doc.text_pages or [], doc.tables)
        )
        writer.finish()
    return len(writer.entities_touched)


def _merge_ai(
    session: Session, doc: CompanyDocument, proposals: Proposals, done: int, total: int
) -> None:
    if doc.workspace_id and (proposals.entities or proposals.relations):
        with workspace_lock(doc.workspace_id):
            writer = GraphWriter(session, doc.workspace_id, doc.id, origin="ai")
            writer.write(proposals)
            writer.finish()
    _set(doc, session, "extracting", {"step": "extracting", "pass": "ai", "done": done,
                                      "total": total})  # fmt: skip


def _store_rules(
    session: Session, doc: CompanyDocument, verified: list, compiled: list, discarded: int,
    method: str,
) -> None:  # fmt: skip
    _rule_list, added = store_rules(session, doc, verified, compiled)
    doc.extraction = {
        **(doc.extraction or {}),
        "rules_proposed": added,
        "rules_discarded": discarded,
        "rules_method": method,
    }
    session.add(doc)
    session.flush()


def _finish(session: Session, doc: CompanyDocument, info: dict) -> None:
    entities = session.exec(
        select(func.count(func.distinct(EntityMention.entity_id))).where(
            EntityMention.document_id == doc.id
        )
    ).one()
    relations = session.exec(
        select(func.count(func.distinct(EntityMention.relation_id))).where(
            EntityMention.document_id == doc.id, col(EntityMention.relation_id).is_not(None)
        )
    ).one()
    extraction = {**(doc.extraction or {}), **info}
    extraction["truncated"] = bool(extraction.get("truncated") or info.get("ai_truncated"))
    extraction["entities"] = int(entities or 0)
    extraction["relations"] = int(relations or 0)
    doc.extraction = extraction
    doc.processed_at = utcnow()
    doc.error = None
    _set(doc, session, "ready", {"step": "done"})


def _fail(session: Session, doc: CompanyDocument, message: str) -> None:
    doc.error = message
    _set(doc, session, "failed", {"step": "failed"})


def _with_doc[T](document_id: str, step: Callable[..., T], *args: Any) -> T | None:
    # Run one step on the stored document in a short session of its own.
    with session_scope() as session:
        doc = session.get(CompanyDocument, document_id)
        if doc is None:
            return None  # deleted while it waited
        return step(session, doc, *args)


async def _step[T](document_id: str, step: Callable[..., T], *args: Any) -> T | None:
    return await asyncio.to_thread(_with_doc, document_id, step, *args)


# ---------------------------------------------------------------------------
# The whole pipeline
# ---------------------------------------------------------------------------


async def process_document(
    document_id: str,
    *,
    data: bytes | None = None,
    reading: ReadResult | None = None,
    ai: bool | None = None,
) -> bool:
    """Process one stored document from start to ready (or failed). Never raises.

    Args:
        document_id: The company document.
        data: Its bytes when the caller has them; read from storage otherwise.
        reading: Its text when the caller has already read it.
        ai: Run the AI pass; None runs it when a model is available.

    Returns:
        True when the document ended ready; False when it failed or was
        deleted while it waited.
    """
    try:
        begun = await _step(document_id, _begin)
        if begun is None:
            return False
        if reading is None:
            if data is None:
                data = await asyncio.to_thread(storage.read_bytes, begun["blob_url"])
            reading = await asyncio.to_thread(read_document, data, begun["file_name"])
        await _step(document_id, _store_reading, reading)
        snapshot = await _step(document_id, _snapshot)
        if snapshot is None:
            return False
        if snapshot["group"] == PAST_REVIEWS:
            use_ai = patterns_ai.ai_available() if ai is None else ai
            info = await _learn(document_id, snapshot, data, use_ai)
        else:
            await _step(document_id, _structural)
            info = {"mode": "structural"}
            if (extract_ai.ai_available() if ai is None else ai) and snapshot["workspace_id"]:
                info.update(await _ai_pass(document_id, snapshot))
            if proposes_rules(snapshot["kind"]):
                await _rules(document_id, snapshot)
        await _step(document_id, _finish, info)
        log.info("company document ready id=%s mode=%s", document_id, info["mode"])
        return True
    except Exception as exc:  # noqa: BLE001 - the failure is stored for the person to see
        message = _message(exc)
        log.warning("company document failed id=%s error=%s", document_id, type(exc).__name__)
        log.debug("company document failure detail id=%s", document_id, exc_info=True)
        try:
            await _step(document_id, _fail, message)
        except Exception:  # noqa: BLE001 - nothing more to do; it stays in its last state
            log.exception("could not record a failed company document id=%s", document_id)
        return False


def _snapshot(_session: Session, doc: CompanyDocument) -> dict:
    return {
        "file_name": doc.file_name,
        "blob_url": doc.blob_url,
        "kind": doc.kind,
        "group": document_group(doc.kind, doc.tables),
        "workspace_id": doc.workspace_id,
        "pages": doc.text_pages or [],
        "tables": doc.tables or [],
    }


# ---------------------------------------------------------------------------
# Past reviews
# ---------------------------------------------------------------------------

_grouping_locks: dict[str, asyncio.Lock] = {}


def _grouping_lock(workspace_id: str) -> asyncio.Lock:
    # One document of a workspace is grouped at a time (in this process), so
    # the model always sees the patterns the one before it made.
    lock = _grouping_locks.get(workspace_id)
    if lock is None:
        lock = _grouping_locks[workspace_id] = asyncio.Lock()
    return lock


def _store_drafts(session: Session, doc: CompanyDocument, drafts: list) -> tuple[list, list]:
    _set(doc, session, "extracting", {"step": "extracting", "pass": "grouping",
                                      "comments": len(drafts)})  # fmt: skip
    return store_comments(session, doc, drafts)


def _known(session: Session, doc: CompanyDocument) -> list:
    return known_patterns(session, doc.workspace_id or "")


def _apply(
    session: Session, doc: CompanyDocument, comments: list, old: list, groups: list | None
) -> dict:
    # Write first, then take the workspace lock, as every other step does: a
    # step holding the lock then always holds the database's write lock too,
    # so two documents never wait on each other (SQLite has one writer).
    _set(doc, session, "extracting", {"step": "extracting", "pass": "patterns",
                                      "comments": len(comments)})  # fmt: skip
    return apply_learning(session, doc, comments, old, groups)


def _clear_requirements(session: Session, doc: CompanyDocument) -> None:
    _set(doc, session, "extracting", {"step": "extracting", "pass": "comments"})
    clear_requirement_traces(session, doc)


async def _learn(document_id: str, snapshot: dict, data: bytes | None, ai: bool) -> dict:
    await _step(document_id, _clear_requirements)
    if not snapshot["workspace_id"]:
        return {"mode": "grouped", "comments": 0, "note": "No workspace: nothing was learned."}
    if data is None and snapshot["file_name"].lower().endswith(".pdf"):
        data = await asyncio.to_thread(storage.read_bytes, snapshot["blob_url"])
    drafts, reader = await asyncio.to_thread(
        read_review_comments, data, snapshot["file_name"], snapshot["pages"], snapshot["tables"]
    )
    stored = await _step(document_id, _store_drafts, drafts)
    if stored is None:
        return {"mode": "grouped"}
    comments, old = stored
    info: dict = {"mode": "grouped", "reader": reader}
    async with _grouping_lock(snapshot["workspace_id"]):
        groups = None
        if ai and comments:
            known = await _step(document_id, _known) or []
            result = await patterns_ai.group_with_model(document_id, comments, known)
            groups = result.groups
            info["ai_batches"] = {"done": result.batches_done, "total": result.batches_total}
            info["ai_failed"] = result.failed
            info["ai_left_out"] = result.left_out
            if result.batches_done:
                info["mode"] = "ai"
                info["model"] = result.model
        counts = await _step(document_id, _apply, comments, old, groups)
    info.update(counts or {})
    return info


async def _ai_pass(document_id: str, snapshot: dict) -> dict:
    async def stored(done: int, total: int, proposals: Proposals) -> None:
        await _step(document_id, _merge_ai, proposals, done, total)

    total = min(len(extract_ai.batches(snapshot["pages"])), extract_ai.MAX_BATCHES)
    await _step(document_id, _merge_ai, Proposals(), 0, total)
    result = await extract_ai.extract(
        document_id, snapshot["file_name"], snapshot["kind"], snapshot["pages"], on_batch=stored
    )
    info: dict = {
        "ai_batches": {"done": result.batches_done, "total": result.batches_total},
        "ai_dropped": result.dropped,
        "ai_failed": result.failed,
        "ai_truncated": result.truncated,
    }
    if result.batches_done:
        info["mode"] = "ai"
        info["model"] = result.model
    return info


async def _rules(document_id: str, snapshot: dict) -> None:
    await _step(document_id, _set_progress, {"step": "extracting", "pass": "rules"})
    pages = snapshot["pages"]
    proposed, method = await propose_rules(pages, snapshot["file_name"])
    verified, discarded = verify_quotes(pages, proposed)
    compiled = [await compile_rule(v.text) for v in verified]
    await _step(document_id, _store_rules, verified, compiled, discarded, method)


def _set_progress(session: Session, doc: CompanyDocument, progress: dict) -> None:
    _set(doc, session, doc.status, progress)


def _message(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return MISSING_FILE
    if isinstance(exc, UnsupportedDocument):
        return str(exc)
    return f"Processing failed ({type(exc).__name__}). Try again."


def process_document_now(session: Session, doc: CompanyDocument, data: bytes) -> None:
    """Process a document inside the caller's session, offline: no model is asked.

    Requirements: read, index, structural pass and (for "requirements" and
    "standard") offline rule proposal. Past reviews: read, comments read and
    grouped offline into patterns with their checks, comments indexed. Then
    ready. Used for the demo pack, so a new guest workspace opens with its
    requirements' checks and what past reviewers flag; the caller commits.

    Args:
        session: Open database session (flushed, not committed).
        doc: The document, already added.
        data: Its bytes.

    Raises:
        UnsupportedDocument: If the file cannot be read.
    """
    _begin(session, doc)
    _store_reading(session, doc, read_document(data, doc.file_name, thumbnails=False))
    if document_group(doc.kind, doc.tables) == PAST_REVIEWS:
        _finish(session, doc, {"mode": "grouped", **learn_now(session, doc, data)})
        return
    _structural(session, doc)
    if proposes_rules(doc.kind):
        pages = doc.text_pages or []
        verified, discarded = verify_quotes(pages, propose_offline(pages))
        compiled = [compile_offline(v.text) for v in verified]
        _store_rules(session, doc, verified, compiled, discarded, "offline")
    _finish(session, doc, {"mode": "structural"})


async def ingest_project_document(
    project_id: str,
    blob_url: str,
    file_name: str,
    data: bytes,
    *,
    kind: str = "standard",
    uploaded_by: str | None = None,
) -> dict:
    """Add a project-only document and run the whole pipeline before answering.

    See `company.rules_from_docs.ingest_company_document`, which calls this.

    Raises:
        UnsupportedDocument: If the file cannot be read; nothing is stored.
        LookupError: If the project does not exist.
    """
    from company.out import document_out
    from rules.out import rule_list_out

    reading = await asyncio.to_thread(read_document, data, file_name)
    with session_scope() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise LookupError("Project not found.")
        doc = create_document(
            session,
            workspace_id=project.workspace_id,
            project_id=project_id,
            blob_url=blob_url,
            file_name=file_name,
            kind=kind,
            uploaded_by=uploaded_by,
        )
        document_id = doc.id
    await process_document(document_id, data=data, reading=reading)
    with session_scope() as session:
        doc = session.get(CompanyDocument, document_id)
        rule_list = session.exec(
            select(RuleList).where(RuleList.key == f"company-{document_id}")
        ).first()
        return {
            "company_document": document_out(session, doc),  # type: ignore[arg-type]
            "rule_list": rule_list_out(session, rule_list) if rule_list else None,
            "discarded": int((doc.extraction or {}).get("rules_discarded", 0)),  # type: ignore[union-attr]
        }


def recover_interrupted() -> list[str]:
    """Fail documents left mid-way by a restart, and return the ones still queued.

    Called once at start-up, before the worker takes new work.

    Returns:
        Ids of documents waiting in the queue, oldest first, to queue again.
    """
    with session_scope() as session:
        stuck = session.exec(
            select(CompanyDocument).where(col(CompanyDocument.status).in_(WORKING))
        ).all()
        for doc in stuck:
            _fail(session, doc, RESTART_MESSAGE)
        if stuck:
            log.warning("company documents stopped by a restart count=%d", len(stuck))
        return list(
            session.exec(
                select(CompanyDocument.id)
                .where(CompanyDocument.status == "queued")
                .order_by(col(CompanyDocument.created_at))
            ).all()
        )
