"""Processing a company document: the status lifecycle, re-runs, failures, restarts, the worker."""

import asyncio

from sqlmodel import Session, select

from company import pipeline
from company.pipeline import (
    MISSING_FILE,
    RESTART_MESSAGE,
    create_document,
    ingest_project_document,
    process_document,
    recover_interrupted,
)
from company.worker import DocumentWorker
from index.models import (
    CompanyDocument,
    CompanyEntity,
    KnowledgeChunk,
    Project,
    Rule,
    RuleList,
    Workspace,
)
from tests import g_support
from tests import company_support
from tests.company_support import demo_file

engine = g_support.engine  # the shared temp-database fixture


def _document(engine, name: str, kind: str | None = None, blob: str | None = None) -> tuple:
    with Session(engine) as s:
        workspace = Workspace(name="Sample Design Studio")
        s.add(workspace)
        s.flush()
        doc = create_document(
            s,
            workspace_id=workspace.id,
            project_id=None,
            blob_url=blob or f"local://missing/{name}",
            file_name=name,
            kind=kind,
            uploaded_by=None,
        )
        s.commit()
        return workspace.id, doc.id


def _doc(engine, document_id: str) -> CompanyDocument:
    with Session(engine) as s:
        return s.get(CompanyDocument, document_id)


async def test_a_document_goes_from_queued_through_its_steps_to_ready(engine, monkeypatch):
    workspace_id, document_id = _document(engine, "office-qa-checklist.md")
    assert _doc(engine, document_id).status == "queued"
    seen = []
    original = pipeline._set

    def record(doc, session, status, progress):
        seen.append((status, progress.get("step"), progress.get("pass")))
        original(doc, session, status, progress)

    monkeypatch.setattr(pipeline, "_set", record)
    assert await process_document(document_id, data=demo_file("office-qa-checklist.md"), ai=False)
    assert seen == [
        ("reading", "reading", None),
        ("reading", "indexing", None),
        ("extracting", "extracting", "structural"),
        ("extracting", "extracting", "rules"),
        ("ready", "done", None),
    ]
    doc = _doc(engine, document_id)
    assert (doc.status, doc.kind, doc.page_count, doc.error) == ("ready", "standard", 1, None)
    assert doc.processed_at is not None
    assert doc.extraction["mode"] == "structural" and doc.extraction["truncated"] is False
    assert doc.extraction["entities"] >= 20 and doc.extraction["relations"] >= 20
    assert doc.extraction["rules_proposed"] == 10 and doc.extraction["rules_method"] == "offline"
    with Session(engine) as s:
        rule_list = s.exec(select(RuleList).where(RuleList.key == f"company-{document_id}")).one()
        # A company list: no project, the workspace's; its rules wait for confirmation.
        assert (rule_list.project_id, rule_list.workspace_id) == (None, workspace_id)
        rules = s.exec(select(Rule).where(Rule.rule_list_id == rule_list.id)).all()
        assert len(rules) == 10 and not any(r.confirmed or r.project_id for r in rules)
        chunks = s.exec(select(KnowledgeChunk).where(KnowledgeChunk.source_id == document_id))
        chunks = chunks.all()
        assert chunks and all(c.project_id is None for c in chunks)
        assert {c.workspace_id for c in chunks} == {workspace_id}


async def test_a_spreadsheet_is_indexed_row_by_row(engine):
    _workspace_id, document_id = _document(engine, "windows.xlsx")
    assert await process_document(document_id, data=company_support.xlsx_bytes())
    with Session(engine) as s:
        chunks = s.exec(select(KnowledgeChunk).where(KnowledgeChunk.source_id == document_id)).all()
    doc = _doc(engine, document_id)
    assert doc.kind == "spreadsheet" and doc.row_count >= 1
    rows = [c for c in chunks if c.meta.get("kind") == "row"]
    assert len(rows) == doc.row_count
    assert all(c.meta["document_kind"] == "spreadsheet" for c in rows)
    assert doc.extraction.get("rules_proposed") is None  # only standards give rules


async def test_failures_are_stored_in_plain_words(engine):
    _ws, missing = _document(engine, "qa.md")
    assert not await process_document(missing)
    doc = _doc(engine, missing)
    assert (doc.status, doc.error, doc.progress) == ("failed", MISSING_FILE, {"step": "failed"})
    _ws, broken = _document(engine, "broken.xlsx")
    assert not await process_document(broken, data=b"not a workbook")
    assert _doc(engine, broken).error == "the Excel file could not be opened"


