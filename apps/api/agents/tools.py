"""The tools agents can use, and the one function that runs them (design.md 8.3).

Server tools run in the API and return JSON results; drawing and document
text inside a result is always under a `quoted_text` key, as data (R21.5).
Browser tools are fire-and-forget (contract B2): the server resolves element
ids to a sheet revision and boxes in page points, emits TOOL_CALL_START /
ARGS / END with the resolved `*Args` (types.ts), and carries on.

Safety comes from this list, not from instructions (design.md 17 #7):
    - No tool edits or deletes a sheet, a revision, an element or a link.
    - No tool changes or deletes a finding authored by a person.
    - No tool sends anything outside the system (R18.5).
Each `ToolSpec.writes` names the tables a tool may write; tests assert the
list above on it (P4, P5). `execute_tool()` refuses any tool that the
acting agent's definition does not list (R13.4).

Every agent runs on Pydantic AI (`agents/factory.py`): each tool an agent's
definition lists is registered with it from this registry, and its calls come
back here. In the chat, a tool call is shown as TOOL_CALL_* events. A
reviewer works in the background during a review, so its calls are shown as
`agent.step` events on its work card instead; four tools exist only there
(`run_rule_checks`, `judge_rule`, `check_revisions`, `raise_issue`) and do
their work through the reviewer's session in `agents/review.py`.

Three tools read the workspace's company knowledge as the project uses it
(`knowledge/company_context.py`, `knowledge/past_reviews.py`):
`search_company_knowledge` (passages of requirements and comments of past
reviews, with the entities they mention), `company_context` (what is known
about a tag, element type or product, and what past reviews raised about
it) and `past_review_patterns` (the recurring problems past reviewers flag,
with example comments as they wrote them). Only sources switched on for the
project are read; rejected entities never appear; every quote is at most
300 characters with where it came from. In the chat their citations go out
as `knowledge.cited` events whose hits have `source_kind`
"company_document" (a passage), "company_entity" or "review_comment".
"""

from __future__ import annotations

import inspect
import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session, select

from agents.config import ActionNotAllowed, AgentConfig, ensure_allowed, get_agent
from agents.events import EventSink
from checks.notices import draft_notice_from_findings, notice_out
from db import session_scope
from index.models import Finding, Notice, SheetRevision, View
from knowledge.company_context import ENTITY_TYPES as COMPANY_ENTITY_TYPES
from rules.dsl import El, ProjectIndex

log = logging.getLogger("drc.tools")

PT_TO_MM = 25.4 / 72.0


@dataclass
class TurnContext:
    """What a tool needs to know about the current chat turn.

    Attributes:
        project_id: The project.
        visitor_id: The browser's random visitor id (for the run limit).
        display_name: The user's display name.
        included_agent_ids: Reviewers the user included in reviews.
        canvas: The canvas state sent with the message (`CanvasContext`).
        sink: Where events go.
        agent: The agent the tools act for: the coordinator in the chat, a
            reviewer during a review run.
        last_review: The latest review outcome in this turn, if any.
        last_cross: The latest cross-discipline result in this turn, if any.
        review: For a reviewer during a review run, its session
            (`agents.review.ReviewerSession`): the run's checks and issues,
            and where its steps go. None in the chat.
    """

    project_id: str
    sink: EventSink
    agent: AgentConfig
    visitor_id: str | None = None
    display_name: str = ""
    included_agent_ids: list[str] = field(default_factory=list)
    canvas: dict = field(default_factory=dict)
    last_review: Any = None
    last_cross: dict | None = None
    review: Any = None


@dataclass(frozen=True)
class ToolSpec:
    """One tool: its schema for the model, its handler and what it may write.

    Attributes:
        name: e.g. "query_elements".
        kind: "server" or "browser".
        description: What it does, for the model.
        parameters: JSON schema of its arguments.
        handler: Server tools: returns the result. Browser tools: returns a
            list of resolved argument dicts, one tool call each.
        writes: Tables the tool may write, e.g. {"finding", "run"}.
    """

    name: str
    kind: str
    description: str
    parameters: dict
    handler: Callable[..., Any]
    writes: frozenset[str] = frozenset()


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": required or [],
        "additionalProperties": False,
    }


_STR = {"type": "string"}
_STRS = {"type": "array", "items": {"type": "string"}}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def current_revision(session: Session, project_id: str, sheet_number: str) -> SheetRevision | None:
    """Return the current revision of a sheet by number, e.g. "A-101"; None if unknown."""
    index = ProjectIndex.load(session, project_id)
    for rev_id, info in index.sheets.items():
        if info.sheet_number.upper() == sheet_number.strip().upper():
            return session.get(SheetRevision, rev_id)
    return None


def compact(index: ProjectIndex, el: El) -> dict:
    """Return an element for a tool result; its text is quoted data."""
    out: dict[str, Any] = {
        "id": el.id,
        "type": el.type,
        "tag": el.mark,
        "kind": index.tag_kind_of(el)
        if el.type == "tag"
        else (index.row_kind(el) if el.type == "schedule_row" else None),
        "sheet_number": index.sheet_number(el.revision_id),
        "sheet_revision_id": el.revision_id,
        "bbox_pt": el.bbox_pt,
        "attributes": {k: v for k, v in el.attributes.items() if k != "text"},
    }
    if el.body_text:
        out["quoted_text"] = el.body_text[:500]
    return out


def find_tag(index: ProjectIndex, tag: str) -> list[El]:
    """Return drawn tags (not marks inside schedules) with a tag, plan sheets first."""
    t = tag.strip().upper()
    tags = [e for e in index.all_of_type("tag") if e.mark == t and not index.in_schedule(e)]
    return sorted(tags, key=lambda e: index.sheet_number(e.revision_id))


def schedule_rows_for(index: ProjectIndex, tag: str) -> list[El]:
    """Return schedule rows whose mark is the tag, e.g. the W3 row on A-501."""
    t = tag.strip().upper()
    return [r for r in index.all_of_type("schedule_row") if r.mark == t]


