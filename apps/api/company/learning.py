"""Learn from a past review: read its comments, store them, group them, index them.

`docs/company-knowledge-v2.md` section 3. `company.pipeline` runs these
steps for a document in the Past reviews group (`company.groups`) instead
of the graph extraction and rule proposal that requirements get:

    1. `read_review_comments()`: a spreadsheet is read as a register
       (`company.registers`); a PDF with markups as a marked-up set
       (`company.markups`); any other PDF, Word, text or Markdown file as a
       review letter (`company.letters`).
    2. `store_comments()`: the document's comments replace any it had
       before (a re-run); their old search chunks go. Patterns that lose
       comments are recounted once the new ones are grouped, so a re-run that
       finds the same problems keeps the same patterns, titles and switches.
    3. Grouping: by the model (`company.patterns_ai`) or offline
       (`company.patterns.group_offline`), merged into the workspace's
       existing patterns; `apply_groups()` stores them with their suggested
       checks.
    4. `index_review_comments()`: one knowledge chunk per comment.

`remove_document_comments()` is the delete: the document's comments and
their chunks go, then the patterns left with none and the checks no
pattern uses. `learn_now()` runs steps 1 to 4 offline inside the caller's
session (the demo pack).

Writes to one workspace's patterns hold `merge.workspace_lock`, so two
documents of a workspace never make the same pattern at once (one process).
As in `company.merge`, callers write to the database before taking the lock,
so whoever holds it also holds the database's write lock.
Comment text is never logged.
"""

from __future__ import annotations

from sqlmodel import Session, col, select

from company.letters import read_letter
from company.markups import read_markups
from company.merge import clear_document_graph, workspace_lock
from company.patterns import (
    Group,
    NewComment,
    apply_groups,
    group_offline,
    known_patterns,
    refresh_patterns,
)
from company.readers import SPREADSHEET_SUFFIXES, suffix_of
from company.registers import read_register
from company.review_text import CommentDraft
from index.models import CompanyDocument, ReviewComment, Rule
from knowledge.indexing import (
    delete_company_document_chunks,
    delete_review_comment_chunks,
    index_review_comments,
)

MAX_COMMENTS = 2_000  # per document; more are left out and `truncated` is set


def read_review_comments(
    data: bytes | None, file_name: str, pages: list[dict], tables: list[dict]
) -> tuple[list[CommentDraft], str]:
    """Read a past review's comments, whatever kind of file it is.

    Args:
        data: The file's bytes (needed for a PDF's markups); None reads a
            PDF as a letter from its text.
        file_name: e.g. "certifier-review-3-ridge-lane.pdf".
        pages: `CompanyDocument.text_pages`.
        tables: `CompanyDocument.tables` (spreadsheets).

    Returns:
        (the comments in reading order, the reader used: "register",
        "markups" or "letter"). Empty comments when nothing was found.

    Raises:
        company.ingest.UnsupportedDocument: If a PDF cannot be opened.
    """
    suffix = suffix_of(file_name)
    if suffix in SPREADSHEET_SUFFIXES:
        return read_register(tables, file_name), "register"
    if suffix == ".pdf" and data is not None:
        drafts = read_markups(data, file_name)
        if drafts:
            return drafts, "markups"
    return read_letter(pages, file_name), "letter"


def store_comments(
    session: Session, doc: CompanyDocument, drafts: list[CommentDraft]
) -> tuple[list[NewComment], list[str]]:
    """Store a document's comments, replacing the ones it had before.

    Args:
        session: Open database session (flushed, not committed).
        doc: The past review; it must have a workspace.
        drafts: The comments read, in reading order (at most 2 000 are kept).

    Returns:
        (the new comments as grouping sees them, ids of the patterns the old
        comments belonged to, to recount after grouping).
    """
    old = list(session.exec(select(ReviewComment).where(ReviewComment.document_id == doc.id)))
    old_patterns = sorted({c.pattern_id for c in old if c.pattern_id})
    delete_review_comment_chunks(session, [c.id for c in old])
    for comment in old:
        session.delete(comment)
    session.flush()
    stored: list[NewComment] = []
    for position, draft in enumerate(drafts[:MAX_COMMENTS]):
        comment = ReviewComment(
            workspace_id=doc.workspace_id or "",
            document_id=doc.id,
            position=position,
            number=draft.number,
            page=draft.page,
            sheet_number=draft.sheet_number,
            sheet_title=draft.sheet_title,
            project_name=draft.project_name,
            rect=draft.rect,
            markup_kind=draft.markup_kind,
            reviewer=draft.reviewer[:200],
            reviewer_role=draft.reviewer_role,
            text=draft.full_text(),
            target_text=draft.target_text[:200] if draft.target_text else None,
            response=draft.response,
            status_in_source=draft.status_in_source,
            commented_at=draft.commented_at,
        )
        session.add(comment)
        stored.append(
            NewComment(
                id=comment.id,
                text=comment.text,
                reviewer_role=comment.reviewer_role,
                sheet_number=comment.sheet_number,
                target_text=comment.target_text,
            )
        )
    session.flush()
    return stored, old_patterns


