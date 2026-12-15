"""Chunking and indexing: what becomes searchable, when, and that it never breaks its caller."""

from sqlmodel import Session, select

import knowledge.indexing as indexing
from agents.review import run_review
from index.copy import copy_project
from index.models import (
    Comment,
    CompanyDocument,
    Finding,
    KnowledgeChunk,
    Project,
    SheetRevision,
    Workspace,
)
from knowledge.embeddings import HASH_MODEL
from knowledge.indexing import (
    document_chunks,
    finding_chunk,
    index_company_document,
    index_finding,
    index_sheet_revision,
    rebuild_project,
    reindex_project,
    sheet_chunks,
)
from rules.findings_store import compute_fingerprint, evidence_item, store_finding
from tests import g_support
from tests.g_support import Builder, mini_set
from tests.test_knowledge_helpers import (  # noqa: F401  (api is a fixture)
    REV_B,
    add_checklist,
    add_document,
    api_fixture,
    chat,
    load_set_a,
    new_project,
    new_workspace,
    search_hits,
    stored_chunks,
)

engine = g_support.engine  # the shared temp-database fixture

CHECKLIST = """# Practice QA checklist (made-up)

Drawing checks before issue. This paragraph runs over
two lines of the file.

DRAWINGS
1. Every sheet shall show the drawing date in the title block.
2. General notes shall include a waterproofing note
   for all wet areas.
- Keep a copy of the issued set.
"""


def _by_title(drafts) -> dict:
    return {d.title: d for d in drafts}


# --- chunkers ---------------------------------------------------------------