def view_scale(session: Session, revision_id: str, point: tuple[float, float]) -> float | None:
    """Return the scale denominator of the view containing a point; None if not set."""
    views = [
        v
        for v in session.exec(select(View).where(View.sheet_revision_id == revision_id))
        if v.scale_denominator
    ]
    for v in views:
        b = v.bbox_pt or []
        if len(b) == 4 and b[0] <= point[0] <= b[2] and b[1] <= point[1] <= b[3]:
            return v.scale_denominator
    # A point outside every view box falls back to the sheet's first scaled view.
    return views[0].scale_denominator if views else None


def dimension_points(el: El) -> list[list[float]]:
    """Return a dimension's two end points in page points."""
    pts = el.attributes.get("end_points_pt")
    if isinstance(pts, list) and len(pts) == 2:
        return [list(map(float, pts[0])), list(map(float, pts[1]))]
    x0, y0, x1, y1 = el.bbox_pt
    if (x1 - x0) >= (y1 - y0):
        ym = (y0 + y1) / 2
        return [[x0, ym], [x1, ym]]
    xm = (x0 + x1) / 2
    return [[xm, y0], [xm, y1]]


def measure_dimension(session: Session, el: El) -> dict:
    """Measure a dimension on the sheet: distance and components in mm.

    Args:
        session: Open database session.
        el: A dimension element.

    Returns:
        {"sheet_revision_id", "points_pt", "distance_mm", "dx_mm", "dy_mm",
        "dimension_text_mm"}; distances are None when the sheet has no scale.
    """
    p1, p2 = dimension_points(el)
    scale = view_scale(session, el.revision_id, ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2))
    dx_pt, dy_pt = p2[0] - p1[0], p2[1] - p1[1]
    factor = PT_TO_MM * scale if scale else None
    return {
        "sheet_revision_id": el.revision_id,
        "points_pt": [p1, p2],
        "distance_mm": round(math.hypot(dx_pt, dy_pt) * factor, 1) if factor else None,
        "dx_mm": round(abs(dx_pt) * factor, 1) if factor else None,
        "dy_mm": round(abs(dy_pt) * factor, 1) if factor else None,
        "dimension_text_mm": el.attributes.get("value_mm"),
    }


def dimension_for_tag(index: ProjectIndex, tag: El) -> El | None:
    """Return the dimension measuring a tagged element, if any."""
    dims = index.linked(tag.id, "dimension_of", "in")
    if not dims:
        dims = [
            d
            for d in index.of_type(tag.revision_id, "dimension")
            if str(d.attributes.get("related_tag") or "").upper() == (tag.mark or "")
        ]
    return dims[0] if dims else None


# ---------------------------------------------------------------------------
# Server tools
# ---------------------------------------------------------------------------


def _t_query_elements(
    ctx: TurnContext,
    type: str | None = None,  # noqa: A002 - the model's argument name
    tag: str | None = None,
    sheet_number: str | None = None,
    discipline: str | None = None,
    limit: int = 40,
) -> dict:
    with session_scope() as session:
        index = ProjectIndex.load(session, ctx.project_id)
    found = []
    for el in index.elements.values():
        if type and el.type != type:
            continue
        if tag and el.mark != tag.strip().upper():
            continue
        if (
            sheet_number
            and index.sheet_number(el.revision_id).upper() != sheet_number.strip().upper()
        ):
            continue
        if discipline and index.sheets[el.revision_id].discipline != discipline:
            continue
        found.append(el)
    found.sort(key=lambda e: (index.sheet_number(e.revision_id), e.type, e.mark or ""))
    return {
        "count": len(found),
        "elements": [compact(index, e) for e in found[: max(1, min(limit, 100))]],
    }


def _t_get_schedule(
    ctx: TurnContext, sheet_number: str | None = None, kind: str | None = None
) -> dict:
    with session_scope() as session:
        index = ProjectIndex.load(session, ctx.project_id)
    rows = []
    for r in index.all_of_type("schedule_row"):
        if (
            sheet_number
            and index.sheet_number(r.revision_id).upper() != sheet_number.strip().upper()
        ):
            continue
        if kind and index.row_kind(r) != kind:
            continue
        rows.append(compact(index, r))
    rows.sort(key=lambda x: (x["sheet_number"], x["kind"] or "", x["tag"] or ""))
    return {"count": len(rows), "rows": rows}


def _t_get_sheet_text(ctx: TurnContext, sheet_number: str) -> dict:
    with session_scope() as session:
        index = ProjectIndex.load(session, ctx.project_id)
    rev = next(
        (
            r
            for r, i in index.sheets.items()
            if i.sheet_number.upper() == sheet_number.strip().upper()
        ),
        None,
    )
    if rev is None:
        return {"error": f"no current sheet {sheet_number}"}
    title = {
        str(e.attributes.get("field")): {
            "quoted_text": str(e.attributes.get("value") or e.text or "")
        }
        for e in index.of_type(rev, "title_field")
    }
    notes = [{"id": n.id, "quoted_text": n.body_text[:2000]} for n in index.of_type(rev, "note")]
    return {"sheet_number": index.sheet_number(rev), "title_block": title, "notes": notes}


def _t_measure(
    ctx: TurnContext,
    element_id: str | None = None,
    from_element_id: str | None = None,
    to_element_id: str | None = None,
    tag: str | None = None,
) -> dict:
    with session_scope() as session:
        index = ProjectIndex.load(session, ctx.project_id)
        if tag and not element_id:
            tags = find_tag(index, tag)
            dim = dimension_for_tag(index, tags[0]) if tags else None
            if dim is None:
                return {"error": f"no dimension found for {tag}"}
            element_id = dim.id
        if element_id:
            el = index.elements.get(element_id)
            if el is None or el.type != "dimension":
                return {"error": "element_id must be a dimension on a current sheet"}
            return measure_dimension(session, el)
    a, b = index.elements.get(from_element_id or ""), index.elements.get(to_element_id or "")
    if a is None or b is None:
        return {"error": "give a dimension element_id, a tag, or two element ids"}
    if not a.position_mm or not b.position_mm:
        return {"error": "one of the sheets has no scale set, so world positions are unknown"}
    dx, dy = b.position_mm[0] - a.position_mm[0], b.position_mm[1] - a.position_mm[1]
    return {
        "distance_mm": round(math.hypot(dx, dy), 1),
        "dx_mm": round(abs(dx), 1),
        "dy_mm": round(abs(dy), 1),
    }