def apply_learning(
    session: Session,
    doc: CompanyDocument,
    comments: list[NewComment],
    old_patterns: list[str],
    groups: list[Group] | None,
) -> dict:
    """Group (offline when `groups` is None), store the patterns, recount, and index.

    Args:
        session: Open database session (flushed, not committed).
        doc: The past review.
        comments: Its comments, from `store_comments`.
        old_patterns: Patterns its earlier comments belonged to.
        groups: The model's groups; None groups offline now, against the
            patterns stored at this moment.

    Returns:
        {"comments": n, "patterns": number of patterns its comments are in,
        "patterns_new": patterns made now, "patterns_removed": patterns left
        empty and deleted}.
    """
    workspace_id = doc.workspace_id or ""
    with workspace_lock(workspace_id):
        before = set(_pattern_ids(session, workspace_id))
        if groups is None:
            groups = group_offline(comments, known_patterns(session, workspace_id))
        touched = apply_groups(session, workspace_id, groups)
        removed = refresh_patterns(
            session, workspace_id, [p for p in old_patterns if p not in touched]
        )
    index_review_comments(session, doc.id)
    return {
        "comments": len(comments),
        "patterns": len(touched),
        "patterns_new": len([p for p in touched if p not in before]),
        "patterns_removed": removed,
    }


def _pattern_ids(session: Session, workspace_id: str) -> list[str]:
    from index.models import ReviewPattern

    return list(
        session.exec(select(ReviewPattern.id).where(ReviewPattern.workspace_id == workspace_id))
    )


def clear_requirement_traces(session: Session, doc: CompanyDocument) -> None:
    """Take out what the document gave as a requirement, before it is learned as a past review.

    Its search passages, its evidence in the company graph (people's
    confirmed and rejected entities stay) and its unconfirmed rules go, so a
    document whose kind changed to a past review does not also count as
    requirements.
    """
    delete_company_document_chunks(session, doc.id)
    if doc.workspace_id:
        with workspace_lock(doc.workspace_id):
            clear_document_graph(session, doc.id, keep_rejected=True)
    for rule in session.exec(
        select(Rule).where(Rule.source_document_id == doc.id, col(Rule.confirmed).is_(False))
    ):
        session.delete(rule)
    session.flush()


def remove_document_comments(session: Session, doc: CompanyDocument) -> dict:
    """Delete a document's comments, their chunks, and patterns left with none.

    Args:
        session: Open database session (flushed, not committed).
        doc: The document (any group: a requirement has none, and nothing
            happens).

    Returns:
        {"comments": n removed, "patterns": n patterns deleted}.
    """
    comments = list(session.exec(select(ReviewComment).where(ReviewComment.document_id == doc.id)))
    if not comments:
        return {"comments": 0, "patterns": 0}
    patterns = sorted({c.pattern_id for c in comments if c.pattern_id})
    delete_review_comment_chunks(session, [c.id for c in comments])
    for comment in comments:
        session.delete(comment)
    session.flush()
    removed = 0
    if doc.workspace_id:
        with workspace_lock(doc.workspace_id):
            removed = refresh_patterns(session, doc.workspace_id, patterns)
    return {"comments": len(comments), "patterns": removed}


def learn_now(session: Session, doc: CompanyDocument, data: bytes | None) -> dict:
    """Learn from a past review offline, inside the caller's session (no model).

    Args:
        session: Open database session (flushed, not committed).
        doc: The past review, already read (`text_pages`, `tables`).
        data: Its bytes, for a PDF's markups.

    Returns:
        The counts of `apply_learning`, plus "reader". A document with no
        workspace learns nothing: {"comments": 0, ...}.
    """
    clear_requirement_traces(session, doc)
    if not doc.workspace_id:
        return {"comments": 0, "patterns": 0, "reader": None}
    drafts, reader = read_review_comments(
        data, doc.file_name, doc.text_pages or [], doc.tables or []
    )
    comments, old = store_comments(session, doc, drafts)
    counts = apply_learning(session, doc, comments, old, None)
    return {**counts, "reader": reader, "truncated": len(drafts) > MAX_COMMENTS}
