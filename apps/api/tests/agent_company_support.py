"""Test support for company knowledge in agents: a small made-up company library.

The library is built with the real pieces, no model: the reader
(`company.readers`), the structural extraction (`company.structural`), the
graph writer (`company.merge.GraphWriter`) and the knowledge index. Three
documents, all invented:

    qa.md        an office QA checklist (kind "standard"): clauses that
                 require windows, doors, wet areas and lintels
    notes.md     past project notes (kind "past_project"): the issue pattern
                 "Lintel not resized after window change", seen on two jobs
    details.csv  a typical details register (kind "spreadsheet"): TD-14 for
                 lintels, TD-21 for windows

    ids = company_library(session, "w1")   # {"qa": doc id, "notes": ..., "details": ...}

`demo_pack()` adds the demo company pack (`apps/api/demo/company/`) instead.
(`tests/company_support.py` is the ingestion workstream's own support module.)

`past_reviews()` adds two made-up past reviews as the reading and learning
workstream leaves them (`ReviewComment` rows grouped into `ReviewPattern`s,
the lookup ones with a switched-on check in the "Past review checks" list),
written directly so these tests do not depend on how comments are grouped:

    certifier-review-3-ridge-lane.pdf   a certifier's markups on "3 Ridge Lane"
    builder-rfi-register.csv            a builder's RFI register, "14 Banksia Ct"

    past = past_reviews(session, "w1")  # {"certifier", "builder", "patterns", "rules", ...}
"""

from __future__ import annotations

from pathlib import Path

from sqlmodel import Session, select

from company.merge import GraphWriter
from company.readers import read_document
from company.structural import structural_proposals
from index.models import (
    CompanyDocument,
    CompanyEntity,
    CompanyRelation,
    KnowledgeChunk,
    ProjectSourceSetting,
    ReviewComment,
    ReviewPattern,
    Rule,
    RuleList,
    Workspace,
)
from knowledge.indexing import index_company_document

QA = b"""# Office QA checklist QA-04

Drawing checks before issue.

1. Every window tag shall appear in the window schedule.
2. Every door shall have a door number and appear in the door schedule.
3. Wet areas shall show the waterproofing membrane extent; refer AS 3740.
- Lintels over openings shall be sized by the structural engineer.
"""

NOTES = b"""# Past project notes

Project: 14 Harbour Road

RFI 12: Lintel not resized after window change. The window W4 grew to 2100 and lintel L4 stayed.
Defect 3: Door hardware clashed with the wall tiles.

Project: 3 Ridge Street

RFI 7: Lintel not resized after window change. Kitchen window widened, lintel kept.
"""

DETAILS = b"""Detail no.,Title,Element type,Max span,Notes
TD-14,Lintel over opening up to 2400,Lintel,2400,Steel angle lintel
TD-21,Window head flashing,Window,,Aluminium window head
"""

LIBRARY = (
    ("qa", "qa.md", QA, "standard"),
    ("notes", "notes.md", NOTES, "past_project"),
    ("details", "details.csv", DETAILS, "spreadsheet"),
)

DEMO_PACK = Path(__file__).resolve().parent.parent / "demo" / "company"


def ensure_workspace(session: Session, workspace_id: str) -> str:
    """Make a workspace with this id if there is none; return the id."""
    if session.get(Workspace, workspace_id) is None:
        session.add(Workspace(id=workspace_id, name=f"Practice {workspace_id}"))
        session.flush()
    return workspace_id


def add_document(
    session: Session,
    workspace_id: str | None,
    file_name: str,
    data: bytes,
    kind: str,
    project_id: str | None = None,
) -> str:
    """Add one company document, read, graphed (structural) and indexed; return its id.

    Args:
        session: Open database session (flushed, not committed).
        workspace_id: The company; None only for a project in no workspace.
        file_name: e.g. "qa.md".
        data: The file's bytes.
        kind: e.g. "standard".
        project_id: Set for a project-only upload; None for the library.
    """
    read = read_document(data, file_name)
    doc = CompanyDocument(
        workspace_id=workspace_id,
        project_id=project_id,
        blob_url=f"local://test/{file_name}",
        file_name=file_name,
        kind=kind,
        status="ready",
        text_pages=read.pages,
        tables=read.tables,
        page_count=read.page_count,
        row_count=read.row_count,
    )
    session.add(doc)
    session.flush()
    if workspace_id:
        writer = GraphWriter(session, workspace_id, doc.id, origin="structural")
        writer.write(structural_proposals(file_name, kind, read.pages, read.tables))
        writer.finish()
    index_company_document(session, doc.id)
    # The library's passages belong to the workspace, whatever the indexer did.
    for chunk in session.exec(select(KnowledgeChunk).where(KnowledgeChunk.source_id == doc.id)):
        if chunk.workspace_id != workspace_id:
            chunk.workspace_id = workspace_id
            session.add(chunk)
    session.flush()
    return doc.id