def _t_compare_revisions(
    ctx: TurnContext,
    sheet_number: str,
    from_revision: str | None = None,
    to_revision: str | None = None,
) -> dict:
    from checks.cross_discipline import previous_revision
    from index.diff import compare_revisions

    with session_scope() as session:
        new = current_revision(session, ctx.project_id, sheet_number)
        if new is None:
            return {"error": f"no current sheet {sheet_number}"}
        revs = list(
            session.exec(select(SheetRevision).where(SheetRevision.sheet_id == new.sheet_id))
        )
        if to_revision:
            new = next((r for r in revs if (r.revision or "").upper() == to_revision.upper()), new)
        old = (
            next((r for r in revs if (r.revision or "").upper() == from_revision.upper()), None)
            if from_revision
            else previous_revision(session, new)
        )
        if old is None:
            return {"error": f"{sheet_number} has no earlier revision to compare with"}
        return compare_revisions(session, new.id, old.id).to_dict()


def _t_find_linked(ctx: TurnContext, element_id: str | None = None, tag: str | None = None) -> dict:
    with session_scope() as session:
        index = ProjectIndex.load(session, ctx.project_id)
    starts = [index.elements[element_id]] if element_id and element_id in index.elements else []
    if tag:
        starts += find_tag(index, tag) + schedule_rows_for(index, tag)
    if not starts:
        return {"error": "element not found on a current sheet"}
    links = []
    for s in starts:
        for li in index.links_out.get(s.id, []) + index.links_in.get(s.id, []):
            other = index.elements[li.to_id if li.from_id == s.id else li.from_id]
            links.append(
                {
                    "from": compact(index, s),
                    "kind": li.kind,
                    "basis": li.basis,
                    "confidence": li.confidence,
                    "direction": "out" if li.from_id == s.id else "in",
                    "element": compact(index, other),
                }
            )
    return {"count": len(links), "links": links}


async def _t_start_review(
    ctx: TurnContext,
    agent_ids: list[str] | None = None,
    sheet_numbers: list[str] | None = None,
    discipline: str | None = None,
) -> dict:
    from agents.review import RateLimited, check_rate_limit, run_review

    with session_scope() as session:
        try:
            check_rate_limit(session, ctx.visitor_id)
        except RateLimited as exc:
            return {"error": "run limit reached", "resets_at": exc.reset_at.isoformat()}
    scope: dict = {}
    if sheet_numbers:
        scope["sheet_numbers"] = sheet_numbers
    if discipline:
        scope["disciplines"] = [discipline]
    agents = agent_ids or ctx.included_agent_ids or None
    outcome = await run_review(ctx.project_id, agents, scope, ctx.sink, ctx.visitor_id)
    ctx.last_review = outcome
    r = outcome.report
    out = {
        "run_id": outcome.run_id,
        "findings": len(outcome.findings),
        "new_findings": outcome.new_count,
        "first_findings": [{"id": f["id"], "title": f["title"]} for f in outcome.findings[:8]],
        "scope_statement": r.get("scope_statement"),
        "not_completed": len(r.get("not_completed", [])),
        "not_run": r.get("not_run", []),
        # Company checks that are off were not run; a person switches them on
        # in Company knowledge > Requirements. Nobody needs to "confirm" them.
        "company_checks_off": outcome.unconfirmed_rules,
    }
    if r.get("agent_reports"):
        # What each reviewer agent said when it finished (online reviews only).
        out["reviewer_reports"] = [
            {"agent_id": agent_id, "status": rep.get("status"), "summary": rep.get("summary")}
            for agent_id, rep in r["agent_reports"].items()
        ]
    return out


def _t_list_findings(
    ctx: TurnContext,
    status: str | None = None,
    agent_id: str | None = None,
    sheet_number: str | None = None,
    limit: int = 30,
) -> dict:
    from rules.findings_store import sheet_numbers_by_revision

    with session_scope() as session:
        query = select(Finding).where(Finding.project_id == ctx.project_id)
        if status:
            query = query.where(Finding.status == status)
        if agent_id:
            query = query.where(Finding.author_id == agent_id)
        rows = list(session.exec(query.order_by(Finding.created_at.desc())))  # type: ignore[attr-defined]
        numbers = sheet_numbers_by_revision(
            session, {e["sheet_revision_id"] for f in rows for e in f.evidence or []}
        )
        out = []
        for f in rows:
            sheets = sorted(
                {numbers.get(e["sheet_revision_id"], "") for e in f.evidence or []} - {""}
            )
            if sheet_number and sheet_number.upper() not in [s.upper() for s in sheets]:
                continue
            out.append(
                {
                    "id": f.id,
                    "number": f.number,
                    "title": f.title,
                    "status": f.status,
                    "author": f.author_id,
                    "assignee": f.assignee,
                    "sheets": sheets,
                    "confidence": f.confidence,
                    "rule_key": f.rule_key,
                }
            )
    return {"count": len(out), "findings": out[: max(1, min(limit, 100))]}


def _t_draft_notice(
    ctx: TurnContext, finding_ids: list[str], to_discipline: str = "structural"
) -> dict:
    with session_scope() as session:
        try:
            notice = draft_notice_from_findings(session, ctx.project_id, finding_ids, to_discipline)
        except ValueError as exc:
            return {"error": str(exc)}
        out = notice_out(notice)
    ctx.sink.custom("notice.drafted", out)
    return {"notice": out}


def _cross_step(ctx: TurnContext, step: str, label: str, done: bool, detail: str = "") -> None:
    cfg = get_agent("cross-discipline")
    ctx.sink.custom(
        "agent.step",
        {
            "runId": None,
            "agentId": cfg.id,
            "agentName": cfg.name,
            "colour": cfg.colour,
            "step": step,
            "label": label,
            "status": "done" if done else "started",
            "detail": detail or None,
        },
    )


