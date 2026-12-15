"""What the Company agent follows and what it learned: checks, past review comments, patterns.

`docs/company-knowledge-v2.md` section 4. Every route checks that the person
belongs to the workspace that holds what its path names (404 otherwise, the
same as for an id that does not exist).

    GET   /company-documents/{id}/learned     a requirement's checks, or a past
                                              review's comments and patterns
    POST  /company-documents/{id}/checks      switch all of a document's checks
    GET   /workspaces/{id}/review-patterns    what reviewers keep flagging
    PATCH /review-patterns/{id}               switch a pattern's check, rename it
    GET   /review-comments/{id}               one comment, for the markup viewer

Uploading and listing documents is in `routers/company_graph.py`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

import storage
from auth.access import (
    require_company_document,
    require_review_comment,
    require_review_pattern,
    require_workspace,
)
from company.groups import PAST_REVIEWS, document_group
from company.ingest import find_quote
from company.patterns import comment_out, comments_out, patterns_out, workspace_patterns
from company.suggested_checks import set_check_enabled
from db import get_session
from index.models import CompanyDocument, ReviewComment, ReviewPattern, Rule, Workspace, utcnow
from knowledge.indexing import index_review_comments

router = APIRouter(tags=["company"])
SessionDep = Annotated[Session, Depends(get_session)]


def _document(session: Session, document_id: str) -> CompanyDocument:
    doc = session.get(CompanyDocument, document_id)
    if doc is None:
        raise HTTPException(404, detail="Company document not found.")
    return doc


def _document_patterns(session: Session, doc: CompanyDocument) -> list[ReviewPattern]:
    ids = set(
        session.exec(
            select(ReviewComment.pattern_id).where(
                ReviewComment.document_id == doc.id, col(ReviewComment.pattern_id).is_not(None)
            )
        ).all()
    )
    if not ids:
        return []
    return list(
        session.exec(
            select(ReviewPattern)
            .where(col(ReviewPattern.id).in_(sorted(ids)))
            .order_by(col(ReviewPattern.comment_count).desc(), col(ReviewPattern.title))
        )
    )


@router.get(
    "/company-documents/{company_document_id}/learned",
    dependencies=[Depends(require_company_document)],
)
def get_learned(company_document_id: str, session: SessionDep) -> dict:
    """Return what the Company agent took from one document.

    A requirement gives checks, each with the line it quotes; a past review
    gives the comments read from it and the recurring problems they belong
    to. Not limited: a long register returns every comment.

    Returns:
        Requirements: {"group": "requirements", "checks": [{rule_id, title,
        quote, page, line, enabled, kind}]} in document order (`enabled` is
        on and confirmed; `line` is null when the quote is no longer found).
        Past reviews: {"group": "past_reviews", "comments":
        [ReviewCommentOut] in file order, "patterns": [ReviewPatternOut]
        most comments first}.

    Raises:
        HTTPException: 404 if the document does not exist.
    """
    doc = _document(session, company_document_id)
    group = document_group(doc.kind, doc.tables)
    if group == PAST_REVIEWS:
        comments = list(
            session.exec(
                select(ReviewComment)
                .where(ReviewComment.document_id == doc.id)
                .order_by(col(ReviewComment.position), col(ReviewComment.id))
            )
        )
        return {
            "group": group,
            "comments": comments_out(session, comments),
            "patterns": patterns_out(session, _document_patterns(session, doc)),
        }
    rules = list(
        session.exec(
            select(Rule)
            .where(Rule.source_document_id == doc.id)
            .order_by(col(Rule.source_page), col(Rule.created_at), col(Rule.id))
        )
    )
    pages = doc.text_pages or []
    checks = []
    for rule in rules:
        where = find_quote(pages, rule.source_quote or "") if rule.source_quote else None
        checks.append(
            {
                "rule_id": rule.id,
                "title": rule.text,
                "quote": rule.source_quote,
                "page": where.page if where else rule.source_page,
                "line": where.line if where else None,
                "enabled": bool(rule.enabled and rule.confirmed),
                "kind": rule.kind,
            }
        )
    checks.sort(key=lambda c: (c["page"] or 0, c["line"] or 0))
    return {"group": group, "checks": checks}


class ChecksSwitch(BaseModel):
    """Switch every check of a document on or off."""

    enabled: bool


@router.post(
    "/company-documents/{company_document_id}/checks",
    dependencies=[Depends(require_company_document)],
)
def switch_checks(company_document_id: str, body: ChecksSwitch, session: SessionDep) -> dict:
    """Switch all of a document's checks on or off ("Switch all on").

    A requirement's checks are the rules proposed from it; switching them on
    also confirms them, so reviews run them. A past review's checks are
    those of the recurring problems its comments belong to; a check shared
    with other files' problems switches for them too.

    Returns:
        {"changed": number of checks whose state changed}.

    Raises:
        HTTPException: 404 if the document does not exist.
    """
    doc = _document(session, company_document_id)
    if document_group(doc.kind, doc.tables) == PAST_REVIEWS:
        rule_ids = {p.rule_id for p in _document_patterns(session, doc) if p.rule_id}
        rules = (
            list(session.exec(select(Rule).where(col(Rule.id).in_(sorted(rule_ids)))))
            if rule_ids
            else []
        )
    else:
        rules = list(session.exec(select(Rule).where(Rule.source_document_id == doc.id)))
    changed = 0
    for rule in rules:
        before = (rule.enabled, rule.confirmed)
        rule.enabled = body.enabled
        if body.enabled:
            rule.confirmed = True
        if (rule.enabled, rule.confirmed) != before:
            changed += 1
            session.add(rule)
    session.commit()
    return {"changed": changed}


@router.get("/workspaces/{workspace_id}/review-patterns", dependencies=[Depends(require_workspace)])
def list_patterns(workspace_id: str, session: SessionDep) -> list[dict]:
    """List what reviewers keep flagging, learned from the workspace's past reviews.

    Returns:
        `ReviewPatternOut[]`, most comments first, each with its check
        ({rule_id, kind, enabled} or null), up to three example comments from
        different reviewers, and the files it came from. Empty when no past
        review has been read.

    Raises:
        HTTPException: 404 if the workspace does not exist.
    """
    if session.get(Workspace, workspace_id) is None:
        raise HTTPException(404, detail="Workspace not found. Check the link.")
    return patterns_out(session, workspace_patterns(session, workspace_id))


class PatternPatch(BaseModel):
    """A person's change to a recurring problem; leave out what stays the same."""

    check_enabled: bool | None = Field(
        default=None, description='"Check for this in every review" on or off.'
    )
    title: str | None = Field(default=None, min_length=1, max_length=120)