def company_library(session: Session, workspace_id: str) -> dict[str, str]:
    """Add the three-document library to a workspace; return {"qa", "notes", "details"} ids."""
    ensure_workspace(session, workspace_id)
    return {
        key: add_document(session, workspace_id, name, data, kind)
        for key, name, data, kind in LIBRARY
    }


def demo_pack(session: Session, workspace_id: str) -> dict[str, str]:
    """Add the demo company pack (`apps/api/demo/company/`) to a workspace's library.

    Each file goes through the company pipeline offline, as a guest's pack
    does (`company.pipeline.process_document_now`): the requirements are read,
    graphed and give checks; the past reviews are read into comments, grouped
    into recurring problems with their checks, and indexed.

    Returns:
        File name to document id.
    """
    from company.demo_pack import DEMO_FILES
    from company.pipeline import create_document, process_document_now

    ensure_workspace(session, workspace_id)
    out = {}
    for name, kind in DEMO_FILES:
        data = (DEMO_PACK / name).read_bytes()
        doc = create_document(
            session,
            workspace_id=workspace_id,
            project_id=None,
            blob_url=f"local://test/{name}",
            file_name=name,
            kind=kind,
            uploaded_by=None,
        )
        process_document_now(session, doc, data)
        out[name] = doc.id
    session.flush()
    return out


def switch(session: Session, project_id: str, document_id: str, enabled: bool) -> None:
    """Switch one company document on or off for one project."""
    row = session.get(ProjectSourceSetting, (project_id, document_id))
    if row is None:
        row = ProjectSourceSetting(project_id=project_id, document_id=document_id)
    row.enabled = enabled
    session.add(row)
    session.flush()


def entity(session: Session, workspace_id: str, type_: str, name: str) -> CompanyEntity:
    """Return the live entity of a type whose name starts with `name`."""
    rows = session.exec(
        select(CompanyEntity).where(
            CompanyEntity.workspace_id == workspace_id, CompanyEntity.type == type_
        )
    )
    found = [e for e in rows if e.merged_into is None and e.name.startswith(name)]
    assert found, f"no {type_} named {name!r}"
    return found[0]


def set_status(session: Session, row: CompanyEntity | CompanyRelation, status: str) -> None:
    """Confirm or reject an entity or relation, as a person would."""
    row.status = status
    session.add(row)
    session.flush()


# The recurring problems of the made-up past reviews: key -> (title, category,
# check). A check is (kind, rule text, plan); None for a problem with no check.
PATTERNS = {
    "tags": (
        "Window and door tags missing from the schedule",
        "schedule",
        (
            "lookup",
            "Every window and door tag has a row in its schedule.",
            {
                "op": "every_has_link",
                "select": {"type": "tag", "tag_kind": ["window", "door"]},
                "link": "scheduled_by",
            },
        ),
    ),
    "revision": (
        "Revision missing from the title block",
        "title_block",
        (
            "lookup",
            "Every title block shows a revision.",
            {"op": "field_present", "fields": ["revision"]},
        ),
    ),
    "waterproofing": (
        "Waterproofing note missing for wet areas",
        "waterproofing",
        ("judged", "Wet areas carry a waterproofing note to AS 3740.", {}),
    ),
    "reference": ("Detail referenced on a sheet not in the set", "reference", None),
}

# The comments: (document, pattern, project, sheet, text, target).
COMMENTS = (
    (
        "certifier",
        "tags",
        "3 Ridge Lane",
        "A-502",
        "W9 not shown in window schedule. Provide schedule entry.",
        "W9",
    ),
    (
        "builder",
        "tags",
        "14 Banksia Ct",
        "A-501",
        "D7 missing from door schedule. Add to schedule.",
        "D7",
    ),
    ("certifier", "tags", "3 Ridge Lane", "A-101", "W12 not in schedule. Provide entry.", "W12"),
    ("certifier", "revision", "3 Ridge Lane", "A-301", "Revision missing from title block.", None),
    (
        "certifier",
        "waterproofing",
        "3 Ridge Lane",
        "A-103",
        "Provide waterproofing note to wet areas (AS 3740). Bathroom 2 shows none.",
        "BATHROOM 2",
    ),
    (
        "builder",
        "waterproofing",
        "14 Banksia Ct",
        "A-102",
        "Wet area waterproofing not noted. Add note.",
        None,
    ),
    (
        "certifier",
        "reference",
        "3 Ridge Lane",
        "A-201",
        "Detail 4/A-302 referenced but sheet not provided.",
        "4/A-302",
    ),
)
REVIEWERS = {
    "certifier": (
        "certifier-review-3-ridge-lane.pdf",
        "Sample Building Surveying (made-up)",
        "certifier",
    ),
    "builder": ("builder-rfi-register.csv", "Sample Builders (made-up)", "builder"),
}