def _t_run_cross_discipline(ctx: TurnContext, sheet_numbers: list[str] | None = None) -> dict:
    from checks.cross_discipline import previous_revision, run_cross_discipline_check

    _cross_step(ctx, "compare", "Compare revisions", done=False)
    with session_scope() as session:
        before = set(session.exec(select(Finding.id).where(Finding.project_id == ctx.project_id)))
        index = ProjectIndex.load(session, ctx.project_id)
        wanted = {n.upper() for n in sheet_numbers or []}
        revs = []
        for rev_id, info in index.sheets.items():
            if wanted and info.sheet_number.upper() not in wanted:
                continue
            rev = session.get(SheetRevision, rev_id)
            if rev is not None and previous_revision(session, rev) is not None:
                revs.append(rev_id)
        result = run_cross_discipline_check(session, ctx.project_id, revs, ctx.visitor_id)
    ctx.last_cross = result
    changed = [f"{c['sheet_number']} rev {c['new_revision']}" for c in result["changes"]]
    _cross_step(
        ctx,
        "compare",
        "Compare revisions",
        done=True,
        detail=", ".join(changed) if changed else "no sheet has a newer revision",
    )
    _cross_step(
        ctx,
        "links",
        "Follow links to structural sheets",
        done=True,
        detail=f"{len(result['findings'])} issue(s), {len(result['notices'])} notice(s) drafted",
    )
    if result["changes"]:
        ctx.sink.custom("changes.detected", result["changes"])
    for f in result["findings"]:
        ctx.sink.custom("finding.updated" if f["id"] in before else "finding.created", f)
    for n in result["notices"]:
        ctx.sink.custom("notice.drafted", n)
    return {
        "run_id": result["run_id"],
        "message": result["message"],
        "findings": [
            {"id": f["id"], "number": f.get("number"), "title": f["title"], "kind": f["kind"]}
            for f in result["findings"]
        ],
        "notices": [{"id": n["id"], "subject": n["subject"]} for n in result["notices"]],
        "changed_sheets": [
            f"{c['sheet_number']} rev {c['new_revision']}" for c in result["changes"]
        ],
    }


def _t_search_knowledge(
    ctx: TurnContext, query: str, scope: str = "project", kinds: list[str] | None = None
) -> dict:
    from index.models import Project
    from knowledge.graph import path_text
    from knowledge.search import search

    with session_scope() as session:
        project = session.get(Project, ctx.project_id)
        wide = scope == "workspace" and project is not None and bool(project.workspace_id)
        where = {"workspace_id": project.workspace_id} if wide else {"project_id": ctx.project_id}
        answer = search(session, query, limit=6, kinds=kinds or None, **where)
    hits = answer["hits"]
    if ctx.review is None:
        # The chat shows these as citation chips under the reply (contract-v2);
        # a reviewer's searches show on its work card instead.
        ctx.sink.custom("knowledge.cited", {"query": answer["query"], "hits": hits[:5]})
    out = []
    for h in hits:
        item: dict[str, Any] = {
            "source": h["title"],
            "kind": h["source_kind"],
            "found_by": h["via"],
            "quoted_text": h["text"],
        }
        if h["path"]:
            item["linked_through"] = path_text(h["path"])
        if h["sheet_number"]:
            item["sheet_number"] = h["sheet_number"]
        if wide and h["project_name"] and h["project_id"] != ctx.project_id:
            item["project"] = h["project_name"]  # named only for the practice's other projects
        if h["source_kind"] == "element":
            item["element_id"] = h["source_id"]
        elif h["source_kind"] == "issue":
            item["finding_id"] = h["source_id"]
            item["issue_number"] = h["meta"].get("issue_number")
            item["status"] = h["meta"].get("status")
            if h["meta"].get("ending"):
                item["outcome"] = h["meta"]["ending"]  # how it ended, once closed
        out.append(item)
    return {
        "scope": "workspace" if wide else "project",
        "count": len(out),
        "hits": out,
        "note": "Name the sources you use. Nothing found means nothing is stored about it, "
        "not that it does not exist.",
    }


def _cite(ctx: TurnContext, query: str, hits: list[dict]) -> None:
    # The chat shows company citations as chips under the reply; a reviewer's
    # show on its work card, and the ones it attaches on the issue itself.
    if ctx.review is None:
        ctx.sink.custom("knowledge.cited", {"query": query, "hits": hits})


def _t_search_company_knowledge(
    ctx: TurnContext, query: str, types: list[str] | None = None
) -> dict:
    from knowledge.company_context import search_company

    with session_scope() as session:
        answer = search_company(session, ctx.project_id, query, types)
    _cite(ctx, answer["query"], answer["cited"])
    return answer["result"]


def _t_company_context(ctx: TurnContext, subject: str) -> dict:
    from knowledge.company_context import citation_hit, company_context
    from knowledge.past_reviews import VOICE_NOTE, PastReviews

    with session_scope() as session:
        answer = company_context(session, ctx.project_id, subject)
        result, cited = answer["result"], list(answer["cited"])
        # What past reviews raised about it, and how the reviewers wrote it.
        past = PastReviews(session, ctx.project_id)
        raised = [past.pattern_item(p, examples=2) for p in past.patterns_for(subject, limit=2)]
        # Right after what it matched, so a long result is cut in the groups, not here.
        at = list(result).index("matched") + 1
        items = list(result.items())
        result = dict([*items[:at], ("raised_before", raised), *items[at:]])
        result["count"] += len(raised)
        if raised:
            result["note"] += " " + VOICE_NOTE
        examples = [past.comments[e["comment_id"]] for p in raised for e in p["examples"]]
        cited += [citation_hit(past.citation(c), len(cited) + i) for i, c in enumerate(examples)]
    _cite(ctx, result["subject"], cited[:MAX_CITED_HITS])
    return result


MAX_CITED_HITS = 8  # hits in one knowledge.cited event