@router.patch(
    "/review-patterns/{review_pattern_id}", dependencies=[Depends(require_review_pattern)]
)
def patch_pattern(review_pattern_id: str, body: PatternPatch, session: SessionDep) -> dict:
    """Switch a recurring problem's check on or off, or rename it.

    A lookup check shared by several problems (the same check plan) switches
    for all of them. A new title is kept when later uploads add comments.

    Returns:
        The pattern as `ReviewPatternOut`.

    Raises:
        HTTPException: 404 if the pattern does not exist; 409 when switching
            a check the pattern does not have; 400 for a blank title.
    """
    pattern = session.get(ReviewPattern, review_pattern_id)
    if pattern is None:
        raise HTTPException(404, detail="Pattern not found.")
    renamed = False
    if body.title is not None:
        title = " ".join(body.title.split())
        if not title:
            raise HTTPException(400, detail="A title cannot be blank.")
        renamed = title != pattern.title
        pattern.title = title
    if body.check_enabled is not None:
        if not pattern.rule_id or session.get(Rule, pattern.rule_id) is None:
            raise HTTPException(409, detail="This pattern has no check to switch.")
        set_check_enabled(session, pattern, body.check_enabled)
    pattern.updated_at = utcnow()
    session.add(pattern)
    session.flush()
    if renamed:  # the comments' search chunks name their pattern
        documents = set(
            session.exec(
                select(ReviewComment.document_id).where(ReviewComment.pattern_id == pattern.id)
            ).all()
        )
        for document_id in sorted(documents):
            index_review_comments(session, document_id)
    session.commit()
    return patterns_out(session, [pattern])[0]


def _page_size(session: Session, doc: CompanyDocument, page: int) -> list[float] | None:
    for entry in doc.text_pages or []:
        if int(entry.get("page", 0)) == page and entry.get("size"):
            return [float(v) for v in entry["size"]]
    if not doc.file_name.lower().endswith(".pdf"):
        return None
    try:  # read before page sizes were stored: open the file once
        import pymupdf

        from reader.pymupdf_backend import _LOCK

        data = storage.read_bytes(doc.blob_url)
        with _LOCK:
            pdf = pymupdf.open(stream=data, filetype="pdf")
            try:
                if not 1 <= page <= pdf.page_count:
                    return None
                rect = pdf[page - 1].rect
                return [round(rect.width, 2), round(rect.height, 2)]
            finally:
                pdf.close()
    except Exception:  # noqa: BLE001 - the viewer can still read the size from the file
        return None


@router.get("/review-comments/{review_comment_id}", dependencies=[Depends(require_review_comment)])
def get_comment(review_comment_id: str, session: SessionDep) -> dict:
    """Return one past review comment for the markup viewer.

    Returns:
        `ReviewCommentOut` plus `file_url` (a signed link to the past
        review's file that works for about an hour), `page_size` ([width,
        height] of its page in PDF points; null for a spreadsheet or text
        file), `siblings` (the ids of every comment of the same file, in file
        order, this one included) and `pattern_title`.

    Raises:
        HTTPException: 404 if the comment does not exist.
    """
    comment = session.get(ReviewComment, review_comment_id)
    if comment is None:
        raise HTTPException(404, detail="Comment not found.")
    doc = _document(session, comment.document_id)
    siblings = list(
        session.exec(
            select(ReviewComment.id)
            .where(ReviewComment.document_id == doc.id)
            .order_by(col(ReviewComment.position), col(ReviewComment.id))
        ).all()
    )
    pattern = session.get(ReviewPattern, comment.pattern_id) if comment.pattern_id else None
    return {
        **comment_out(comment, doc.file_name),
        "file_url": storage.browser_url(doc.blob_url),
        "page_size": _page_size(session, doc, comment.page),
        "siblings": siblings,
        "pattern_title": pattern.title if pattern else None,
    }