def past_reviews(
    session: Session, workspace_id: str, *, project_id: str | None = None, judged_on: bool = False
) -> dict:
    """Add the two made-up past reviews, their problems and checks to a workspace.

    Args:
        session: Open database session (flushed, not committed).
        workspace_id: The company.
        project_id: Set to upload them to one project only; None for the library.
        judged_on: Switch the judged waterproofing check on (off by default,
            as the design has it).

    Returns:
        {"certifier", "builder"}: document ids; "patterns": key -> pattern id;
        "rules": key -> rule id (problems with a check); "comments": comment
        texts -> ids; "list": the "Past review checks" list id.
    """
    ensure_workspace(session, workspace_id)
    out: dict = {"patterns": {}, "rules": {}, "comments": {}}
    for key, (file_name, _reviewer, _role) in REVIEWERS.items():
        doc = CompanyDocument(
            workspace_id=workspace_id,
            project_id=project_id,
            blob_url=f"local://test/{file_name}",
            file_name=file_name,
            kind="past_review",
            status="ready",
            text_pages=[{"page": 1, "lines": []}],
            page_count=1,
        )
        session.add(doc)
        session.flush()
        out[key] = doc.id
    # As `company.suggested_checks` keeps them: one "Past review checks" list
    # per workspace, rules with no source document (a problem has many).
    rule_list = RuleList(
        workspace_id=workspace_id,
        project_id=None,
        key="review-patterns",
        name="Past review checks",
        agent_id="company-assistant",
        source="review_patterns",
    )
    session.add(rule_list)
    session.flush()
    out["list"] = rule_list.id
    for key, (title, category, check) in PATTERNS.items():
        pattern = ReviewPattern(
            workspace_id=workspace_id,
            key=f"{category}.{key}",
            title=title,
            description=f"Reviewers ask for this: {title.lower()}.",
            category=category,
        )
        if check is not None:
            kind, text, plan = check
            rule = Rule(
                workspace_id=workspace_id,
                project_id=None,
                rule_list_id=rule_list.id,
                key=f"review-patterns.{key}",
                text=text,
                kind=kind,
                plan=plan,
                scope={},
                enabled=kind == "lookup" or judged_on,
                confirmed=True,
            )
            session.add(rule)
            session.flush()
            pattern.rule_id, pattern.check_kind = rule.id, kind
            out["rules"][key] = rule.id
        session.add(pattern)
        session.flush()
        out["patterns"][key] = pattern.id
    for position, (doc_key, key, project, sheet, text, target) in enumerate(COMMENTS):
        _file, reviewer, role = REVIEWERS[doc_key]
        comment = ReviewComment(
            workspace_id=workspace_id,
            document_id=out[doc_key],
            position=position,
            number=str(position + 1),
            page=1,
            sheet_number=sheet,
            project_name=project,
            markup_kind="cloud" if doc_key == "certifier" else "register_row",
            reviewer=reviewer,
            reviewer_role=role,
            text=text,
            target_text=target,
            pattern_id=out["patterns"][key],
        )
        session.add(comment)
        session.flush()
        out["comments"][text] = comment.id
    for key, pattern_id in out["patterns"].items():
        pattern = session.get(ReviewPattern, pattern_id)
        mine = [c for c in COMMENTS if c[1] == key]
        pattern.comment_count = len(mine)
        pattern.project_count = len({c[2] for c in mine})
        pattern.reviewer_roles = sorted({REVIEWERS[c[0]][2] for c in mine})
        session.add(pattern)
    session.flush()
    return out


def index_comments(session: Session, workspace_id: str, project_id: str | None = None) -> int:
    """Index a workspace's past review comments as "review_comment" knowledge chunks.

    One chunk per comment (`source_id` the comment id, `meta` its document,
    sheet and reviewer), as the reading workstream indexes them; returns how
    many were added.
    """
    from knowledge.embeddings import embed_with_model

    rows = list(
        session.exec(select(ReviewComment).where(ReviewComment.workspace_id == workspace_id))
    )
    vectors, model = embed_with_model([r.text for r in rows]) if rows else ([], "")
    for row, vector in zip(rows, vectors, strict=True):
        session.add(
            KnowledgeChunk(
                workspace_id=workspace_id,
                project_id=project_id,
                source_kind="review_comment",
                source_id=row.id,
                title=f"{row.reviewer}, {row.sheet_number}",
                text=row.text,
                meta={"document_id": row.document_id, "comment_id": row.id, "page": row.page},
                embedding=vector,
                embedding_model=model,
            )
        )
    session.flush()
    return len(rows)