def _t_past_review_patterns(
    ctx: TurnContext, subject: str | None = None, role: str | None = None
) -> dict:
    from knowledge.company_context import citation_hit
    from knowledge.past_reviews import VOICE_NOTE, PastReviews, role_of

    with session_scope() as session:
        past = PastReviews(session, ctx.project_id)
        found = past.patterns_for(subject, role)  # ValueError for an unknown role
        items = [past.pattern_item(p) for p in found]
        examples = [past.comments[e["comment_id"]] for p in items for e in p["examples"][:2]]
        hits = [citation_hit(past.citation(c), i) for i, c in enumerate(examples)]
    asked = " ".join(x for x in (role or "", subject or "") if x).strip()
    _cite(ctx, asked or "past review patterns", hits[:MAX_CITED_HITS])
    return {
        "subject": " ".join((subject or "").split()) or None,
        "role": role_of(role) if role else None,
        "count": len(items),
        "patterns_in_all": len(past.patterns),
        "patterns": items,
        "note": VOICE_NOTE
        + " 'raised' counts the comments, 'projects' the jobs they came from. Nothing found "
        "means no past review this project uses has comments like it.",
    }


def _t_explain_links(
    ctx: TurnContext, tag: str | None = None, element_id: str | None = None, hops: int = 2
) -> dict:
    from knowledge.graph import path_text, walk_from

    with session_scope() as session:
        try:
            graph, starts, reached, edges = walk_from(
                session, ctx.project_id, element_id=element_id, tag=tag, hops=hops
            )
        except LookupError:
            return {"error": "element not found in this project"}
        if not starts:
            return {"error": f"no element tagged {tag} on a current sheet"}
        labels = {node_id: r.node.path_label for node_id, r in reached.items()}
        links = [
            {
                "from": labels.get(e.source, ""),
                "relation": e.relation,
                "to": labels.get(e.target, ""),
                "basis": e.basis,
                "confidence": e.confidence,
            }
            for e in edges
            if e.relation != "on_sheet"
        ]
        things = []
        for r in reached.values():
            if r.node.kind == "sheet":
                continue
            steps = graph.path_steps(r.path)
            things.append(
                {
                    "id": r.node.id,
                    "kind": r.node.kind,
                    "label": r.node.path_label,
                    "steps_away": r.hops,
                    "how": path_text(steps),
                    # The relation that reached it, in its true direction.
                    "linked_by": steps[-1] if steps else None,
                }
            )
    return {
        "center": labels[starts[0]],
        "count": len(links),
        "links": links,
        "reached": things,
        "element_ids": [t["id"] for t in things if t["kind"] == "element"][:20],
    }


# ---------------------------------------------------------------------------
# Reviewer tools: they act inside one review run, through the reviewer's session
# ---------------------------------------------------------------------------


def _session(ctx: TurnContext) -> Any:
    if ctx.review is None:
        raise ValueError("this tool works only inside a review run")
    return ctx.review


async def _t_run_rule_checks(ctx: TurnContext, rule_keys: list[str] | None = None) -> dict:
    return await _session(ctx).run_rule_checks(rule_keys)


async def _t_judge_rule(
    ctx: TurnContext, rule_key: str, sheet_numbers: list[str] | None = None
) -> dict:
    return await _session(ctx).judge_rule(rule_key, sheet_numbers)


async def _t_check_revisions(ctx: TurnContext) -> dict:
    return await _session(ctx).check_revisions()


def _t_raise_issue(
    ctx: TurnContext,
    title: str,
    explanation: str,
    evidence_element_ids: list[str],
    next_step: str,
    rule_key: str | None = None,
    company_entity_ids: list[str] | None = None,
) -> dict:
    return _session(ctx).raise_issue(
        title, explanation, evidence_element_ids, next_step, rule_key, company_entity_ids
    )


# ---------------------------------------------------------------------------
# Browser tools: resolve to the `*Args` the canvas expects
# ---------------------------------------------------------------------------


def _b_canvas_go_to(
    ctx: TurnContext,
    sheet_number: str | None = None,
    element_id: str | None = None,
    finding_id: str | None = None,
    sheet_revision_id: str | None = None,
    tag: str | None = None,
    label: str | None = None,
) -> list[dict]:
    with session_scope() as session:
        if finding_id:
            f = session.get(Finding, finding_id)
            if f is None or f.project_id != ctx.project_id or not f.evidence:
                raise ValueError("finding not found")
            ev = f.evidence[0]
            return [
                {
                    "sheetRevisionId": ev["sheet_revision_id"],
                    "bboxPt": ev.get("bbox_pt"),
                    "label": label or f.title,
                }
            ]
        index = ProjectIndex.load(session, ctx.project_id)
        if tag and not element_id:
            tags = find_tag(index, tag) or schedule_rows_for(index, tag)
            if not tags:
                raise ValueError(f"no element tagged {tag}")
            element_id = tags[0].id
        if element_id:
            el = index.elements.get(element_id)
            if el is None:
                raise ValueError("element not found on a current sheet")
            return [
                {"sheetRevisionId": el.revision_id, "bboxPt": el.bbox_pt, "label": label or el.mark}
            ]
        if sheet_number:
            rev = current_revision(session, ctx.project_id, sheet_number)
            if rev is None:
                raise ValueError(f"no sheet {sheet_number}")
            return [
                {"sheetRevisionId": rev.id, "bboxPt": None, "label": label or sheet_number.upper()}
            ]
        if sheet_revision_id:
            return [{"sheetRevisionId": sheet_revision_id, "bboxPt": None, "label": label}]
    raise ValueError("give a sheet number, element id, tag or finding id")


def _b_canvas_highlight(
    ctx: TurnContext,
    element_ids: list[str] | None = None,
    tags: list[str] | None = None,
    label: str | None = None,
    colour: str | None = None,
) -> list[dict]:
    with session_scope() as session:
        index = ProjectIndex.load(session, ctx.project_id)
    els = [index.elements[i] for i in element_ids or [] if i in index.elements]
    for t in tags or []:
        els += find_tag(index, t) + schedule_rows_for(index, t)
    if not els:
        raise ValueError("nothing to highlight on a current sheet")
    by_rev: dict[str, list[El]] = {}
    for e in els:
        if e.id not in {x.id for x in by_rev.get(e.revision_id, [])}:
            by_rev.setdefault(e.revision_id, []).append(e)
    return [
        {
            "sheetRevisionId": rev,
            "items": [{"elementId": e.id, "bboxPt": e.bbox_pt, "label": e.mark} for e in items],
            "colour": colour or ctx.agent.colour,
            "label": label,
        }
        for rev, items in by_rev.items()
    ]