async def test_a_rerun_keeps_what_people_decided(engine):
    workspace_id, document_id = _document(engine, "office-qa-checklist.md")
    data = demo_file("office-qa-checklist.md")
    await process_document(document_id, data=data, ai=False)
    with Session(engine) as s:
        entities = {
            e.name: e
            for e in s.exec(select(CompanyEntity).where(CompanyEntity.workspace_id == workspace_id))
        }
        entities["Window"].status = "confirmed"
        entities["Stair"].status = "rejected"
        rule = s.exec(select(Rule).where(Rule.source_document_id == document_id)).first()
        rule.confirmed = True
        s.add_all([entities["Window"], entities["Stair"], rule])
        s.commit()
        before = len(entities)
    await process_document(document_id, data=data, ai=False)
    with Session(engine) as s:
        after = {
            e.name: e
            for e in s.exec(select(CompanyEntity).where(CompanyEntity.workspace_id == workspace_id))
        }
        assert len(after) == before  # nothing doubled
        assert after["Window"].status == "confirmed" and after["Stair"].status == "rejected"
        assert after["Window"].mention_count > 0  # backed again by the re-run
        rules = s.exec(select(Rule).where(Rule.source_document_id == document_id)).all()
        assert len(rules) == 10 and len({r.source_quote for r in rules}) == 10
        assert sum(r.confirmed for r in rules) == 1


def test_a_restart_fails_interrupted_documents_and_requeues_waiting_ones(engine):
    with Session(engine) as s:
        workspace = Workspace(name="W")
        s.add(workspace)
        s.flush()
        docs = {
            status: CompanyDocument(
                workspace_id=workspace.id,
                blob_url="local://x/a.md",
                file_name=f"{status}.md",
                status=status,
            )  # fmt: skip
            for status in ("queued", "reading", "extracting", "ready", "failed")
        }
        s.add_all(docs.values())
        s.commit()
        ids = {status: doc.id for status, doc in docs.items()}
    assert recover_interrupted() == [ids["queued"]]
    for status in ("reading", "extracting"):
        doc = _doc(engine, ids[status])
        assert (doc.status, doc.error) == ("failed", RESTART_MESSAGE)
    assert _doc(engine, ids["ready"]).status == "ready"


async def test_the_worker_processes_at_most_two_at_a_time(engine, monkeypatch):
    with Session(engine) as s:
        workspace = Workspace(name="W")
        s.add(workspace)
        s.flush()
        waiting = CompanyDocument(workspace_id=workspace.id, blob_url="local://x/w.md",
                                  file_name="w.md", status="queued")  # fmt: skip
        s.add(waiting)
        s.commit()
        waiting_id = waiting.id
    running, most, done = 0, 0, []

    async def fake(document_id, **_kwargs):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.02)
        running -= 1
        done.append(document_id)
        return True

    monkeypatch.setattr("company.worker.process_document", fake)
    worker = DocumentWorker()
    assert not worker.enqueue("early")  # not running yet: picked up at the next start
    await worker.start()  # re-queues the document left waiting
    for n in range(5):
        assert worker.enqueue(f"d{n}")
    assert not worker.enqueue("d0")  # already waiting
    await worker.drain()
    await worker.stop()
    assert most == 2
    assert sorted(done) == sorted([waiting_id, "d0", "d1", "d2", "d3", "d4"])
    assert not worker.running


async def test_a_project_upload_runs_the_same_pipeline_and_answers_with_its_rules(engine):
    with Session(engine) as s:
        workspace = Workspace(name="W")
        s.add(workspace)
        s.flush()
        project = Project(name="House", workspace_id=workspace.id)
        s.add(project)
        s.commit()
        project_id, workspace_id = project.id, workspace.id
    data = demo_file("office-qa-checklist.md")
    out = await ingest_project_document(project_id, "local://x/qa.md", "qa.md", data)
    document = out["company_document"]
    assert (document["project_id"], document["workspace_id"]) == (project_id, workspace_id)
    assert document["status"] == "ready" and document["entity_count"] > 0
    assert len(out["rule_list"]["rules"]) == 10 and out["discarded"] == 0
    with Session(engine) as s:
        rule = s.exec(select(Rule).where(Rule.source_document_id == document["id"])).first()
        assert (rule.project_id, rule.workspace_id) == (project_id, workspace_id)
