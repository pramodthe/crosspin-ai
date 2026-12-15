"""Group past review comments into recurring problems, keep the counts, and serve them.

`docs/company-knowledge-v2.md` section 3.4. Comments read from past reviews
(`ReviewComment`) are grouped into patterns (`ReviewPattern`), each a problem
reviewers keep flagging ("Window and door tags missing from the schedule",
raised 6 times by the certifier and the builder on 3 projects):

    - With a model (`company.patterns_ai`): the model groups the comments,
      merging into existing patterns, and writes the titles.
    - Offline (`group_offline`, always available, and for whatever the model
      left out): a comment that matches the title table (`company.topics`)
      joins the pattern with that topic's key, made the first time; any
      other comment gets a category from keywords and joins the pattern (or
      the new group) of that category whose comments share most of its
      words; a new group's title is its shortest comment.

`apply_groups()` writes the result: new patterns with their suggested
checks (`company.suggested_checks`), comments pointed at their pattern, and
the counts refreshed (`refresh_patterns`). New uploads merge into existing
patterns; deleting a file removes its comments, and patterns left with none
go (`refresh_patterns` deletes them, and the checks no pattern uses).

`patterns_out()` and `comments_out()` give the REST shapes
`ReviewPatternOut` and `ReviewCommentOut` (section 4).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from sqlmodel import Session, col, select

from company.review_text import comment_body
from company.suggested_checks import check_for_plan, link_check, remove_unused_rules
from company.topics import categorise, comment_words, overlap, topic_by_key, topic_for
from index.models import (
    PATTERN_CATEGORIES,
    REVIEWER_ROLES,
    CompanyDocument,
    ReviewComment,
    ReviewPattern,
    Rule,
    utcnow,
)

OVERLAP_MIN = 0.5  # share at least half of the shorter comment's words...
SHARED_MIN = 2  # ...and at least two words
WORDS_PER_PATTERN = 30  # comments of an existing pattern compared with a new one
MAX_TITLE = 120
MAX_EXAMPLES = 3


@dataclass
class NewComment:
    """A comment just read, as grouping sees it.

    Attributes:
        id: The stored comment's id.
        text: The comment as written (reply lines are ignored when grouping).
        reviewer_role: e.g. "certifier"; given to the model as context.
        sheet_number: e.g. "A-501"; given to the model as context.
        target_text: e.g. "W5"; given to the model as context.
    """

    id: str
    text: str
    reviewer_role: str = "other"
    sheet_number: str | None = None
    target_text: str | None = None


@dataclass
class KnownPattern:
    """An existing pattern, as grouping sees it.

    Attributes:
        id: The pattern's id.
        key: Its title-table key, e.g. "title_block.scale"; None if it has none.
        category: e.g. "title_block".
        title: e.g. "Scale missing from the title block".
        description: What reviewers ask for.
        check: Its suggested lookup check's key, e.g. "title-scale"; None for
            a judged check.
        examples: A few of its comments' texts.
        words: The word sets of up to 30 of its comments.
    """

    id: str
    key: str | None
    category: str
    title: str
    description: str
    check: str | None
    examples: list[str] = field(default_factory=list)
    words: list[set[str]] = field(default_factory=list)


@dataclass
class Group:
    """Comments that belong to one recurring problem, new or existing.

    Attributes:
        comment_ids: The comments.
        pattern_id: The existing pattern they join; None for a new pattern.
        key: The title-table key of a new pattern, if it has one.
        title: A new pattern's title.
        description: A new pattern's description.
        category: A new pattern's category.
        check: A new pattern's suggested lookup check, e.g.
            "tag-has-schedule-row"; None for a judged check.
        rule_text: The wording of a new judged check, if known.
        origin: "ai" or "grouped".
    """

    comment_ids: list[str] = field(default_factory=list)
    pattern_id: str | None = None
    key: str | None = None
    title: str = ""
    description: str = ""
    category: str = "other"
    check: str | None = None
    rule_text: str | None = None
    origin: str = "grouped"


# ---------------------------------------------------------------------------
# What grouping needs to know
# ---------------------------------------------------------------------------


def known_patterns(session: Session, workspace_id: str) -> list[KnownPattern]:
    """Return a workspace's patterns as grouping sees them, most comments first.

    Reads every pattern of the workspace and up to 30 comments of each (a few
    hundred rows in practice); not limited beyond that.

    Args:
        session: Open database session.
        workspace_id: The workspace.

    Returns:
        One `KnownPattern` per pattern. Empty if the workspace has none.
    """
    patterns = list(
        session.exec(
            select(ReviewPattern)
            .where(ReviewPattern.workspace_id == workspace_id)
            .order_by(col(ReviewPattern.comment_count).desc(), col(ReviewPattern.id))
        )
    )
    if not patterns:
        return []
    rules = _rules(session, [p.rule_id for p in patterns if p.rule_id])
    texts: dict[str, list[str]] = {p.id: [] for p in patterns}
    rows = session.exec(
        select(ReviewComment.pattern_id, ReviewComment.text)
        .where(col(ReviewComment.pattern_id).in_(list(texts)))
        .order_by(col(ReviewComment.created_at), col(ReviewComment.id))
    ).all()
    for pattern_id, text in rows:
        if pattern_id in texts and len(texts[pattern_id]) < WORDS_PER_PATTERN:
            texts[pattern_id].append(comment_body(text))
    out = []
    for p in patterns:
        rule = rules.get(p.rule_id or "")
        out.append(
            KnownPattern(
                id=p.id,
                key=p.key,
                category=p.category,
                title=p.title,
                description=p.description,
                check=check_for_plan(rule.plan)
                if rule is not None and rule.kind == "lookup"
                else None,
                examples=texts[p.id][:3],
                words=[comment_words(t) for t in texts[p.id]],
            )
        )
    return out


def _rules(session: Session, ids: list[str]) -> dict[str, Rule]:
    if not ids:
        return {}
    return {r.id: r for r in session.exec(select(Rule).where(col(Rule.id).in_(sorted(set(ids)))))}


# ---------------------------------------------------------------------------
# Offline grouping
# ---------------------------------------------------------------------------


def _first_sentence(text: str) -> str:
    body = comment_body(text)
    first = re.split(r"(?<=[.!?])\s+", body, maxsplit=1)[0]
    first = first.rstrip(" .;:")
    if len(first) > MAX_TITLE:
        first = first[: MAX_TITLE - 1].rsplit(" ", 1)[0] + "…"
    return first[:1].upper() + first[1:]


def group_offline(comments: list[NewComment], known: list[KnownPattern]) -> list[Group]:
    """Group new comments into recurring problems without a model.

    Args:
        comments: The comments to place, in reading order.
        known: The workspace's existing patterns (`known_patterns`).

    Returns:
        Groups in the order their first comment came: each joins an existing
        pattern (`pattern_id`) or is a new one with a title, description,
        category and suggested check. Every comment is in exactly one group.
        Empty if there are no comments.
    """
    groups: list[Group] = []
    by_key: dict[str, Group] = {}
    loose: list[tuple[Group, list[set[str]], list[str]]] = []  # new groups with no table entry
    by_existing: dict[str, Group] = {}
    known_by_key = {p.key: p for p in known if p.key}
    for c in comments:
        topic = topic_for(c.text)
        if topic is not None:
            existing = known_by_key.get(topic.key)
            if existing is not None:
                group = by_existing.get(existing.id)
                if group is None:
                    group = by_existing[existing.id] = Group(pattern_id=existing.id)
                    groups.append(group)
            else:
                group = by_key.get(topic.key)
                if group is None:
                    group = by_key[topic.key] = Group(
                        key=topic.key,
                        title=topic.title,
                        description=topic.description,
                        category=topic.category,
                        check=topic.check,
                        rule_text=topic.rule_text,
                    )
                    groups.append(group)
            group.comment_ids.append(c.id)
            continue
        category = categorise(c.text)
        words = comment_words(c.text)
        best: tuple[float, KnownPattern] | None = None
        for p in known:
            if p.category != category:
                continue
            score = max((_score(words, w) for w in p.words), default=0.0)
            if score >= OVERLAP_MIN and (best is None or score > best[0]):
                best = (score, p)
        if best is not None:
            group = by_existing.get(best[1].id)
            if group is None:
                group = by_existing[best[1].id] = Group(pattern_id=best[1].id)
                groups.append(group)
            group.comment_ids.append(c.id)
            continue
        home = None
        for group, members, _texts in loose:
            if group.category == category and any(_score(words, m) >= OVERLAP_MIN for m in members):
                home = (group, members, _texts)
                break
        if home is None:
            home = (Group(category=category), [], [])
            loose.append(home)
            groups.append(home[0])
        home[0].comment_ids.append(c.id)
        home[1].append(words)
        home[2].append(c.text)
    for group, _members, texts in loose:
        shortest = min(texts, key=lambda t: len(comment_body(t)))
        group.title = _first_sentence(shortest)
        group.description = f'Reviewers have asked, for example: "{comment_body(shortest)}"'
    return groups


def _score(a: set[str], b: set[str]) -> float:
    return overlap(a, b) if len(a & b) >= SHARED_MIN else 0.0


# ---------------------------------------------------------------------------
# Writing groups
# ---------------------------------------------------------------------------


def apply_groups(session: Session, workspace_id: str, groups: list[Group]) -> list[str]:
    """Store groups: make new patterns with their checks, and point comments at them.

    Args:
        session: Open database session (flushed, not committed).
        workspace_id: The workspace every comment and pattern belongs to.
        groups: From `group_offline` or the model.

    Returns:
        The ids of the patterns touched (new or joined), counts refreshed.
        A group whose existing pattern has gone meanwhile becomes a new one.
    """
    ids = [cid for g in groups for cid in g.comment_ids]
    comments = (
        {
            c.id: c
            for c in session.exec(
                select(ReviewComment).where(
                    col(ReviewComment.id).in_(ids), ReviewComment.workspace_id == workspace_id
                )
            )
        }
        if ids
        else {}
    )
    touched: list[str] = []
    for group in groups:
        mine = [comments[cid] for cid in group.comment_ids if cid in comments]
        if not mine:
            continue
        pattern = session.get(ReviewPattern, group.pattern_id) if group.pattern_id else None
        if pattern is not None and pattern.workspace_id != workspace_id:
            pattern = None
        if pattern is None:
            pattern = _new_pattern(session, workspace_id, group, mine)
        elif not pattern.rule_id:
            topic = topic_by_key(pattern.key)
            link_check(session, pattern, topic.check if topic else None,
                       topic.rule_text if topic else None)  # fmt: skip
        for comment in mine:
            comment.pattern_id = pattern.id
            session.add(comment)
        if pattern.id not in touched:
            touched.append(pattern.id)
    session.flush()
    refresh_patterns(session, workspace_id, touched)
    return touched


def _new_pattern(
    session: Session, workspace_id: str, group: Group, comments: list[ReviewComment]
) -> ReviewPattern:
    title = (group.title or _first_sentence(min((c.text for c in comments), key=len)))[:MAX_TITLE]
    pattern = ReviewPattern(
        workspace_id=workspace_id,
        key=group.key,
        title=title,
        description=group.description[:600],
        category=group.category if group.category in PATTERN_CATEGORIES else "other",
        origin=group.origin if group.origin in ("ai", "grouped") else "grouped",
    )
    session.add(pattern)
    session.flush()
    link_check(session, pattern, group.check, group.rule_text)
    return pattern


_ABBREVIATIONS = {
    "ct": "court", "st": "street", "rd": "road", "ln": "lane", "ave": "avenue", "av": "avenue",
    "cres": "crescent", "dr": "drive", "pl": "place", "pde": "parade", "hwy": "highway",
}  # fmt: skip


def project_key(project_name: str | None, document_id: str) -> str:
    """Return a key that is the same for two spellings of one past project.

    Args:
        project_name: e.g. "3 RIDGE LANE, SAMPLEVALE" or "3 Ridge Ln".
        document_id: Used when the project is not known: each file counts as
            its own project then.

    Returns:
        e.g. "3 ridge lane" (the part before the first comma, lower case,
        "(made-up)" dropped, street abbreviations spelled out).
    """
    name = re.sub(r"\(.*?\)", " ", project_name or "").split(",")[0].lower()
    words = [_ABBREVIATIONS.get(w, w) for w in re.findall(r"[a-z0-9]+", name)]
    return " ".join(words) or f"document:{document_id}"


def refresh_patterns(
    session: Session, workspace_id: str, pattern_ids: list[str] | None = None
) -> int:
    """Recount patterns; delete those left with no comments and checks no pattern uses.

    Args:
        session: Open database session (flushed, not committed).
        workspace_id: The workspace.
        pattern_ids: The patterns to recount; None recounts every pattern of
            the workspace.

    Returns:
        How many patterns were deleted.
    """
    query = select(ReviewPattern).where(ReviewPattern.workspace_id == workspace_id)
    if pattern_ids is not None:
        if not pattern_ids:
            return 0
        query = query.where(col(ReviewPattern.id).in_(pattern_ids))
    patterns = list(session.exec(query))
    if not patterns:
        return 0
    rows = session.exec(
        select(
            ReviewComment.pattern_id,
            ReviewComment.project_name,
            ReviewComment.document_id,
            ReviewComment.reviewer_role,
        ).where(col(ReviewComment.pattern_id).in_([p.id for p in patterns]))
    ).all()
    found: dict[str, list[tuple]] = {}
    for pattern_id, project, document_id, role in rows:
        found.setdefault(pattern_id, []).append((project, document_id, role))
    deleted = 0
    for p in patterns:
        mine = found.get(p.id, [])
        if not mine:
            session.delete(p)
            deleted += 1
            continue
        roles = Counter(role for _p, _d, role in mine)
        p.comment_count = len(mine)
        p.project_count = len({project_key(project, doc) for project, doc, _r in mine})
        p.reviewer_roles = sorted(
            roles, key=lambda r: (-roles[r], REVIEWER_ROLES.index(r) if r in REVIEWER_ROLES else 99)
        )
        p.updated_at = utcnow()
        session.add(p)
    session.flush()
    if deleted:
        remove_unused_rules(session, workspace_id)
    return deleted


# ---------------------------------------------------------------------------
# REST shapes
# ---------------------------------------------------------------------------


def _iso(value) -> str | None:  # noqa: ANN001
    return value.isoformat() if value is not None else None


def comment_out(comment: ReviewComment, file_name: str) -> dict:
    """Return one comment as `ReviewCommentOut`.

    Returns:
        {id, document_id, file_name, position, number, page, sheet_number,
        sheet_title, project_name, rect, markup_kind, reviewer,
        reviewer_role, text, target_text, response, status_in_source,
        commented_at, pattern_id}.
    """
    return {
        "id": comment.id,
        "document_id": comment.document_id,
        "file_name": file_name,
        "position": comment.position,
        "number": comment.number,
        "page": comment.page,
        "sheet_number": comment.sheet_number,
        "sheet_title": comment.sheet_title,
        "project_name": comment.project_name,
        "rect": list(comment.rect) if comment.rect else None,
        "markup_kind": comment.markup_kind,
        "reviewer": comment.reviewer,
        "reviewer_role": comment.reviewer_role,
        "text": comment.text,
        "target_text": comment.target_text,
        "response": comment.response,
        "status_in_source": comment.status_in_source,
        "commented_at": _iso(comment.commented_at),
        "pattern_id": comment.pattern_id,
    }


def file_names(session: Session, document_ids: set[str]) -> dict[str, str]:
    """Return {document id: file name} for company documents."""
    if not document_ids:
        return {}
    return dict(
        session.exec(
            select(CompanyDocument.id, CompanyDocument.file_name).where(
                col(CompanyDocument.id).in_(sorted(document_ids))
            )
        ).all()
    )


def comments_out(session: Session, comments: list[ReviewComment]) -> list[dict]:
    """Return comments as `ReviewCommentOut`, in the order given (file names in one query)."""
    names = file_names(session, {c.document_id for c in comments})
    return [comment_out(c, names.get(c.document_id, "")) for c in comments]


def _examples(comments: list[ReviewComment]) -> list[ReviewComment]:
    # Up to three, from as many different reviewers (then files) as there are.
    def newest_first(c: ReviewComment) -> tuple:
        stamp = c.commented_at.timestamp() if c.commented_at else 0.0
        return (c.commented_at is None, -stamp, c.document_id, c.position)

    ordered = sorted(comments, key=newest_first)
    picked: list[ReviewComment] = []
    for seen_by in (lambda c: c.reviewer, lambda c: c.document_id, lambda c: c.id):
        seen = {seen_by(c) for c in picked}
        for c in ordered:
            if len(picked) >= MAX_EXAMPLES:
                return picked
            if c not in picked and seen_by(c) not in seen:
                picked.append(c)
                seen.add(seen_by(c))
    return picked


def patterns_out(session: Session, patterns: list[ReviewPattern]) -> list[dict]:
    """Return patterns as `ReviewPatternOut`, in the order given.

    Reads all comments of the patterns given (to pick examples and list
    files); not limited, so a workspace with thousands of comments sends a
    large query.

    Returns:
        One dict per pattern: {id, key, title, description, category,
        comment_count, project_count, reviewer_roles, origin, check:
        {rule_id, kind, enabled} | None, examples: [ReviewCommentOut] (up to
        3, varied reviewers, newest first), documents: [{id, file_name}],
        created_at, updated_at}.
    """
    if not patterns:
        return []
    rules = _rules(session, [p.rule_id for p in patterns if p.rule_id])
    comments = list(
        session.exec(
            select(ReviewComment).where(col(ReviewComment.pattern_id).in_([p.id for p in patterns]))
        )
    )
    by_pattern: dict[str, list[ReviewComment]] = {}
    for c in comments:
        by_pattern.setdefault(c.pattern_id or "", []).append(c)
    names = file_names(session, {c.document_id for c in comments})
    out = []
    for p in patterns:
        mine = by_pattern.get(p.id, [])
        rule = rules.get(p.rule_id or "")
        docs = sorted({c.document_id for c in mine}, key=lambda d: names.get(d, ""))
        out.append(
            {
                "id": p.id,
                "key": p.key,
                "title": p.title,
                "description": p.description,
                "category": p.category,
                "comment_count": p.comment_count,
                "project_count": p.project_count,
                "reviewer_roles": list(p.reviewer_roles or []),
                "origin": p.origin,
                "check": (
                    {
                        "rule_id": rule.id,
                        "kind": rule.kind,
                        "enabled": rule.enabled and rule.confirmed,
                    }
                    if rule is not None
                    else None
                ),
                "examples": [comment_out(c, names.get(c.document_id, "")) for c in _examples(mine)],
                "documents": [{"id": d, "file_name": names.get(d, "")} for d in docs],
                "created_at": _iso(p.created_at),
                "updated_at": _iso(p.updated_at),
            }
        )
    return out


def workspace_patterns(session: Session, workspace_id: str) -> list[ReviewPattern]:
    """Return a workspace's patterns, most comments first (then most projects, then title)."""
    return list(
        session.exec(
            select(ReviewPattern)
            .where(ReviewPattern.workspace_id == workspace_id)
            .order_by(
                col(ReviewPattern.comment_count).desc(),
                col(ReviewPattern.project_count).desc(),
                col(ReviewPattern.title),
                col(ReviewPattern.id),
            )
        )
    )