def _b_canvas_clear_highlights(ctx: TurnContext) -> list[dict]:
    return [{}]


def _b_canvas_set_layers(
    ctx: TurnContext,
    sheet_number: str | None = None,
    layers: dict | None = None,
    overlays: dict | None = None,
) -> list[dict]:
    rev_id = None
    if sheet_number:
        with session_scope() as session:
            rev = current_revision(session, ctx.project_id, sheet_number)
            rev_id = rev.id if rev else None
    allowed = {"pins", "highlights", "measurements", "changes"}
    return [
        {
            "sheetRevisionId": rev_id,
            "layers": {str(k): bool(v) for k, v in (layers or {}).items()},
            "overlays": {k: bool(v) for k, v in (overlays or {}).items() if k in allowed},
        }
    ]


def _b_canvas_overlay(
    ctx: TurnContext, base_sheet_number: str, other_sheet_number: str
) -> list[dict]:
    from index.alignment import compute_alignment

    with session_scope() as session:
        base = current_revision(session, ctx.project_id, base_sheet_number)
        other = current_revision(session, ctx.project_id, other_sheet_number)
        if base is None or other is None:
            raise ValueError("both sheets must be in the project")
        base_id, other_id = base.id, other.id
        alignment = compute_alignment(session, base_id, other_id)
    return [
        {
            "baseSheetRevisionId": base_id,
            "otherSheetRevisionId": other_id,
            "alignment": alignment.to_dict(),
        }
    ]


def _b_canvas_show_measure(
    ctx: TurnContext, element_id: str | None = None, tag: str | None = None
) -> list[dict]:
    with session_scope() as session:
        index = ProjectIndex.load(session, ctx.project_id)
        dim = index.elements.get(element_id or "")
        if dim is None and tag:
            tags = find_tag(index, tag)
            dim = dimension_for_tag(index, tags[0]) if tags else None
        if dim is None or dim.type != "dimension":
            raise ValueError("no dimension to show")
        m = measure_dimension(session, dim)
    if m["distance_mm"] is None:
        raise ValueError("the sheet has no scale set, so it cannot be measured")
    return [
        {
            "sheetRevisionId": m["sheet_revision_id"],
            "pointsPt": m["points_pt"],
            "distanceMm": m["distance_mm"],
            "dxMm": m["dx_mm"],
            "dyMm": m["dy_mm"],
        }
    ]


def _b_notice_review(ctx: TurnContext, notice_id: str) -> list[dict]:
    with session_scope() as session:
        notice = session.get(Notice, notice_id)
        if notice is None or notice.project_id != ctx.project_id:
            raise ValueError("notice not found")
        return [{"notice": notice_out(notice)}]


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_RUN_WRITES = frozenset({"run", "checkresult", "finding", "llmcall", "notice"})