def test_a_sheet_is_chunked_into_self_describing_pieces(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        revisions = [ids[k] for k in ("a101", "a201", "a501", "s101", "s501")]
        drafts = sheet_chunks(s, ids["project_id"], revisions)
    by = _by_title(drafts)
    assert all(d.source_kind == "element" and d.project_id == ids["project_id"] for d in drafts)

    # One chunk for a whole title block, naming what is not filled in.
    title = by["A-501 title block"]
    assert title.text == (
        "A-501 title block: sheet number A-501; sheet title SCHEDULES; revision A; scale NTS. "
        "Not filled in: date."
    )
    assert title.meta["type"] == "title_block" and title.meta["missing"] == ["date"]
    assert title.sheet_revision_id == ids["a501"]

    # A schedule row gives its column values and what it is linked to.
    row = by["A-501 window schedule, row W1"]
    assert row.text.startswith("A-501 window schedule, row W1: width 1200 mm, height 1500 mm.")
    assert "Tagged on A-101 and A-201." in row.text
    assert "Supported by lintel L1 on S-501" in row.text
    assert (row.meta["tag"], row.meta["type"], row.meta["kind"]) == ("W1", "schedule_row", "window")
    assert row.meta["sheet_number"] == "A-501" and len(row.meta["bbox_pt"]) == 4

    # A drawn tag says where it is and what it links to; a tag with no row says less.
    tag = by["A-101 window tag W2"]
    assert tag.text == (
        "A-101 window tag W2, near LIVING. Scheduled in the window schedule on A-501: "
        "width 900 mm, height 1200 mm. Dimensioned 1500 mm."
    )
    assert by["A-101 door tag D4"].text == "A-101 door tag D4, near LIVING."

    # Notes, references and the structural side.
    assert by["A-101 notes"].text.endswith("1. ALL DIMENSIONS IN MM. 2. CHECK ON SITE.")
    assert by["A-201 reference 5/A-301"].text == (
        "A-201 reference 5/A-301: detail 5 on sheet A-301."
    )
    assert "Supports window W1 (A-501)." in by["S-501 lintel schedule, row L1"].text

    # A mark printed inside a schedule table is the row, not a second chunk;
    # room labels, gridlines and dimensions get no chunk of their own.
    assert "A-501 window tag W5" not in by and "A-501 window schedule, row W5" in by
    assert {d.meta["type"] for d in drafts} == {
        "title_block",
        "note",
        "schedule_row",
        "reference",
        "tag",
    }
    assert len({d.key for d in drafts}) == len(drafts) == 20


def test_a_revision_that_is_not_current_or_not_ready_gives_no_chunks(engine):
    with Session(engine) as s:
        b = Builder(s, seed=False)
        old = b.sheet("A-101", "architectural", revision="A", current=False)
        new = b.sheet("A-101", "architectural", revision="B", minutes=5)
        b.el(old, "tag", [1, 1, 9, 9], tag="W1", tag_kind="window", text="W1")
        b.el(new, "tag", [1, 1, 9, 9], tag="W1", tag_kind="window", text="W1")
        s.commit()
        assert [d.sheet_revision_id for d in sheet_chunks(s, b.pid, [old, new])] == [new]
        rev = s.get(SheetRevision, new)
        rev.status = "failed"
        s.add(rev)
        s.commit()
        assert sheet_chunks(s, b.pid, [old, new]) == []
        assert sheet_chunks(s, "missing", [new]) == []


def test_a_company_document_is_chunked_by_passage_with_page_and_line():
    from company.ingest import extract_pages

    doc = CompanyDocument(
        id="doc1",
        project_id="p1",
        blob_url="local://x/qa.md",
        file_name="qa.md",
        text_pages=extract_pages(CHECKLIST.encode(), "qa.md"),
    )
    drafts = document_chunks(doc, workspace_id="w1")
    assert [d.title for d in drafts] == [
        "qa.md, line 2",
        "qa.md, line 5",
        "qa.md, line 6",
        "qa.md, line 8",
    ]
    paragraph, date, wet, keep = drafts
    # A paragraph keeps its lines together; the headings are not passages.
    assert paragraph.text == (
        "qa.md, line 2: Drawing checks before issue. This paragraph runs over two lines "
        "of the file."
    )
    assert (paragraph.meta["line"], paragraph.meta["line_end"]) == (2, 3)
    assert paragraph.meta["kind"] == "paragraph"
    assert paragraph.meta["heading"] == "Practice QA checklist (made-up)"
    # A numbered line is one passage, with the line that continues it.
    assert date.text == (
        "qa.md, line 5: 1. Every sheet shall show the drawing date in the title block."
    )
    assert wet.text.endswith(
        "2. General notes shall include a waterproofing note for all wet areas."
    )
    assert (wet.meta["page"], wet.meta["line"], wet.meta["line_end"]) == (1, 6, 7)
    assert (date.meta["kind"], date.meta["heading"]) == ("item", "DRAWINGS")
    assert keep.text == "qa.md, line 8: - Keep a copy of the issued set."
    assert all(
        (d.source_kind, d.source_id, d.project_id, d.workspace_id)
        == ("company_document", "doc1", "p1", "w1")
        for d in drafts
    )
    assert [d.part for d in drafts] == ["p1l2", "p1l5", "p1l6", "p1l8"]

    doc.text_pages = [{"page": 1, "lines": ["One."]}, {"page": 2, "lines": ["", "Two."]}]
    assert [d.title for d in document_chunks(doc)] == [
        "qa.md, page 1, line 1",
        "qa.md, page 2, line 2",
    ]
    doc.text_pages = []
    assert document_chunks(doc) == []


def test_an_issue_chunk_says_what_where_and_how_it_ended(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        res = store_finding(
            s,
            project_id=ids["project_id"],
            run_id=None,
            author_id="architecture",
            title="D4 has no schedule row",
            body="Tag D4 on A-101 has no row in a door schedule.",
            evidence=[evidence_item(ids["a101"], [900, 600, 930, 620], element_id=ids["d4"])],
            fingerprint=compute_fingerprint("arch-core.tag-has-schedule-row", ["tag:D4:A-101"], []),
            rule_key="arch-core.tag-has-schedule-row",
            recommendation="Add a row for D4 to the door schedule.",
        )
        finding = res.finding
        draft = finding_chunk(s, finding)
        assert draft.title == "Issue 1: D4 has no schedule row"
        assert draft.text == (
            "Issue 1 (open, Architecture agent) on A-101: D4 has no schedule row. "
            "Tag D4 on A-101 has no row in a door schedule. "
            "Next step: Add a row for D4 to the door schedule."
        )
        assert draft.meta["issue_number"] == 1 and draft.meta["status"] == "open"
        assert draft.meta["sheets"] == ["A-101"] and draft.meta["ending"] is None
        assert (draft.source_kind, draft.source_id) == ("issue", finding.id)
        assert draft.sheet_revision_id == ids["a101"]

        # Once dismissed, the chunk says who closed it and quotes the last comment.
        finding.status, finding.status_by = "dismissed", "Sam"
        s.add(finding)
        s.add(Comment(finding_id=finding.id, author_name="Sam", body='Intended: a "cavity" door.'))
        s.flush()
        ended = finding_chunk(s, finding)
        assert "Issue 1 (dismissed, Architecture agent)" in ended.text
        assert ended.text.endswith(
            "Dismissed by Sam. Last comment, by Sam: \"Intended: a 'cavity' door.\""
        )
        assert ended.meta["status"] == "dismissed" and ended.meta["ending"].startswith("Dismissed")

        # An open issue below 0.5 confidence is hidden by default, so it is not searchable.
        finding.status, finding.confidence = "open", 0.4
        assert finding_chunk(s, finding) is None


# --- writing: content hash, replacing, removing ------------------------------


def test_unchanged_text_is_not_embedded_again(engine, monkeypatch):
    embedded: list[int] = []
    real = indexing.embed_with_model

    def counting(texts, query=False):
        embedded.append(len(texts))
        return real(texts, query)

    monkeypatch.setattr(indexing, "embed_with_model", counting)
    with Session(engine) as s:
        ids = mini_set(s)
        assert rebuild_project(s, ids["project_id"]) == {"indexed": 20, "skipped": 0}
        s.commit()
        first = {c.id: (c.content_hash, c.created_at) for c in s.exec(select(KnowledgeChunk))}
        assert sum(embedded) == 20 and all(digest for digest, _ in first.values())
        chunk = s.exec(select(KnowledgeChunk)).first()
        assert len(chunk.embedding) == 384 and chunk.embedding_model == HASH_MODEL

        # Nothing changed: nothing is embedded, the rows are left as they were.
        embedded.clear()
        assert rebuild_project(s, ids["project_id"]) == {"indexed": 0, "skipped": 20}
        s.commit()
        assert embedded == []
        again = {c.id: (c.content_hash, c.created_at) for c in s.exec(select(KnowledgeChunk))}
        assert again == first

        # One schedule row changes: its chunk, and the tag chunk that quotes it, are embedded.
        row = s.get(indexing.Element, ids["row_w1"])
        row.attributes = {**row.attributes, "width_mm": 1350}
        s.add(row)
        s.commit()
        result = rebuild_project(s, ids["project_id"])
        s.commit()
        assert result["indexed"] + result["skipped"] == 20 and 1 <= result["indexed"] <= 4
        assert sum(embedded) == result["indexed"]
        changed = [c for c in s.exec(select(KnowledgeChunk)) if first[c.id][0] != c.content_hash]
        assert len(changed) == result["indexed"]
        assert all("1350" in c.text for c in changed)
        assert "A-501 window schedule, row W1" in {c.title for c in changed}


def test_a_new_revision_replaces_the_old_revisions_chunks(engine):
    with Session(engine) as s:
        b = Builder(s, seed=False)
        old = b.sheet("A-101", "architectural", revision="A")
        b.el(old, "tag", [1, 1, 9, 9], tag="W1", tag_kind="window", text="W1")
        b.el(old, "tag", [20, 1, 29, 9], tag="W2", tag_kind="window", text="W2")
        s.commit()
        assert index_sheet_revision(s, old, commit=True) == 2
        # Revision B drops W2 and adds W7.
        rev = s.get(SheetRevision, old)
        rev.is_current = False
        s.add(rev)
        new = b.sheet("A-101", "architectural", revision="B", minutes=5)
        b.el(new, "tag", [1, 1, 9, 9], tag="W1", tag_kind="window", text="W1")
        b.el(new, "tag", [40, 1, 49, 9], tag="W7", tag_kind="window", text="W7")
        s.commit()
        assert index_sheet_revision(s, new, commit=True) == 2
        chunks = list(s.exec(select(KnowledgeChunk)))
        assert sorted(c.title for c in chunks) == ["A-101 window tag W1", "A-101 window tag W7"]
        assert {c.sheet_revision_id for c in chunks} == {new}
        assert index_sheet_revision(s, "missing", commit=True) == 0


def test_a_failed_hook_returns_zero_and_leaves_the_callers_work_alone(engine, monkeypatch, caplog):
    def broken(_texts, query=False):
        raise RuntimeError("secret drawing text must not be logged")

    with Session(engine) as s:
        ids = mini_set(s)
        s.add(Workspace(id="w1", name="Held by the caller"))
        s.flush()
        monkeypatch.setattr(indexing, "embed_with_model", broken)
        assert index_sheet_revision(s, ids["a101"]) == 0
        assert index_finding(s, "missing") == 0
        assert index_company_document(s, "missing") == 0
        assert reindex_project(s, ids["project_id"]) == {"indexed": 0, "skipped": 0}
        s.commit()  # the caller's own transaction still commits
        assert s.get(Workspace, "w1") is not None
        assert list(s.exec(select(KnowledgeChunk))) == []
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "knowledge indexing failed" in logged and "RuntimeError" in logged
    assert "secret" not in logged  # ids, counts and error types only


# --- automatic indexing -------------------------------------------------------


def test_an_upload_is_searchable_without_a_reindex(api):
    workspace = new_workspace(api)
    project_id = load_set_a(api, workspace)
    stats = api.get(f"/projects/{project_id}/knowledge/stats").json()
    assert stats["chunks"] == stats["chunks_by_kind"]["element"] == 59
    assert stats["embedding_provider"] == "hash" and stats["last_indexed_at"]
    chunks = stored_chunks(api.engine, project_id)
    assert {c.workspace_id for c in chunks} == {workspace}
    assert all(c.embedding_model == HASH_MODEL and c.content_hash for c in chunks)
    # Finalizing built the links, and the tag chunks name them.
    w3 = next(c for c in chunks if c.title == "A-101 window tag W3")
    assert "Scheduled in the window schedule on A-501" in w3.text
    assert "Supported by lintel L3 on S-501" in w3.text
    assert search_hits(api, project_id, "W3")[0]["meta"]["tag"] == "W3"
    # Automatic indexing left nothing for a rebuild to do.
    assert api.post(f"/projects/{project_id}/knowledge/reindex").json() == {
        "indexed": 0,
        "skipped": 59,
    }

    # Revision B replaces the chunks of the sheets it revises (W3 is now 1800 wide).
    add_document(api, project_id, *REV_B)
    rows = [c for c in stored_chunks(api.engine, project_id) if c.meta.get("tag") == "W3"]
    assert sorted(c.title for c in rows) == [
        "A-101 window tag W3",
        "A-201 window tag W3",
        "A-501 window schedule, row W3",
    ]
    assert "width 1800 mm" in next(c.text for c in rows if c.meta["type"] == "schedule_row")
    assert all("1800" in c.text for c in rows)
    current = {r.id for r in _revisions(api.engine, project_id) if r.is_current}
    assert {
        c.sheet_revision_id for c in stored_chunks(api.engine, project_id, "element")
    } <= current
    assert api.post(f"/projects/{project_id}/knowledge/reindex").json()["indexed"] == 0


def _revisions(engine, project_id: str) -> list[SheetRevision]:
    with Session(engine) as s:
        return list(s.exec(select(SheetRevision).where(SheetRevision.project_id == project_id)))


def test_an_indexing_failure_does_not_fail_an_ingest(api, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("the embedding model is gone")

    monkeypatch.setattr(indexing, "sheet_chunks", broken)
    project_id = load_set_a(api)  # asserts every page is read and comes back "ready"
    assert stored_chunks(api.engine, project_id) == []
    detail = api.get(f"/projects/{project_id}").json()
    assert [s["sheet_number"] for s in detail["sheets"]] == [
        "A-101",
        "A-201",
        "A-501",
        "S-101",
        "S-501",
    ]
    # Once indexing works again, one rebuild catches up.
    monkeypatch.undo()
    assert api.post(f"/projects/{project_id}/knowledge/reindex").json()["indexed"] == 59


def test_a_company_document_is_searchable_as_soon_as_it_is_added(api):
    project_id = load_set_a(api, new_workspace(api))
    added = add_checklist(api, project_id, confirm=False)
    document_id = added["company_document"]["id"]
    passages = stored_chunks(api.engine, project_id, "company_document")
    assert len(passages) == 10 and {c.source_id for c in passages} == {document_id}
    assert all(c.workspace_id for c in passages)
    hit = search_hits(api, project_id, "drawing date", kinds=["company_document"])[0]
    assert hit["title"] == "practice-qa-checklist.md, line 5"
    assert hit["meta"]["line"] == 5 and "drawing date in the title block" in hit["text"]
    assert api.get(f"/projects/{project_id}/knowledge/stats").json()["documents"] == 1


def test_issues_are_indexed_by_a_review_and_follow_their_status(api):
    project_id = load_set_a(api)
    events = chat(api, project_id, "Check this set before I issue it")
    created = [e["value"] for e in events if e.get("name") == "finding.created"]
    issues = stored_chunks(api.engine, project_id, "issue")
    assert len(issues) == len(created) == 9
    assert {c.source_id for c in issues} == {f["id"] for f in created}
    d4 = next(f for f in created if f["title"] == "D4 has no schedule row")
    chunk = next(c for c in issues if c.source_id == d4["id"])
    assert chunk.title == f"Issue {d4['number']}: D4 has no schedule row"
    assert chunk.meta["status"] == "open" and chunk.meta["sheet_number"] == "A-101"
    assert "(open, Architecture agent) on A-101" in chunk.text

    # A second review finds the same issues: nothing is added twice.
    chat(api, project_id, "review")
    assert len(stored_chunks(api.engine, project_id, "issue")) == 9

    # A person dismisses it and says why: the chunk follows.
    done = api.patch(f"/findings/{d4['id']}", json={"status": "dismissed", "status_by": "Sam"})
    assert done.status_code == 200
    said = api.post(
        f"/findings/{d4['id']}/comments",
        json={"author_name": "Sam", "body": "Intended by the architect."},
    )
    assert said.status_code == 200
    chunk = next(
        c for c in stored_chunks(api.engine, project_id, "issue") if c.source_id == d4["id"]
    )
    assert chunk.meta["status"] == "dismissed" and chunk.meta["status_by"] == "Sam"
    assert "Dismissed by Sam" in chunk.text and '"Intended by the architect."' in chunk.text
    hit = search_hits(api, project_id, "dismissed intended by the architect", kinds=["issue"])[0]
    assert hit["source_id"] == d4["id"] and hit["meta"]["status"] == "dismissed"

    # Assigning it or rating it changes what is stored about it, not its vector.
    before = chunk.created_at
    assert api.patch(f"/findings/{d4['id']}", json={"feedback": "down"}).status_code == 200
    chunk = next(
        c for c in stored_chunks(api.engine, project_id, "issue") if c.source_id == d4["id"]
    )
    assert chunk.meta["feedback"] == "down" and chunk.created_at == before

    # An issue pinned by a person is indexed too.
    with Session(api.engine) as s:
        revision = s.exec(
            select(SheetRevision).where(SheetRevision.project_id == project_id)
        ).first()
    pinned = api.post(
        f"/projects/{project_id}/findings",
        json={
            "title": "Flashing detail missing at the parapet",
            "body": "No flashing detail is referenced.",
            "evidence": [{"sheet_revision_id": revision.id, "bbox_pt": [10, 10, 60, 60]}],
            "author_name": "Sam",
        },
    ).json()
    chunk = next(
        c for c in stored_chunks(api.engine, project_id, "issue") if c.source_id == pinned["id"]
    )
    assert chunk.title == f"Issue {pinned['number']}: Flashing detail missing at the parapet"
    assert "(open, Sam)" in chunk.text
    assert search_hits(api, project_id, "parapet flashing")[0]["source_id"] == pinned["id"]
    assert api.post(f"/projects/{project_id}/knowledge/reindex").json()["indexed"] == 0


async def test_findings_stored_outside_a_request_are_indexed_too(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    outcome = await run_review(ids["project_id"], ["architecture"])
    with Session(engine) as s:
        issues = list(s.exec(select(KnowledgeChunk).where(KnowledgeChunk.source_kind == "issue")))
        findings = list(s.exec(select(Finding)))
    assert len(issues) == len(findings) == len(outcome.findings) == 7
    assert {c.source_id for c in issues} == {f.id for f in findings}


def test_a_copied_project_takes_its_chunks_with_new_ids(engine):
    with Session(engine) as s:
        ids = mini_set(s)  # nothing indexed yet: the copy brings the source up to date first
        s.add(
            CompanyDocument(
                id="doc1",
                project_id=ids["project_id"],
                blob_url="local://x/qa.md",
                file_name="qa.md",
                text_pages=[{"page": 1, "lines": ["1. Every sheet shall show the date."]}],
            )
        )
        s.commit()
        copy = copy_project(s, ids["project_id"], "Copy")
        s.commit()
        copy_id = copy.id
        source = list(
            s.exec(select(KnowledgeChunk).where(KnowledgeChunk.project_id == ids["project_id"]))
        )
        copied = list(s.exec(select(KnowledgeChunk).where(KnowledgeChunk.project_id == copy_id)))
        assert len(source) == len(copied) == 21
        assert {c.id for c in source}.isdisjoint({c.id for c in copied})
        assert sorted(c.text for c in source) == sorted(c.text for c in copied)
        # Every copied chunk points at the copy's own rows, never the source's.
        own_elements = set(
            s.exec(select(indexing.Element.id).where(indexing.Element.project_id == copy_id))
        )
        own_revisions = set(
            s.exec(select(SheetRevision.id).where(SheetRevision.project_id == copy_id))
        )
        own_documents = set(
            s.exec(select(CompanyDocument.id).where(CompanyDocument.project_id == copy_id))
        )
        for chunk in copied:
            if chunk.source_kind == "element":
                assert chunk.source_id in own_elements
                assert chunk.sheet_revision_id in own_revisions
            else:
                assert chunk.source_id in own_documents
            assert chunk.embedding_model == HASH_MODEL and len(chunk.embedding) == 384
        by_text = {c.text: c for c in source}
        assert all(list(c.embedding) == list(by_text[c.text].embedding) for c in copied)
        # The copy is exactly what a rebuild would make, so a rebuild embeds nothing.
        assert rebuild_project(s, copy_id) == {"indexed": 0, "skipped": 21}


def test_a_demo_copy_is_searchable_and_its_chunks_join_the_workspace(api):
    workspace = new_workspace(api)
    made = api.post("/projects/demo", json={"workspace_id": workspace})
    assert made.status_code == 200, made.text
    project_id = made.json()["id"]
    stats = api.get(f"/projects/{project_id}/knowledge/stats").json()
    assert stats["chunks"] == 59 and stats["chunks_by_kind"]["element"] == 59
    chunks = stored_chunks(api.engine, project_id)
    assert {c.workspace_id for c in chunks} == {workspace}
    with Session(api.engine) as s:
        template = s.exec(select(Project).where(Project.is_demo_template == True)).one()  # noqa: E712
        kept = list(s.exec(select(KnowledgeChunk).where(KnowledgeChunk.project_id == template.id)))
    assert len(kept) == 59 and {c.workspace_id for c in kept} == {None}
    hits = search_hits(api, project_id, "W3")
    assert hits[0]["meta"]["tag"] == "W3" and {h["project_id"] for h in hits} == {project_id}
    assert api.post(f"/projects/{project_id}/knowledge/reindex").json() == {
        "indexed": 0,
        "skipped": 59,
    }
    # A second visitor gets a private copy of the same 59 chunks, in no workspace.
    other = api.post("/projects/demo").json()["id"]
    assert len(stored_chunks(api.engine, other)) == 59
    assert {c.workspace_id for c in stored_chunks(api.engine, other)} == {None}