TOOLS: dict[str, ToolSpec] = {
    t.name: t
    for t in [
        ToolSpec(
            "query_elements",
            "server",
            "Find elements (tags, schedule rows, dimensions, references, notes, title fields, "
            "gridlines) "
            "on the current sheets by type, tag, sheet number or discipline.",
            _obj(
                {
                    "type": _STR,
                    "tag": _STR,
                    "sheet_number": _STR,
                    "discipline": _STR,
                    "limit": {"type": "integer"},
                }
            ),
            _t_query_elements,
        ),
        ToolSpec(
            "get_schedule",
            "server",
            "Return schedule rows, optionally for one sheet or kind (window, door, lintel).",
            _obj({"sheet_number": _STR, "kind": _STR}),
            _t_get_schedule,
        ),
        ToolSpec(
            "get_sheet_text",
            "server",
            "Return a sheet's title block and notes (quoted drawing text).",
            _obj({"sheet_number": _STR}, ["sheet_number"]),
            _t_get_sheet_text,
        ),
        ToolSpec(
            "measure",
            "server",
            "Measure a dimension (element_id or tag of the dimensioned element) or the distance "
            "between two elements, in millimetres.",
            _obj({"element_id": _STR, "tag": _STR, "from_element_id": _STR, "to_element_id": _STR}),
            _t_measure,
        ),
        ToolSpec(
            "compare_revisions",
            "server",
            "List what changed between two revisions of a sheet (default: current vs the one "
            "before).",
            _obj(
                {"sheet_number": _STR, "from_revision": _STR, "to_revision": _STR}, ["sheet_number"]
            ),
            _t_compare_revisions,
        ),
        ToolSpec(
            "find_linked",
            "server",
            "Return elements linked to an element or tag (schedule rows, dimensions, structural "
            "elements).",
            _obj({"element_id": _STR, "tag": _STR}),
            _t_find_linked,
        ),
        ToolSpec(
            "start_review",
            "server",
            "Start a review run with reviewer agents over the project or some sheets. Findings "
            "stream "
            "to the canvas while it runs; returns a summary and the scope checked.",
            _obj({"agent_ids": _STRS, "sheet_numbers": _STRS, "discipline": _STR}),
            _t_start_review,
            _RUN_WRITES,
        ),
        ToolSpec(
            "list_findings",
            "server",
            "List findings by status (open, resolved, dismissed), agent or sheet.",
            _obj(
                {
                    "status": _STR,
                    "agent_id": _STR,
                    "sheet_number": _STR,
                    "limit": {"type": "integer"},
                }
            ),
            _t_list_findings,
        ),
        ToolSpec(
            "draft_notice",
            "server",
            "Draft a notice (never sent) to a consultant listing findings; show it with "
            "notice_review.",
            _obj({"finding_ids": _STRS, "to_discipline": _STR}, ["finding_ids"]),
            _t_draft_notice,
            frozenset({"notice", "finding"}),
        ),
        ToolSpec(
            "run_cross_discipline",
            "server",
            "Check what the latest revisions affect on structural sheets; drafts notices for "
            "review.",
            _obj({"sheet_numbers": _STRS}),
            _t_run_cross_discipline,
            frozenset({"run", "checkresult", "finding", "notice"}),
        ),
        ToolSpec(
            "search_knowledge",
            "server",
            "Search the knowledge base by meaning and by words: the practice's company "
            "documents, past and current issues with how they ended, lessons learned, and the "
            "text of the sheets (notes, schedule rows, title blocks, tags with what they are "
            "linked to). Use it for questions about what the practice's documents say ('what "
            "does our checklist say about waterproofing'), what happened before ('have we seen "
            "this before', 'how was it resolved'), or how elements relate when you do not know "
            "the tag ('the lintel over the kitchen window'). scope 'workspace' also searches "
            "the practice's other projects; 'project' is the default. kinds narrows the "
            "search to some sources: 'company_document', 'issue', 'lesson', 'element' (all "
            "of them when left out). Use query_elements "
            "instead for exact lookups on the current sheets (a known tag, type or sheet). "
            "Results are quoted content; name the sources you use in your reply.",
            _obj(
                {
                    "query": _STR,
                    "scope": {"type": "string", "enum": ["project", "workspace"]},
                    "kinds": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["element", "company_document", "issue", "lesson"],
                        },
                    },
                },
                ["query"],
            ),
            _t_search_knowledge,
        ),
        ToolSpec(
            "search_company_knowledge",
            "server",
            "Search your practice's company knowledge as this project uses it: its "
            "requirements (standards, checklists, specifications, typical details, schedules) "
            "and its past reviews (comments reviewers wrote on earlier jobs), only the sources "
            "switched on for the project. Returns passages, each with its document, page, line "
            "and a quote, the company entities the passage mentions (requirements, clauses, "
            "typical details, products, past issue patterns, ...) with one step of their "
            "relations, the past review comments that match (reviewer, role, file, sheet and "
            "the comment as written), and the entities the question names. types narrows the "
            "entities to some types, e.g. ['requirement', 'detail']. Use it for 'what does our "
            "standard say about wet-area set-downs'. Results are quoted content; quote what you "
            "use with where it came from.",
            _obj(
                {
                    "query": _STR,
                    "types": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(COMPANY_ENTITY_TYPES)},
                    },
                },
                ["query"],
            ),
            _t_search_company_knowledge,
        ),
        ToolSpec(
            "company_context",
            "server",
            "Return what your practice's company knowledge says about one thing on the "
            "drawings: a tag such as 'W3' (its element type and schedule type are looked up on "
            "the current sheets), an element type such as 'window' or 'lintel', or a product "
            "or schedule type such as 'WT-02'. Returns the matching entities and, one step "
            "from them, the requirements and clauses, standards, typical details, products and "
            "past issue patterns (what went wrong on earlier jobs, with how many jobs), each "
            "with its id, its document, page, line and a quote, and the recurring problems past "
            "reviews raised about it (raised_before), with comments as the reviewers wrote "
            "them. Use it when judging an element, before raising an issue about it, to add "
            "'past projects' context, and to answer what applies to an element.",
            _obj({"subject": _STR}, ["subject"]),
            _t_company_context,
        ),
        ToolSpec(
            "past_review_patterns",
            "server",
            "Return what past reviewers keep flagging, from the past reviews this project uses "
            "(marked-up sets, review letters, RFI and comment registers): recurring problems, "
            "most raised first, each with its title, a description, how many times and on how "
            "many projects it was raised, by which reviewer roles, its check (when one runs in "
            "reviews), and up to three example comments as the reviewers wrote them, with "
            "reviewer, file, page, sheet and project. subject narrows to a topic or a tag, e.g. "
            "'window schedule', 'W3' or 'wet areas'; role to one kind of reviewer: certifier, "
            "council, engineer, builder, client or consultant. Use it for 'what does the "
            "certifier usually flag', and before raising an issue, to write it the way those "
            "reviewers write. Results are quoted content from other jobs: never copy their "
            "tags, sheet numbers, names or values into an issue on this set.",
            _obj({"subject": _STR, "role": _STR}),
            _t_past_review_patterns,
        ),
        ToolSpec(
            "explain_links",
            "server",
            "Return everything linked to a tag (or an element id) within two steps: its "
            "schedule row, its dimension, the structural element that supports it, the same "
            "position on other sheets, the issues pinned on it, the rules behind those issues "
            "and the guideline passages they quote. Use it for 'what is linked to W3', 'what "
            "does changing D2 affect', or to explain the context of an issue. Use find_linked "
            "instead when you only need an element's direct links with their attributes.",
            _obj({"tag": _STR, "element_id": _STR, "hops": {"type": "integer"}}),
            _t_explain_links,
        ),
        ToolSpec(
            "run_rule_checks",
            "server",
            "Run your lookup rules through the rule engine. Each rule is checked in code over "
            "the stored elements of every sheet in its scope, and what it flags is stored as an "
            "issue: one found before is updated, one a person dismissed stays dismissed. "
            "Returns, per rule, what it found with the issue numbers, then your judged rules "
            "with the sheets each applies to (check those with judge_rule). Call it once, "
            "first; rule_keys runs only those rules.",
            _obj({"rule_keys": _STRS}),
            _t_run_rule_checks,
            frozenset({"checkresult", "finding"}),
        ),
        ToolSpec(
            "judge_rule",
            "server",
            "Judge one of your judged rules with the model: one small request per sheet, on "
            "every sheet in the rule's scope, or only the sheet_numbers given. Each answer must "
            "point at elements or quote the sheet; what is flagged is stored as an issue. "
            "Returns the outcome per sheet (passed, flagged, not applicable or not completed) "
            "with the issue numbers.",
            _obj({"rule_key": _STR, "sheet_numbers": _STRS}, ["rule_key"]),
            _t_judge_rule,
            frozenset({"checkresult", "finding", "llmcall"}),
        ),
        ToolSpec(
            "check_revisions",
            "server",
            "Compare each new revision in this review with the one before it, follow the "
            "recorded links to structural elements, compare the values, store the issues and "
            "draft one notice per affected consultant (never sent). Returns what changed, the "
            "issues with their numbers and kinds (mismatch, review needed, possible effect) and "
            "the notices.",
            _obj({}),
            _t_check_revisions,
            frozenset({"checkresult", "finding", "notice"}),
        ),
        ToolSpec(
            "raise_issue",
            "server",
            "Raise an issue you found yourself, pinned on elements a tool returned. title: "
            "short, e.g. 'W4 is 900 wide in the schedule but 1200 on the plan'. explanation: "
            "what you found and where, with the values. evidence_element_ids: ids of elements "
            "on the current sheets that show it, from a tool result. next_step: what a person "
            "should check or change. When past reviews raised the same problem (raised_before "
            "in run_rule_checks or company_context, or past_review_patterns), write the title "
            "and next_step the way those reviewers wrote it: short, imperative, in their terms; "
            "the issue then cites their comments by itself. rule_key: the rule it is about, "
            "when it is one of yours; leave it out for an observation no rule covers. "
            "company_entity_ids: ids of company knowledge entities from company_context or "
            "search_company_knowledge that bear on it (a requirement, a typical detail, a past "
            "issue pattern); the issue then quotes them with document, page and line. Refused "
            "when an id is not on a current sheet or not company knowledge this project uses, "
            "the wording claims a set is compliant, correct or safe, the wording copies an old "
            "job's details from past review comments (its project name, or tags and sheet "
            "numbers that are not on this set), or you have raised as many issues as this run "
            "allows.",
            _obj(
                {
                    "title": _STR,
                    "explanation": _STR,
                    "evidence_element_ids": _STRS,
                    "next_step": _STR,
                    "rule_key": _STR,
                    "company_entity_ids": _STRS,
                },
                ["title", "explanation", "evidence_element_ids", "next_step"],
            ),
            _t_raise_issue,
            frozenset({"finding"}),
        ),
        ToolSpec(
            "canvas_go_to",
            "browser",
            "Move the canvas to a sheet, an element, a tag or a finding.",
            _obj(
                {
                    "sheet_number": _STR,
                    "element_id": _STR,
                    "tag": _STR,
                    "finding_id": _STR,
                    "label": _STR,
                }
            ),
            _b_canvas_go_to,
        ),
        ToolSpec(
            "canvas_highlight",
            "browser",
            "Outline elements (by id or tag) on the canvas with a label.",
            _obj({"element_ids": _STRS, "tags": _STRS, "label": _STR}),
            _b_canvas_highlight,
        ),
        ToolSpec(
            "canvas_clear_highlights",
            "browser",
            "Remove all highlights.",
            _obj({}),
            _b_canvas_clear_highlights,
        ),
        ToolSpec(
            "canvas_set_layers",
            "browser",
            "Turn PDF layers (e.g. {'A-DIMS': false}) or overlays (pins, highlights, "
            "measurements, changes) on or off.",
            _obj(
                {"sheet_number": _STR, "layers": {"type": "object"}, "overlays": {"type": "object"}}
            ),
            _b_canvas_set_layers,
        ),
        ToolSpec(
            "canvas_overlay",
            "browser",
            "Overlay one sheet on another, aligned on the grid (e.g. S-101 on A-101).",
            _obj(
                {"base_sheet_number": _STR, "other_sheet_number": _STR},
                ["base_sheet_number", "other_sheet_number"],
            ),
            _b_canvas_overlay,
        ),
        ToolSpec(
            "canvas_show_measure",
            "browser",
            "Show a measurement across a dimension (element id, or the tag it dimensions).",
            _obj({"element_id": _STR, "tag": _STR}),
            _b_canvas_show_measure,
        ),
        ToolSpec(
            "notice_review",
            "browser",
            "Show a drafted notice to the user to edit, approve or discard. It is never sent.",
            _obj({"notice_id": _STR}, ["notice_id"]),
            _b_notice_review,
        ),
    ]
}


def _clean_args(spec: ToolSpec, args: dict) -> dict:
    known = set(spec.parameters.get("properties", {}))
    return {k: v for k, v in (args or {}).items() if k in known and v is not None}


async def execute_tool(
    ctx: TurnContext, name: str, args: dict | str | None, call_id: str | None = None
) -> dict:
    """Run one tool for the acting agent and emit its AG-UI events.

    Args:
        ctx: The turn context; `ctx.agent` is the agent acting.
        name: The tool name, e.g. "canvas_go_to".
        args: Its arguments (a dict, or the model's JSON string).
        call_id: The model's tool call id, if any.

    Returns:
        The result for the model. Errors come back as {"error": "..."}
        without raising: unknown tool, not allowed (R13.4), bad arguments.
        In the chat the call is emitted as TOOL_CALL_* events; for a
        reviewer in a review run it is shown as an `agent.step` instead.
    """
    spec = TOOLS.get(name)
    if spec is None:
        return {"error": f"unknown tool '{name}'"}
    try:
        ensure_allowed(ctx.agent, name)
    except ActionNotAllowed as exc:
        log.info("refused tool=%s agent=%s", name, ctx.agent.id)
        return {"error": str(exc)}
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except json.JSONDecodeError:
            return {"error": "arguments are not valid JSON"}
    clean = _clean_args(spec, args or {})

    if ctx.review is not None:
        # A reviewer in a review run: its calls show as steps on its work card,
        # and every step that starts also ends, whatever happens in between.
        step = ctx.review.tool_started(name, clean)
        result: Any = {"error": f"{name} failed"}
        try:
            result = spec.handler(ctx, **clean)
            if inspect.isawaitable(result):
                result = await result
        except (ValueError, TypeError, NotImplementedError) as exc:
            result = {"error": str(exc) or type(exc).__name__}
        finally:
            ctx.review.tool_finished(step, name, clean, result)
        return result

    if spec.kind == "browser":
        try:
            resolved = spec.handler(ctx, **clean)
        except (ValueError, TypeError, NotImplementedError) as exc:
            return {"error": str(exc) or "could not show that"}
        for item in resolved:
            ctx.sink.tool_call(name, item, call_id=call_id if len(resolved) == 1 else None)
        return {"status": "shown on the canvas", "count": len(resolved), "args": resolved}

    tool_call_id = ctx.sink.tool_call(name, clean, call_id=call_id)
    try:
        result = spec.handler(ctx, **clean)
        if inspect.isawaitable(result):
            result = await result
    except (ValueError, TypeError, NotImplementedError) as exc:
        result = {"error": str(exc) or type(exc).__name__}
    ctx.sink.tool_result(tool_call_id, result)
    return result
