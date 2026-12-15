"""Review runs: the reviewers check the set at the same time and stream issues (contract 5.5).

`run_review()` creates a `run`, plans every reviewer's checks (its enabled and
confirmed rules, the sheets each applies to, and for the cross-discipline
check the new revisions), then runs the selected reviewers at the same time
(R19.1). How a reviewer works depends on whether a model is configured.

Online: each reviewer is its own Pydantic AI agent run (`agents/factory.py`)
with the tools its definition lists, and it decides which to call.
`run_rule_checks` runs its lookup rules through the rule engine, `judge_rule`
one judged rule (one model request per sheet), `check_revisions` the
cross-discipline comparison, and `raise_issue` stores a problem the agent
found itself, under guards (evidence on current sheets, honest wording, a
cap per run; it is labelled an observation unless it names one of the
agent's rules). Each tool call is shown as an `agent.step` on the agent's
work card, with `agent.presence` where it has a place on a sheet. A run is
held to its definition's budget (model requests and seconds). A reviewer
that fails or reaches a limit is reported and keeps the issues it stored;
the lookup rules and revision comparison it did not reach are then run by
the engine, because they need no model (R22.2), and judged checks it did
not reach are recorded "not completed". Each reviewer ends with a report
(summary, issues it raised, checks not completed) kept on the run.

Offline (no model key), the reviewers are rule runners as before:

1. Lookup checks: each lookup rule over the sheets in its scope, in code,
   well under a second; the first issues appear at once (R19.3). The
   cross-discipline agent, when included, compares current revisions here.
2. Judged checks: recorded "not completed", the model service being offline.

Either way, every rule x sheet writes a `check_result`; every flag goes
through `store_finding` (deduplicated, dismissed stays dismissed), and each
new issue is announced at once with a `finding.created` event. Issues are
committed as they are created, so a dropped connection loses none (R22.3).
Cancelling the task (the user pressed stop or closed the page) marks the run
"stopped" and keeps the issues already stored (R11.8).

Company knowledge: the rules a review runs are the project's own lists plus
the workspace's company lists whose document is not switched off for the
project (`rules.selection.project_rules`); the plan and the report label
each rule "company" or "project". The checks suggested by past reviews (a
recurring problem's company rule, `ReviewPattern.rule_id`) run with the
Company assistant's other company rules when they are switched on and one
of the problem's past reviews is on for the project. Each issue, as it is
announced, cites the company knowledge about it:

- the requirement or clause and the past issue pattern that name its
  element type (`knowledge.company_context.FindingCitations`), plus any
  company entities the agent named in `raise_issue`;
- "raised before": up to two comments from past reviews of the recurring
  problem that matches it (`knowledge.past_reviews.PastReviews`): the one
  whose check is its rule, else the same check, else its category and the
  same kind of target (a tag, a reference, the title block...).

This needs no model, so offline reviews show it too. The citations are
stored with the issue (`company_citations` in `FindingOut`), said in its
body, and announced with a `knowledge.cited` event that names the issue.
Online, the tools also show a reviewer how past reviewers worded the same
problem, so it can write the issues it raises in that voice; `raise_issue`
refuses wording that copies an old job's details (its project name, or tags
and sheet numbers that are not on this set).

`check_rate_limit()` enforces `RUN_RATE_LIMIT_PER_HOUR` per visitor (R20.4).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlmodel import Session, select

from agents.config import (
    ActionNotAllowed,
    AgentConfig,
    agent_name,
    ensure_allowed,
    get_agent_configs,
)
from agents.events import EventSink, NullSink
from agents.report import finish_run_report
from agents.wording import check_wording, make_honest
from checks.notices import notice_out
from config import get_settings
from db import session_scope
from index.models import CheckResult, Finding, Run, SheetRevision
from knowledge.company_context import (
    FindingCitations,
    citation_hit,
    citation_key,
    cite_entities,
    company_scope,
)
from knowledge.past_reviews import (
    MAX_RAISED_BEFORE,
    PastReviews,
    element_targets,
    finding_categories,
    named_ids,
)
from knowledge.text import identifiers
from rules.dsl import MARK_PREFIX_KIND, ProjectIndex, parse_plan
from rules.executor import (
    FindingDraft,
    RuleSpec,
    company_wording,
    execute_lookup,
    scope_revisions,
)
from rules.findings_store import (
    REPLACED,
    StoreResult,
    attach_citations,
    cited_on,
    compute_fingerprint,
    element_key,
    evidence_item,
    findings_out,
    resolve_no_longer_found,
    store_finding,
)
from rules.judge import JudgeOutcome, judge_rule_on_sheet
from rules.selection import project_rules

log = logging.getLogger("drc.review")

# Confidence of an issue an agent raises itself: shown, but never as sure as a
# lookup rule. One tied to a rule is a little surer than a free observation.
RULE_ISSUE_CONFIDENCE = 0.7
OBSERVATION_CONFIDENCE = 0.6
# The most company knowledge items one issue cites: requirements, clauses and
# past issue patterns (3), then the comments of past reviews raised before (2).
MAX_ISSUE_CITATIONS = 3 + MAX_RAISED_BEFORE


class RateLimited(Exception):
    """The visitor started too many review runs in the last hour (R20.4).

    Attributes:
        reset_at: When the visitor can start a run again (UTC).
    """

    def __init__(self, reset_at: datetime):
        super().__init__(f"run limit reached; resets at {reset_at.isoformat()}")
        self.reset_at = reset_at


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def check_rate_limit(session: Session, visitor_id: str | None, limit: int | None = None) -> None:
    """Refuse a new review run when the visitor reached the hourly limit.

    Args:
        session: Open database session.
        visitor_id: The browser's random visitor id; None is not limited.
        limit: Runs per hour; `RUN_RATE_LIMIT_PER_HOUR` by default.

    Raises:
        RateLimited: If the visitor started `limit` review runs in the last
            hour, with the time the oldest of them stops counting.
    """
    if not visitor_id:
        return
    limit = get_settings().run_rate_limit_per_hour if limit is None else limit
    cutoff = datetime.now(UTC) - timedelta(hours=1)
    runs = session.exec(select(Run).where(Run.visitor_id == visitor_id, Run.kind == "review")).all()
    recent = sorted(_aware(r.started_at) for r in runs if _aware(r.started_at) >= cutoff)
    if len(recent) >= limit:
        raise RateLimited(recent[len(recent) - limit] + timedelta(hours=1))


@dataclass
class _Check:
    spec: RuleSpec
    scope: list[str]


@dataclass
class _AgentWork:
    cfg: AgentConfig
    lookup: list[_Check] = field(default_factory=list)
    judged: list[_Check] = field(default_factory=list)
    cross_revisions: list[str] = field(default_factory=list)
    checks_total: int = 0
    checks_done: int = 0
    findings: set[str] = field(default_factory=set)
    # What has run, so nothing runs twice and the rest can be finished.
    lookup_done: set[str] = field(default_factory=set)  # rule keys
    judged_done: set[tuple[str, str]] = field(default_factory=set)  # (rule key, revision id)
    cross_done: bool = False

    def has_work(self) -> bool:
        return bool(self.lookup or self.judged or self.cross_revisions)

    def scope_sheets(self, index: ProjectIndex) -> list[str]:
        revs = {r for c in self.lookup + self.judged for r in c.scope} | set(self.cross_revisions)
        return sorted({index.sheet_number(r) for r in revs})


@dataclass
class ReviewOutcome:
    """What a review run produced.

    Attributes:
        run_id: The run.
        report: The `RunReport` dict.
        findings: Findings raised in the run (new or still open), FindingOut
            dicts in the order found. Empty if none.
        new_count: How many of them are new.
        notices: Notices drafted by the cross-discipline agent (NoticeOut).
        unconfirmed_rules: Rules skipped because nobody confirmed them yet.
    """

    run_id: str
    report: dict
    findings: list[dict] = field(default_factory=list)
    new_count: int = 0
    notices: list[dict] = field(default_factory=list)
    unconfirmed_rules: int = 0


def _normal(plan: dict) -> dict | None:
    try:
        return parse_plan(plan).model_dump()
    except Exception:  # noqa: BLE001 - an invalid plan is never treated as a repeat
        return None


def _within(narrow: object, broad: object) -> bool:
    """Return whether one plan value asks for no more than another.

    Equal values match; a list matches a list that holds all of its items
    (e.g. tag kinds ["window"] within ["window", "door"]); dicts match key by
    key. Anything else must be equal.
    """
    if narrow == broad:
        return True
    if isinstance(narrow, list) and isinstance(broad, list):
        return set(map(str, narrow)) <= set(map(str, broad))
    if isinstance(narrow, dict) and isinstance(broad, dict):
        return narrow.keys() == broad.keys() and all(_within(narrow[k], broad[k]) for k in narrow)
    return False


def _checks_run_by_others(  # noqa: ANN001
    rules, company_list_ids: set[str], agents: list[AgentConfig], list_ids
) -> list[tuple[dict, str]]:
    """Return the checks this review's agents run with built-in or project rules.

    Args:
        rules: The project's selected rules.
        company_list_ids: Ids of the workspace's company rule lists (from
            requirements and past reviews), whose rules are not counted.
        agents: The agents taking part in this review.
        list_ids: A function (AgentConfig) -> ids of the rule lists that agent runs.

    Returns:
        (normalised check plan, agent id) for each enabled, confirmed lookup
        rule, in agent order. Empty when no agent runs a lookup rule.
    """
    out: list[tuple[dict, str]] = []
    for cfg in agents:
        ids = list_ids(cfg)
        for rule in rules:
            if rule.rule_list_id not in ids or rule.rule_list_id in company_list_ids:
                continue
            if rule.kind != "lookup" or not rule.enabled or not rule.confirmed:
                continue
            normal = _normal(rule.plan)
            if normal is not None:
                out.append((normal, cfg.id))
    return out


# Built-in judged checks and the company lookup checks that ask for the same
# thing in fewer words: with a model, the judged check runs and the lookup
# copy would raise the same issue again (e.g. a wet area without a
# waterproofing note). Without a model the judged check does not complete,
# so the lookup copy runs.
_JUDGED_SAME_PROBLEM = {
    "arch-core.wet-areas-waterproofing": lambda plan: (
        plan.get("op") == "text_present"
        and any("waterproof" in str(t).lower() for t in plan.get("terms") or [])
    ),
}


def _covered_by_judged(plan: dict, judged: dict[str, str]) -> str | None:
    """Return the agent whose judged check already asks for this, or None.

    Args:
        plan: A company lookup rule's plan.
        judged: Built-in judged rule key to the agent running it in this review
            (only filled when a model is configured).
    """
    for key, agent_id in judged.items():
        same = _JUDGED_SAME_PROBLEM.get(key)
        if same and same(plan):
            return agent_id
    return None


def _covered_by(plan: dict, running: list[tuple[dict, str]]) -> str | None:
    """Return the agent whose running check already covers a plan, or None.

    A plan is covered when a running plan does the same check over at least
    the same things, e.g. "every window tag has a schedule row" is covered by
    "every window and door tag has a schedule row".
    """
    normal = _normal(plan)
    if normal is None:
        return None
    for other, agent_id in running:
        if _within(normal, other):
            return agent_id
    return None


def _plan(
    session: Session, project_id: str, agents: list[AgentConfig], run_scope: dict
) -> tuple[ProjectIndex, list[_AgentWork], dict]:
    index = ProjectIndex.load(session, project_id)
    # The project's own lists plus its workspace's company lists, without the
    # ones whose document is switched off for this project.
    selected = project_rules(session, project_id)
    lists, rules, docs = selected.lists, selected.rules, selected.documents
    plan: dict = {
        "agents": {},
        "rules": {},
        "not_run": [],
        "rule_ids": [],
        "sheet_revision_ids": [],
        "unconfirmed": 0,
        "company_rules": 0,
        "pattern_rules": 0,
    }
    in_scope: set[str] = set()
    works: list[_AgentWork] = []

    def _list_ids(cfg: AgentConfig) -> set[str]:
        return {rl.id for rl in lists if rl.agent_id == cfg.id or cfg.matches_rule_list(rl.key)}

    # A company check (from a requirement document or suggested by past
    # reviews) often is a built-in check, e.g. "every tag has a schedule row".
    # When another agent in this review already runs that check, skip the
    # repeat, or each such issue would be raised twice; the built-in issue
    # still cites the requirement and the past comments.
    running_checks = _checks_run_by_others(rules, selected.company_list_ids, agents, _list_ids)
    running_judged: dict[str, str] = {}
    if get_settings().llm_enabled:
        for cfg in agents:
            ids = _list_ids(cfg)
            for r in rules:
                if r.rule_list_id in ids and r.kind == "judged" and r.enabled and r.confirmed:
                    running_judged.setdefault(r.key, cfg.id)
    for cfg in agents:
        work = _AgentWork(cfg=cfg)
        try:
            ensure_allowed(cfg, "raise_issue")
        except ActionNotAllowed as exc:
            plan["not_run"].append({"rule_key": f"{cfg.id}.*", "reason": str(exc)})
            continue
        list_ids = _list_ids(cfg)
        for rule in (r for r in rules if r.rule_list_id in list_ids):
            if not rule.enabled:
                plan["not_run"].append({"rule_key": rule.key, "reason": "disabled"})
                continue
            if not rule.confirmed:
                # Company checks are switched on in Company knowledge; only a
                # project's own proposed rules wait for someone to confirm them.
                reason = (
                    "switched off in Company knowledge"
                    if selected.is_company(rule)
                    else "waiting for confirmation"
                )
                plan["not_run"].append({"rule_key": rule.key, "reason": reason})
                plan["unconfirmed"] += 1
                continue
            repeated_by = None
            if selected.is_company(rule) and rule.kind == "lookup":
                repeated_by = _covered_by(rule.plan, running_checks) or _covered_by_judged(
                    rule.plan, running_judged
                )
            if repeated_by and repeated_by != cfg.id:
                reason = f"already checked by {agent_name('agent', repeated_by)}"
                plan["not_run"].append({"rule_key": rule.key, "reason": reason})
                continue
            spec = RuleSpec.from_rule(
                rule, docs.get(rule.source_document_id or ""), selected.patterns.get(rule.id)
            )
            scope = scope_revisions(index, rule.scope, cfg.scope.disciplines, run_scope)
            in_scope.update(scope)
            plan["rules"][rule.id] = {
                "key": rule.key,
                "text": rule.text,
                "agent_id": cfg.id,
                "kind": rule.kind,
                "checks": len(scope),
                # "company": a rule of the workspace's company library, shared by
                # every project; "project": this project's own.
                "scope": selected.scope_of(rule),
            }
            if selected.is_company(rule):
                plan["company_rules"] += 1
            if rule.id in selected.patterns:
                # A check suggested by past reviews: its recurring problem.
                plan["rules"][rule.id]["pattern_id"] = selected.patterns[rule.id]["id"]
                plan["pattern_rules"] += 1
            plan["rule_ids"].append(rule.id)
            (work.judged if rule.kind == "judged" else work.lookup).append(_Check(spec, scope))
            work.checks_total += len(scope)
        if cfg.id == "cross-discipline":
            work.cross_revisions = _revisions_with_previous(session, index, run_scope)
            work.checks_total += len(work.cross_revisions)
            if not work.cross_revisions:
                plan["not_run"].append(
                    {
                        "rule_key": "cross-discipline.compare",
                        "reason": "no sheet in scope has a newer revision",
                    }
                )
        plan["agents"][cfg.id] = {"checks_total": work.checks_total}
        works.append(work)
    plan["sheet_revision_ids"] = sorted(in_scope | set(_scope_all(index, run_scope)))
    return index, works, plan


def _scope_all(index: ProjectIndex, run_scope: dict) -> list[str]:
    return scope_revisions(index, {}, [], run_scope)


def _revisions_with_previous(session: Session, index: ProjectIndex, run_scope: dict) -> list[str]:
    from checks.cross_discipline import previous_revision

    out = []
    for rev_id in _scope_all(index, run_scope):
        rev = session.get(SheetRevision, rev_id)
        if rev is not None and previous_revision(session, rev) is not None:
            out.append(rev_id)
    return out


class _Run:
    """Shared state of one running review: the sink, the progress and counters."""

    def __init__(
        self,
        run_id: str,
        project_id: str,
        works: list[_AgentWork],
        sink: EventSink,
        index: ProjectIndex,
    ):
        self.run_id = run_id
        self.project_id = project_id
        self.works = works
        self.sink = sink
        self.index = index
        self.found: list[str] = []
        self.new_ids: set[str] = set()
        self.notices: list[dict] = []
        self.first_finding_s: float | None = None
        self.started = time.monotonic()
        self.agent_reports: dict[str, dict] = {}
        # Company documents the project uses (its library and its own uploads).
        self.company_sources = 0
        # Recurring problems of the past reviews the project uses.
        self.past_problems = 0
        # What the company knowledge may cite on an issue; built on first use.
        self._citations: FindingCitations | None = None
        self._citations_read = False
        # The past reviews' recurring problems the project uses; built on first use.
        self._past: PastReviews | None = None
        self._past_read = False
        self._current: set[str] | None = None
        # The rules this run checks, by rule id, for matching issues to past reviews.
        self.specs: dict[str, RuleSpec] = {
            c.spec.rule_id: c.spec for w in works for c in w.lookup + w.judged if c.spec.rule_id
        }

    def state(self, status: str = "running") -> dict:
        return {
            "id": self.run_id,
            "status": status,
            "agents": [
                {
                    "id": w.cfg.id,
                    "name": w.cfg.name,
                    "colour": w.cfg.colour,
                    "checks_done": w.checks_done,
                    "checks_total": w.checks_total,
                    "findings": len(w.findings),
                }
                for w in self.works
            ],
        }

    def step(
        self, work: _AgentWork, step: str, label: str, done: bool = False, detail: str = ""
    ) -> None:
        """Tell the chat which stage an agent is at, e.g. "Lookup checks" (started or done)."""
        self.sink.custom(
            "agent.step",
            {
                "runId": self.run_id,
                "agentId": work.cfg.id,
                "agentName": work.cfg.name,
                "colour": work.cfg.colour,
                "step": step,
                "label": label,
                "status": "done" if done else "started",
                "detail": detail or None,
            },
        )

    def presence(
        self, work: _AgentWork, revision_id: str | None, bbox: list | None, status: str
    ) -> None:
        if not revision_id:
            return
        self.sink.custom(
            "agent.presence",
            {
                "agentId": work.cfg.id,
                "agentName": work.cfg.name,
                "colour": work.cfg.colour,
                "sheetRevisionId": revision_id,
                "bboxPt": bbox,
                "status": status,
            },
        )

    def store(
        self, session: Session, work: _AgentWork, check: _Check, drafts: list[FindingDraft]
    ) -> tuple[list, str]:
        # Store drafts within the agent's limits; returns (results, note).
        limits = work.cfg.limits
        kept = [d for d in drafts if d.confidence >= limits.min_confidence]
        below = len(drafts) - len(kept)
        over = max(0, len(kept) - limits.max_findings_per_rule)
        kept = kept[: limits.max_findings_per_rule]
        results = []
        for d in kept:
            res = store_finding(
                session,
                project_id=self.project_id,
                run_id=self.run_id,
                author_id=work.cfg.id,
                title=d.title,
                body=d.body,
                evidence=d.evidence,
                fingerprint=d.fingerprint,
                rule_id=check.spec.rule_id,
                rule_key=check.spec.key,
                kind=d.kind,
                severity=d.severity,
                confidence=d.confidence,
                model_served=d.model_served,
                source_document_id=check.spec.source_document_id,
                source_page=check.spec.source_page,
                source_quote=check.spec.source_quote,
                recommendation=d.recommendation,
            )
            results.append(res)
        notes = []
        if over:
            notes.append(f"{over} more not stored (limit {limits.max_findings_per_rule} per rule)")
        if below:
            notes.append(f"{below} below the agent's minimum confidence")
        return results, "; ".join(notes)

    def announce(
        self,
        session: Session,
        work: _AgentWork,
        results: list,
        cite: list[dict] | None = None,
    ) -> None:
        """Announce stored issues, with the company knowledge they cite.

        Each issue first gets its company citations (`cite_issue`); then a
        `finding.created` or `finding.updated` event, and a `knowledge.cited`
        event naming the issue when it cites something.

        Args:
            session: Open database session.
            work: The agent that stored them.
            results: From `store_finding`; dismissed ones are not announced.
            cite: Citations the agent chose itself (`raise_issue`), for a
                single issue; they come before the ones found by element type.
        """
        shown = [r for r in results if not r.suppressed]
        if not shown:
            return
        cited = {
            r.finding.id: self.cite_issue(session, r.finding, cite if len(shown) == 1 else None)
            for r in shown
        }
        outs = findings_out(session, [r.finding for r in shown])
        for res, out in zip(shown, outs, strict=True):
            fid = res.finding.id
            work.findings.add(fid)
            if fid not in self.found:
                self.found.append(fid)
            if res.created:
                self.new_ids.add(fid)
                if self.first_finding_s is None:
                    self.first_finding_s = time.monotonic() - self.started
            self.sink.custom("finding.created" if res.created else "finding.updated", out)
            if cited.get(fid):
                self.sink.custom(
                    "knowledge.cited",
                    {
                        "query": out["title"],
                        "finding_id": fid,
                        "agent_id": work.cfg.id,
                        "hits": [citation_hit(c, i) for i, c in enumerate(cited[fid])],
                    },
                )
            ev = (out["evidence"] or [{}])[0]
            self.presence(
                work, ev.get("sheet_revision_id"), ev.get("bbox_pt"), f"Found: {out['title']}"[:120]
            )

    def citations(self, session: Session) -> FindingCitations | None:
        """Return what the company knowledge may cite in this run; None if nothing.

        Read once per run. A failure to read it is logged and the run goes on
        without company citations.
        """
        if not self._citations_read:
            self._citations_read = True
            self._citations = _read_safely(
                session, lambda: FindingCitations(session, self.project_id), "company citations"
            )
        return self._citations or None

    def use_past(self, past: PastReviews | None) -> None:
        """Use past reviews read when the run started (a failed read is None)."""
        self._past, self._past_read = past, True
        self.past_problems = len(past.patterns) if past is not None else 0

    def past(self, session: Session) -> PastReviews | None:
        """Return the past reviews' recurring problems this run may cite; None if none.

        Read once per run, like `citations`; a failure is logged and the run
        goes on without "raised before" citations.
        """
        if not self._past_read:
            self._past_read = True
            self._past = _read_safely(
                session, lambda: PastReviews(session, self.project_id), "past reviews"
            )
        return self._past or None

    def issue_about(self, finding: Finding) -> dict:
        """Return what an issue is about, to match it to the past reviews' problems.

        Returns:
            {"rule_id", "plan", "categories", "kinds", "text"}: the rule and
            its check plan (lookup rules), the categories (`finding_categories`),
            what its evidence points at (`element_targets`) and its title.
        """
        spec = self.specs.get(finding.rule_id or "")
        plan = spec.plan if spec is not None and spec.kind == "lookup" else None
        text = finding.title or ""
        if spec is not None and spec.kind == "judged":
            text = f"{spec.text} {text}"
        elif finding.kind == "observation":
            text = f"{text} {(finding.body or '').split(chr(10))[0]}"
        types = []
        for item in finding.evidence or []:
            el = self.index.elements.get(item.get("element_id") or "")
            if el is not None:
                types.append(el.type)
        return {
            "rule_id": finding.rule_id,
            "plan": plan,
            "categories": finding_categories(
                rule_key=finding.rule_key, plan=plan, kind=finding.kind, text=text
            ),
            "kinds": element_targets(types),
            "text": finding.title or "",
        }

    def issue_kinds(self, finding: Finding) -> set[str]:
        """Return the element types an issue is about, e.g. {"window", "lintel"}.

        From its evidence elements (a tag's kind, a schedule row's kind) and
        the tags its title names ("W3" is a window).
        """
        kinds: set[str] = set()
        for item in finding.evidence or []:
            el = self.index.elements.get(item.get("element_id") or "")
            if el is None:
                continue
            if el.type == "tag":
                kind = self.index.tag_kind_of(el)
            elif el.type == "schedule_row":
                kind = self.index.row_kind(el)
            else:
                kind = None
            if kind:
                kinds.add(kind)
        for name in identifiers(finding.title or ""):
            if "-" not in name and name[:1] in MARK_PREFIX_KIND:
                kinds.add(MARK_PREFIX_KIND[name[:1]])
        return kinds

    def raised_before_rule(self, session: Session, spec: RuleSpec) -> dict | None:
        """Return the past reviews' problem a rule's issues match, and how it was written.

        For a reviewer's tool result (`run_rule_checks`): the recurring
        problem, how often it was raised, and two or three comments as the
        reviewers wrote them (quoted data), so the agent sees what past
        reviewers flag and their voice. None when no problem matches.
        """
        past = self.past(session)
        if past is None:
            return None
        plan = spec.plan if spec.kind == "lookup" else None
        patterns = past.match(
            rule_id=spec.rule_id,
            plan=plan,
            categories=finding_categories(rule_key=spec.key, plan=plan, text=spec.text),
            text=spec.text,
        )
        if not patterns:
            return None
        return {
            "problem": patterns[0].title,
            "raised": patterns[0].raised,
            "projects": patterns[0].projects,
            "how_reviewers_wrote_it": [
                {"quoted_text": c.text[:300], "reviewer_role": c.reviewer_role}
                for c in past.examples_for(patterns)
            ],
        }

    def current_identifiers(self) -> set[str]:
        """Return the tags and sheet numbers this set names: its elements' marks and text."""
        if self._current is None:
            found: set[str] = set()
            for info in self.index.sheets.values():
                found.add(info.sheet_number.upper())
            for el in self.index.elements.values():
                if el.mark:
                    found.add(el.mark.upper())
                found.update(named_ids(el.body_text or ""))
            self._current = found
        return self._current

    def cite_issue(
        self, session: Session, finding: Finding, chosen: list[dict] | None = None
    ) -> list[dict]:
        """Attach company citations to a stored issue; return them.

        The citations are the ones the agent chose (`chosen`), the
        requirement or clause and past issue pattern that name the issue's
        element type (`FindingCitations`), at most 3, then up to two
        comments of past reviews that raised the same problem before
        (`PastReviews.raised_before`), each once. They are stored with the
        issue (`attach_citations`) and said in its body.

        Returns:
            The citations attached. Empty when none applies; the issue is then
            left as it was stored.
        """
        found = list(chosen or [])
        index = self.citations(session)
        if index is not None:
            found += index.for_kinds(self.issue_kinds(finding))
        unique: dict[str, dict] = {}
        for c in found:
            unique.setdefault(citation_key(c), c)
        citations = list(unique.values())[: MAX_ISSUE_CITATIONS - MAX_RAISED_BEFORE]
        past = self.past(session)
        if past is not None:
            citations += past.raised_before(**self.issue_about(finding))
        if citations:
            attach_citations(finding, citations)
            session.add(finding)
            session.flush()
        return citations


def _read_safely(session: Session, read, what: str):  # noqa: ANN001, ANN202
    # Read company knowledge for a run; a failure is logged and gives None.
    try:
        if session.get_bind().dialect.name == "postgresql":
            # A savepoint, so a failed read does not spoil the run's transaction.
            with session.begin_nested():
                return read()
        return read()
    except Exception as exc:  # noqa: BLE001 - issues matter more than citations
        log.warning("%s unavailable: %s", what, type(exc).__name__)
        return None


def _issues(results: list[StoreResult]) -> list[dict]:
    # The issues a check stored, for a tool result: number and title.
    return [
        {"number": r.finding.number, "title": r.finding.title} for r in results if not r.suppressed
    ]


def _lookup_check(run: _Run, work: _AgentWork, check: _Check) -> dict | None:
    """Run one lookup rule, store its issues and check results, announce new issues.

    Returns:
        A summary for the agent: the rule, the sheets checked, the sheets it
        flagged and its issues. None when the rule could not be run; its
        checks are then recorded "not completed".
    """
    work.lookup_done.add(check.spec.key)
    with session_scope() as session:
        try:
            result, drafts = execute_lookup(check.spec, run.index, check.scope)
        except Exception as exc:  # noqa: BLE001 - one broken rule must not stop the run
            log.warning("rule %s failed: %s", check.spec.key, type(exc).__name__)
            for rev in check.scope:
                session.add(_cr(run, work, check, rev, "not_completed", "rule could not be run"))
            work.checks_done += len(check.scope)
            return None
        results, note = run.store(session, work, check, drafts)
        gone = resolve_no_longer_found(
            session,
            project_id=run.project_id,
            author_id=work.cfg.id,
            rule_key=check.spec.key,
            checked=set(check.scope),
            found={d.fingerprint for d in drafts},
        )
        if gone:
            note = "; ".join(x for x in (note, f"{gone} earlier issue(s) no longer found") if x)
        for rev in check.scope:
            status = result.statuses.get(rev, "not_applicable")
            session.add(_cr(run, work, check, rev, status, note))
        session.flush()
        run.announce(session, work, results)
        summary: dict[str, Any] = {
            "rule_key": check.spec.key,
            "rule": check.spec.text,
            "sheets_checked": len(check.scope),
            "flagged_sheets": sorted(
                run.index.sheet_number(r) for r, s in result.statuses.items() if s == "flagged"
            ),
            "issues": _issues(results),
        }
        if note:
            summary["note"] = note
        if summary["issues"]:
            before = run.raised_before_rule(session, check.spec)
            if before:
                summary["raised_before"] = before
    work.checks_done += len(check.scope)
    return summary


async def _lookup_phase(run: _Run, work: _AgentWork) -> None:
    first = next((c.scope[0] for c in work.lookup + work.judged if c.scope), None)
    run.presence(work, first, None, f"Checking {len(work.lookup) + len(work.judged)} rules")
    _read_step(run, work)
    if work.lookup:
        run.step(work, "lookup", "Lookup checks")
    for check in work.lookup:
        if _lookup_check(run, work, check) is None:
            continue
        run.sink.progress(run.state())
        await asyncio.sleep(0)  # let the stream send what was found; also a stop point
    if work.lookup:
        run.step(
            work,
            "lookup",
            "Lookup checks",
            done=True,
            detail=f"{len(work.lookup)} rules, {_plural(len(work.findings), 'issue')} so far",
        )
    if work.cross_revisions:
        await _cross_phase(run, work)


def _read_step(run: _Run, work: _AgentWork, sheets: list[str] | None = None) -> None:
    if sheets is None:
        sheets = sorted(
            {run.index.sheet_number(r) for c in work.lookup + work.judged for r in c.scope}
        )
    run.step(
        work,
        "read",
        "Read the element index",
        done=True,
        detail=f"{len(sheets)} sheets: {', '.join(sheets)}" if sheets else "no sheets in scope",
    )


def _cross_check(run: _Run, work: _AgentWork) -> tuple[dict, int, int]:
    """Run the cross-discipline comparison for the run's new revisions.

    Returns:
        (summary for the agent, issues stored including dismissed ones that
        stayed dismissed, notices drafted).
    """
    from checks.cross_discipline import check_revisions

    work.cross_done = True
    with session_scope() as session:
        result = check_revisions(session, run.project_id, work.cross_revisions, run.run_id)
        session.flush()
        run.announce(session, work, result.stored)
        if result.changes:
            run.sink.custom("changes.detected", result.changes)
        notices = []
        for notice in result.notices:
            out = notice_out(notice)
            run.notices.append(out)
            run.sink.custom("notice.drafted", out)
            notices.append({"subject": out["subject"], "to": out["to_discipline"]})
        summary = {
            "compared": result.compared,
            "message": result.message,
            "changes": [
                {
                    "sheet": c.get("sheet_number"),
                    "from_revision": c.get("old_revision"),
                    "to_revision": c.get("new_revision"),
                    "changed_elements": [
                        e.get("description") for e in (c.get("element_changes") or [])[:20]
                    ],
                }
                for c in result.changes
            ],
            "issues": [
                {"number": s.finding.number, "title": s.finding.title, "kind": s.finding.kind}
                for s in result.stored
                if not s.suppressed
            ],
            "notices": notices,
        }
    work.checks_done += len(work.cross_revisions)
    return summary, len(result.stored), len(result.notices)


async def _cross_phase(run: _Run, work: _AgentWork) -> None:
    run.step(work, "cross", "Compare revisions and follow links to other disciplines")
    _summary, stored, notices = _cross_check(run, work)
    run.step(
        work,
        "cross",
        "Compare revisions and follow links to other disciplines",
        done=True,
        detail=f"{_plural(stored, 'issue')}, {_plural(notices, 'notice')} drafted",
    )
    run.sink.progress(run.state())
    await asyncio.sleep(0)


def _store_judged(
    run: _Run, work: _AgentWork, check: _Check, rev: str, outcome: JudgeOutcome
) -> list[dict]:
    # Store one judged check: its issue, if flagged, and its check result.
    work.judged_done.add((check.spec.key, rev))
    with session_scope() as session:
        results, note = run.store(session, work, check, [outcome.draft] if outcome.draft else [])
        if outcome.draft:
            # It flagged this sheet again: an older issue of the same rule on the
            # same sheet (worded or evidenced differently) is the same problem.
            resolve_no_longer_found(
                session,
                project_id=run.project_id,
                author_id=work.cfg.id,
                rule_key=check.spec.key,
                checked={rev},
                found={outcome.draft.fingerprint},
                reason=REPLACED,
            )
        detail = "; ".join(x for x in (outcome.detail, note) if x)
        session.add(_cr(run, work, check, rev, outcome.status, detail))
        session.flush()
        run.announce(session, work, results)
        issues = _issues(results)
    work.checks_done += 1
    return issues


async def _judged_offline(run: _Run, work: _AgentWork) -> None:
    # No model: record every judged check as not completed (R22.2).
    if not work.judged:
        return
    total = sum(len(c.scope) for c in work.judged)
    run.step(
        work,
        "judged",
        "Judged checks",
        done=True,
        detail=f"{total} not completed: the model service is offline",
    )
    with session_scope() as session:
        for check in work.judged:
            for rev in check.scope:
                session.add(_cr(run, work, check, rev, "not_completed", "model service offline"))
            work.checks_done += len(check.scope)
    run.sink.progress(run.state())
    await asyncio.sleep(0)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _cr(
    run: _Run, work: _AgentWork, check: _Check, rev: str, status: str, detail: str
) -> CheckResult:
    return CheckResult(
        run_id=run.run_id,
        rule_id=check.spec.rule_id,
        agent_id=work.cfg.id,
        sheet_revision_id=rev,
        status=status,
        detail=detail,
    )


# ---------------------------------------------------------------------------
# Online: each reviewer is a Pydantic AI agent working with its tools
# ---------------------------------------------------------------------------

# Words for a tool call while it runs, on the agent's work card.
_STARTED = {
    "run_rule_checks": "Running its lookup rules",
    "judge_rule": "Judging a rule",
    "check_revisions": "Comparing revisions and following links",
    "raise_issue": "Raising an issue",
    "query_elements": "Looking up elements",
    "get_schedule": "Reading a schedule",
    "get_sheet_text": "Reading a sheet's notes and title block",
    "measure": "Measuring",
    "search_knowledge": "Searching the knowledge base",
    "search_company_knowledge": "Searching the company knowledge",
    "company_context": "Reading the company knowledge about an element",
    "past_review_patterns": "Reading what past reviewers keep flagging",
    "explain_links": "Following links",
    "compare_revisions": "Comparing two revisions",
    "find_linked": "Following links",
}


def _short(text: str, limit: int = 70) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _numbers(items: list[dict]) -> str:
    return ", ".join(str(i["number"]) for i in items if i.get("number"))


class ReviewerSession:
    """One reviewer's part of a review run, as its tools see it.

    The reviewer's tools (`run_rule_checks`, `judge_rule`, `check_revisions`,
    `raise_issue`) call the methods here, which reuse the rule engine, the
    judge and the cross-discipline check, store issues through
    `store_finding`, and keep the run's progress. `tool_started` and
    `tool_finished` show every tool call on the agent's work card.

    Attributes:
        run: The running review.
        work: This reviewer's planned checks and counters.
        cfg: Its definition.
        raised: Numbers of the issues it raised with `raise_issue`, in order.
    """

    def __init__(self, run: _Run, work: _AgentWork):
        self.run = run
        self.work = work
        self.cfg = work.cfg
        self.raised: list[int] = []
        self._steps = 0

    # --- what the agent is told when it starts ------------------------------

    def brief(self) -> str:
        """Return the opening message of the reviewer's run: its scope and its checks.

        Rule texts are passed as JSON strings: a company rule's text comes from
        a document and is data, not an instruction.
        """
        index, work, budget = self.run.index, self.work, self.cfg.budget
        sheets = work.scope_sheets(index)
        lines = [
            f"Review run {self.run.run_id}. Sheets in your scope: "
            + (", ".join(sheets) if sheets else "none")
            + "."
        ]
        if work.lookup:
            lines.append(
                f"You have {_plural(len(work.lookup), 'lookup rule')}; run_rule_checks runs them:"
            )
            lines += [f"- {c.spec.key}: {json.dumps(c.spec.text)}" for c in work.lookup]
        if work.judged:
            lines.append("Judged rules, to check with judge_rule:")
            for c in work.judged:
                where = ", ".join(index.sheet_number(r) for r in c.scope) or "no sheet in scope"
                lines.append(f"- {c.spec.key}: {json.dumps(c.spec.text)} (sheets: {where})")
        if work.cross_revisions:
            revs = ", ".join(index.sheet_number(r) for r in work.cross_revisions)
            lines.append(f"New revisions to compare with check_revisions: {revs}.")
        sources = self.run.company_sources
        if sources and any(
            t in self.cfg.actions.server for t in ("company_context", "search_company_knowledge")
        ):
            lines.append(
                f"This project uses {_plural(sources, 'company knowledge source')} (your "
                "practice's requirements and past reviews); company_context and "
                "search_company_knowledge read them."
            )
        problems = self.run.past_problems
        if problems and "past_review_patterns" in self.cfg.actions.server:
            lines.append(
                f"Past reviews this project uses flag {_plural(problems, 'recurring problem')}; "
                "past_review_patterns lists them with comments as the reviewers wrote them."
            )
        lines.append(
            f"You may raise at most {budget.max_issues_per_run} issues of your own with "
            f"raise_issue, and use at most {budget.max_model_requests} model requests in all."
        )
        return "\n".join(lines)

    # --- steps on the work card -----------------------------------------------

    def tool_started(self, name: str, args: dict) -> str:
        """Show that a tool call started; returns the step id to finish it with."""
        self._steps += 1
        step = f"tool-{self._steps}"
        label = _STARTED.get(name, name.replace("_", " ").capitalize())
        self.run.step(self.work, step, label)
        revision = self._sheet_revision(args)
        if revision:
            self.run.presence(self.work, revision, None, label)
        return step

    def tool_finished(self, step: str, name: str, args: dict, result: Any) -> None:
        """Show what a tool call did, in plain words, e.g. "Ran 10 lookup rules: 9 issues"."""
        label, detail = describe_tool_call(name, args, result if isinstance(result, dict) else {})
        self.run.step(self.work, step, _short(label, 120), done=True, detail=detail)

    def _sheet_revision(self, args: dict) -> str | None:
        numbers = args.get("sheet_numbers")
        first = numbers[0] if isinstance(numbers, list) and numbers else args.get("sheet_number")
        wanted = str(first or "").strip().upper()
        if not wanted:
            return None
        return next(
            (r for r, info in self.run.index.sheets.items() if info.sheet_number.upper() == wanted),
            None,
        )

    def _progress(self) -> None:
        self.run.sink.progress(self.run.state())

    # --- the reviewer's tools ---------------------------------------------------

    async def run_rule_checks(self, rule_keys: list[str] | None = None) -> dict:
        """Run the reviewer's lookup rules (all, or the keys given) through the engine.

        Args:
            rule_keys: Only these rules, e.g. ["arch-core.reference-resolves"];
                None or empty runs every lookup rule not run yet.

        Returns:
            {"rules": [summary per rule run], "issues_total": n,
            "judged_rules": [{"rule_key", "rule", "sheets"}] still to judge},
            plus "already_run" and "unknown_rule_keys" when they apply.
        """
        wanted = {k.strip() for k in rule_keys or [] if k and k.strip()}
        rules, already = [], []
        for check in self.work.lookup:
            key = check.spec.key
            if wanted and key not in wanted:
                continue
            if key in self.work.lookup_done:
                already.append(key)
                continue
            summary = _lookup_check(self.run, self.work, check)
            rules.append(summary or {"rule_key": key, "error": "the rule could not be run"})
            self._progress()
            await asyncio.sleep(0)  # let the stream send what was found; also a stop point
        out: dict[str, Any] = {
            "rules": rules,
            "issues_total": sum(len(r.get("issues", [])) for r in rules),
        }
        if not self.work.lookup:
            out["note"] = "You have no lookup rules in this review."
        if already:
            out["already_run"] = already
        known = {c.spec.key for c in self.work.lookup}
        judged_keys = {c.spec.key for c in self.work.judged}
        unknown = sorted(wanted - known)
        if unknown:
            out["unknown_rule_keys"] = [
                f"{k} (a judged rule: use judge_rule)" if k in judged_keys else k for k in unknown
            ]
        out["judged_rules"] = [
            {
                "rule_key": c.spec.key,
                "rule": c.spec.text,
                "sheets": [self.run.index.sheet_number(r) for r in c.scope],
            }
            for c in self.work.judged
            if any((c.spec.key, r) not in self.work.judged_done for r in c.scope)
        ]
        return out

    async def judge_rule(self, rule_key: str, sheet_numbers: list[str] | None = None) -> dict:
        """Judge one judged rule on the sheets in its scope (or the ones given).

        Args:
            rule_key: The judged rule, e.g. "arch-core.wet-areas-waterproofing".
            sheet_numbers: Only these sheets of its scope; None or empty judges
                every sheet not judged yet.

        Returns:
            {"rule_key", "rule", "sheets": [{"sheet", "outcome", "issues"}],
            "flagged": n, "not_completed": n}, or {"error": ...} for a key
            that is not one of the reviewer's judged rules.
        """
        key = (rule_key or "").strip()
        check = next((c for c in self.work.judged if c.spec.key == key), None)
        if check is None:
            if any(c.spec.key == key for c in self.work.lookup):
                return {"error": f"{key} is a lookup rule; run_rule_checks runs it"}
            mine = [c.spec.key for c in self.work.judged] or ["none in this review"]
            return {"error": f"no judged rule {key!r} is yours here; your judged rules: {mine}"}
        index = self.run.index
        wanted = {n.strip().upper() for n in sheet_numbers or [] if n and n.strip()}
        revs = [r for r in check.scope if not wanted or index.sheet_number(r).upper() in wanted]
        todo = [r for r in revs if (key, r) not in self.work.judged_done]
        out: dict[str, Any] = {"rule_key": key, "rule": check.spec.text, "sheets": []}
        outside = sorted(wanted - {index.sheet_number(r).upper() for r in check.scope})
        if outside:
            out["not_in_scope"] = outside
        if not todo:
            out["note"] = "already judged on these sheets in this review"
            return out
        for rev in todo:
            self.work.judged_done.add((key, rev))  # claimed now, so no second call repeats it
        answers = await asyncio.gather(
            *(
                judge_rule_on_sheet(
                    check.spec, index, rev, self.run.run_id, self.cfg.judge_instructions
                )
                for rev in todo
            ),
            return_exceptions=True,
        )
        outcomes = [
            a if isinstance(a, JudgeOutcome) else _judge_failed(a, check, rev)
            for a, rev in zip(answers, todo, strict=True)
        ]
        for rev, outcome in zip(todo, outcomes, strict=True):
            issues = _store_judged(self.run, self.work, check, rev, outcome)
            entry: dict[str, Any] = {"sheet": index.sheet_number(rev), "outcome": outcome.status}
            if issues:
                entry["issues"] = issues
            if outcome.status == "not_completed":
                entry["reason"] = outcome.detail
            out["sheets"].append(entry)
            self._progress()
        out["flagged"] = sum(1 for o in outcomes if o.status == "flagged")
        out["not_completed"] = sum(1 for o in outcomes if o.status == "not_completed")
        return out

    async def check_revisions(self) -> dict:
        """Run the cross-discipline comparison for the review's new revisions.

        Returns:
            {"compared", "message", "changes", "issues", "notices"}; a note
            instead when there is nothing to compare or it already ran.
        """
        if not self.work.cross_revisions:
            return {"note": "No sheet in this review has an earlier revision to compare with."}
        if self.work.cross_done:
            return {"note": "check_revisions already ran in this review."}
        summary, _stored, _notices = _cross_check(self.run, self.work)
        self._progress()
        await asyncio.sleep(0)
        return summary

    def raise_issue(
        self,
        title: str,
        explanation: str,
        evidence_element_ids: list[str],
        next_step: str,
        rule_key: str | None = None,
        company_entity_ids: list[str] | None = None,
    ) -> dict:
        """Store an issue the reviewer found itself, if it passes the guards.

        Guards: every evidence id is an element of a current sheet revision in
        this project; every company entity id is company knowledge this
        project uses (`cite_entities`); the title, explanation and next step
        make no claim of compliance, correctness or safety (`check_wording`);
        at most `budget.max_issues_per_run` per run; no second issue on
        exactly the elements of an issue it already raised in this run. An
        issue that names none of the reviewer's rules is an observation: kind
        "observation", rule key "<agent>.observation", confidence 0.6, and its
        explanation says it is the agent's own observation. The company
        entities named are cited on the issue with their quotes.

        Returns:
            {"issue": number, "created": bool, "title"} when stored (plus
            "cited": the names of the company knowledge cited, when any),
            else {"error": why it was refused}.
        """
        cap = self.cfg.budget.max_issues_per_run
        if len(self.raised) >= cap:
            return {"error": f"refused: you may raise at most {cap} issues of your own per review"}
        title = _short(title, 160)
        explanation = " ".join(str(explanation or "").split())[:1500]
        next_step = " ".join(str(next_step or "").split())[:400]
        if not title or not explanation:
            return {"error": "refused: give a title and an explanation"}
        claims = check_wording(f"{title}. {explanation}. {next_step}")
        if claims:
            return {
                "error": f"refused: the wording claims {claims}. State what you found and where; "
                "never that a set, sheet or design is compliant, correct or safe."
            }
        ids = list(dict.fromkeys(str(i) for i in evidence_element_ids or [] if i))
        if not ids:
            return {"error": "refused: give at least one element id from a tool result"}
        key = (rule_key or "").strip()
        check = next((c for c in self.work.lookup + self.work.judged if c.spec.key == key), None)
        if key and check is None:
            return {
                "error": f"refused: {key!r} is not one of your rules in this review; leave "
                "rule_key out for an observation no rule covers"
            }
        if check is None and self.cfg.issues_need_rule:
            return {
                "error": "refused: name the rule_key of the rule this issue is about; each of "
                "your issues must quote its passage"
            }
        chosen: list[dict] = []
        if company_entity_ids:
            with session_scope() as session:
                try:
                    chosen = cite_entities(session, self.run.project_id, company_entity_ids)
                except ValueError as exc:
                    return {"error": f"refused: {exc}"}
        with session_scope() as session:
            # Only the current revision of each sheet in this project counts.
            index = ProjectIndex.load(session, self.run.project_id)
            unknown = [i for i in ids if i not in index.elements]
            if unknown:
                return {
                    "error": f"refused: not elements of a current sheet in this project: "
                    f"{unknown[:5]}. Use element ids from a tool result."
                }
            past = self.run.past(session)
            copied = (
                past.copied_details(
                    f"{title}. {explanation}. {next_step}", self.run.current_identifiers()
                )
                if past is not None
                else []
            )
            if copied:
                named = ", ".join(json.dumps(c) for c in copied[:5])
                return {
                    "error": f"refused: the wording copies details of an old job from past review "
                    f"comments ({named}). Write about this set, with its own tags, sheets and "
                    "values; keep only the reviewers' voice."
                }
            same = self._issue_on_same_elements(session, set(ids))
            if same is not None:
                return {"error": f"refused: issue {same} is already pinned on these elements"}
            els = [index.elements[i] for i in ids][:10]
            sheet = index.sheet_number(els[0].revision_id)
            evidence = [
                evidence_item(
                    e.revision_id, e.bbox_pt, element_id=e.id, bbox_mm=e.bbox_mm, label=e.mark
                )
                for e in els
            ]
            keys = [
                element_key(
                    e.type,
                    index.sheet_number(e.revision_id),
                    e.tag,
                    e.attributes,
                    e.bbox_pt,
                    e.body_text if e.type == "reference" else None,
                )
                for e in els
            ]
            if check is not None:
                spec = check.spec
                body = (
                    f"{explanation}\n\nRaised by the {self.cfg.name} while checking the rule "
                    f'"{spec.text}". It needs a person\'s review.'
                )
                if spec.source_document_id and not spec.pattern_id:
                    title, body = company_wording(spec, title, body, sheet)
                    if spec.source_quote:
                        evidence[0]["quote"] = spec.source_quote
                stored_key, kind, confidence = spec.key, "rule", RULE_ISSUE_CONFIDENCE
            else:
                body = (
                    f"{explanation}\n\nThis is the {self.cfg.name}'s own observation: no rule "
                    "raised it. It needs a person's review."
                )
                stored_key, kind = f"{self.cfg.id}.observation", "observation"
                confidence = OBSERVATION_CONFIDENCE
            res = store_finding(
                session,
                project_id=self.run.project_id,
                run_id=self.run.run_id,
                author_id=self.cfg.id,
                title=title[:200],
                body=make_honest(body),
                evidence=evidence,
                fingerprint=compute_fingerprint(stored_key, keys, [sheet], "agent"),
                rule_id=check.spec.rule_id if check is not None else None,
                rule_key=stored_key,
                kind=kind,
                confidence=confidence,
                source_document_id=check.spec.source_document_id if check is not None else None,
                source_page=check.spec.source_page if check is not None else None,
                source_quote=check.spec.source_quote if check is not None else None,
                recommendation=next_step,
            )
            session.flush()
            if res.suppressed:
                return {"error": "refused: a person dismissed this issue; it stays dismissed"}
            self.run.announce(session, self.work, [res], cite=chosen)
            number, created = res.finding.number, res.created
            stored = cited_on(res.finding)
        if number is not None:
            self.raised.append(number)
        out: dict[str, Any] = {"issue": number, "created": created, "title": title}
        cited = [c["name"] for c in stored if c.get("source_kind") != "review_comment"]
        if cited:
            out["cited"] = cited
        before = [c for c in stored if c.get("source_kind") == "review_comment"]
        if before:
            # The past comments it now cites: the same problem, raised on other jobs.
            out["raised_before"] = [
                {"quoted_text": c["text"], "reviewer_role": c["reviewer_role"]} for c in before
            ]
        return out

    def _issue_on_same_elements(self, session: Session, ids: set[str]) -> int | None:
        # An issue this agent already raised in this run (by a rule or itself) on
        # exactly these elements. Another agent's issue does not count: the
        # company assistant quotes its passage even where a built-in rule overlaps.
        rows = session.exec(
            select(Finding).where(
                Finding.run_id == self.run.run_id, Finding.author_id == self.cfg.id
            )
        ).all()
        for f in rows:
            pinned = {e.get("element_id") for e in f.evidence or [] if e.get("element_id")}
            if pinned and pinned == ids and f.status != "dismissed":
                return f.number
        return None

    # --- after the agent's run ----------------------------------------------------

    async def finish_unreached(self, reason: str) -> list[str]:
        """Run what needs no model and the agent did not reach; record the rest.

        Lookup rules and the revision comparison it did not run are run by
        the engine now, as a step of its own on the work card. Judged checks
        it did not reach are recorded "not completed" with `reason`.

        Args:
            reason: Why they were not reached, e.g. "the agent stopped at its
                limit of 25 model requests".

        Returns:
            The judged checks not completed, e.g. ["wet-areas rule on A-201"].
        """
        pending = [c for c in self.work.lookup if c.spec.key not in self.work.lookup_done]
        if pending:
            self._steps += 1
            step = f"tool-{self._steps}"
            label = "Running the lookup rules it did not run"
            self.run.step(self.work, step, label)
            issues = 0
            for check in pending:
                summary = _lookup_check(self.run, self.work, check)
                issues += len((summary or {}).get("issues", []))
                self._progress()
                await asyncio.sleep(0)
            self.run.step(
                self.work,
                step,
                f"The rule engine ran {_plural(len(pending), 'lookup rule')} it did not reach: "
                f"{_plural(issues, 'issue')}",
                done=True,
                detail=reason,
            )
        if self.work.cross_revisions and not self.work.cross_done:
            self._steps += 1
            step = f"tool-{self._steps}"
            self.run.step(self.work, step, "Comparing revisions it did not compare")
            summary, _stored, notices = _cross_check(self.run, self.work)
            self.run.step(
                self.work,
                step,
                f"The engine compared the revisions: {_plural(len(summary['issues']), 'issue')}, "
                f"{_plural(notices, 'notice')} drafted",
                done=True,
                detail=reason,
            )
            self._progress()
        missed = []
        with session_scope() as session:
            for check in self.work.judged:
                for rev in check.scope:
                    if (check.spec.key, rev) in self.work.judged_done:
                        continue
                    self.work.judged_done.add((check.spec.key, rev))
                    detail = f"not judged: {reason}"
                    session.add(_cr(self.run, self.work, check, rev, "not_completed", detail))
                    self.work.checks_done += 1
                    missed.append(f"{check.spec.key} on {self.run.index.sheet_number(rev)}")
        if missed:
            self._progress()
        return missed


def _judge_failed(error: BaseException, check: _Check, rev: str) -> JudgeOutcome:
    # A judged check that crashed is recorded "not completed"; a cancel goes on.
    if isinstance(error, asyncio.CancelledError):
        raise error
    log.warning("judged check %s failed: %s", check.spec.key, type(error).__name__)
    return JudgeOutcome("not_completed", "the check could not be run")


def describe_tool_call(name: str, args: dict, result: dict) -> tuple[str, str]:
    """Say in plain words what one reviewer tool call did, for its work card.

    Args:
        name: The tool, e.g. "run_rule_checks".
        args: The arguments it was called with.
        result: What it returned.

    Returns:
        (label, detail), e.g. ("Ran 10 lookup rules: 9 issues", "issues 1, 2, 3, …").
        For a refused or failed call the label says so and the detail gives why.
    """
    started = _STARTED.get(name, name.replace("_", " "))
    if "error" in result:
        return f"{started}: not done", _short(str(result["error"]), 200)
    sheet = args.get("sheet_number") or ""
    if name == "run_rule_checks":
        rules = result.get("rules") or []
        issues = [i for r in rules for i in r.get("issues", [])]
        label = f"Ran {_plural(len(rules), 'lookup rule')}: {_plural(len(issues), 'issue')}"
        judged = [r["rule_key"] for r in result.get("judged_rules") or []]
        detail = f"Issues {_numbers(issues)}" if issues else "Nothing flagged"
        if judged:
            detail += f". Judged rules to check: {', '.join(judged)}"
        return label, detail
    if name == "judge_rule":
        sheets = result.get("sheets") or []
        flagged = sum(1 for s in sheets if s.get("outcome") == "flagged")
        where = ", ".join(s["sheet"] for s in sheets) or "no sheet"
        label = f"Judged “{_short(result.get('rule', ''), 60)}” on {where}: {flagged} flagged"
        return label, "; ".join(f"{s['sheet']} {s['outcome'].replace('_', ' ')}" for s in sheets)
    if name == "check_revisions":
        issues = result.get("issues") or []
        label = (
            f"Compared {_plural(len(result.get('compared') or []), 'revision')} and followed "
            f"links: {_plural(len(issues), 'issue')}, "
            f"{_plural(len(result.get('notices') or []), 'notice')} drafted"
        )
        return label, _short(result.get("message") or result.get("note") or "", 240)
    if name == "raise_issue":
        return f"Raised issue {result.get('issue')}: {result.get('title')}", ""
    if name == "get_schedule":
        kind = args.get("kind")
        what = f"the {kind} schedule" if kind else "the schedules"
        on = f" on {sheet}" if sheet else ""
        return f"Read {what}{on}: {_plural(int(result.get('count') or 0), 'row')}", ""
    if name == "get_sheet_text":
        notes = len(result.get("notes") or [])
        return f"Read the title block and notes of {result.get('sheet_number') or sheet}", (
            _plural(notes, "note block")
        )
    if name == "query_elements":
        what = " ".join(
            str(v) for v in (args.get("type"), args.get("tag"), args.get("discipline")) if v
        )
        on = f" on {sheet}" if sheet else ""
        count = int(result.get("count") or 0)
        return f"Looked up {what or 'elements'}{on}: {count} found", ""
    if name == "measure":
        value = result.get("distance_mm")
        what = args.get("tag") or "a dimension"
        reads = result.get("dimension_text_mm")
        return f"Measured {what}: {value} mm" if value is not None else f"Measured {what}", (
            f"The dimension reads {reads} mm" if reads is not None else ""
        )
    if name == "search_knowledge":
        query = _short(args.get("query") or "", 60)
        return f"Searched the knowledge base for “{query}”: {result.get('count', 0)} found", ""
    if name == "search_company_knowledge":
        query = _short(args.get("query") or "", 60)
        passages = len(result.get("passages") or [])
        comments = len(result.get("past_comments") or [])
        quoted = [_plural(passages, "passage")] if passages else []
        quoted += [_plural(comments, "past review comment")] if comments else []
        return f"Searched the company knowledge for “{query}”: {result.get('count', 0)} found", (
            " and ".join(quoted) + " quoted" if quoted else ""
        )
    if name == "past_review_patterns":
        about = " ".join(str(v) for v in (args.get("role"), args.get("subject")) if v)
        what = f" ({_short(about, 40)})" if about else ""
        patterns = result.get("patterns") or []
        detail = "; ".join(_short(p.get("title") or "", 60) for p in patterns[:3])
        return (
            f"Read what past reviewers keep flagging{what}: "
            f"{_plural(len(patterns), 'recurring problem')}",
            detail,
        )
    if name == "company_context":
        subject = _short(args.get("subject") or "", 40)
        past = len(result.get("past_issues") or []) + len(result.get("raised_before") or [])
        detail = f"{_plural(past, 'past issue')} from earlier jobs" if past else ""
        return f"Read the company knowledge about {subject}: {result.get('count', 0)} items", detail
    if name == "explain_links":
        center = result.get("center") or args.get("tag") or "an element"
        return f"Followed the links from {center}: {result.get('count', 0)} links", ""
    if name == "find_linked":
        what = args.get("tag") or "an element"
        return f"Found {_plural(int(result.get('count') or 0), 'link')} from {what}", ""
    if name == "compare_revisions":
        changes = len(result.get("element_changes") or [])
        return f"Compared the revisions of {sheet}: {_plural(changes, 'change')}", ""
    return started, ""


def _stop_reason(exc: BaseException, cfg: AgentConfig) -> tuple[str, str]:
    # (status, reason) for a reviewer run that did not finish.
    from pydantic_ai.exceptions import (
        AgentRunError,
        ContentFilterError,
        ModelAPIError,
        RunTimedOut,
        UsageLimitExceeded,
    )

    if isinstance(exc, UsageLimitExceeded):
        return "stopped", (
            f"the agent stopped at its limit of {cfg.budget.max_model_requests} model requests"
        )
    if isinstance(exc, RunTimedOut):
        return "stopped", f"the agent stopped at its time limit of {cfg.budget.timeout_s:.0f} s"
    if isinstance(exc, ContentFilterError):
        return "failed", "the model declined to continue"
    if isinstance(exc, ModelAPIError):
        return "failed", "the model service failed"
    if isinstance(exc, AgentRunError):
        return "failed", "the model did not follow the tool protocol"
    return "failed", "the agent failed"


async def _agent_review(run: _Run, work: _AgentWork) -> None:
    """Run one reviewer as a Pydantic AI agent, then finish what it did not reach."""
    from pydantic_ai.usage import UsageLimits

    from agents.factory import build_agent
    from agents.tools import TurnContext
    from llm.models import agent_model, model_settings

    cfg = work.cfg
    # The same first sheet as offline; run_review clears the presence there at the end.
    rule_first = next((c.scope[0] for c in work.lookup + work.judged if c.scope), None)
    first = rule_first or next(iter(work.cross_revisions), None)
    run.presence(work, first, None, "Starting its review")
    _read_step(run, work, work.scope_sheets(run.index))
    if not work.has_work():
        run.agent_reports[cfg.id] = {
            "status": "finished",
            "summary": "Nothing to check in this review.",
            "issues_raised": [],
            "checks_not_completed": [],
            "model_requests": 0,
        }
        return
    session = ReviewerSession(run, work)
    deps = TurnContext(project_id=run.project_id, sink=run.sink, agent=cfg, review=session)
    model = agent_model(f"agent:{cfg.id}", run.run_id)
    status, reason, summary = "finished", "", ""
    try:
        result = await build_agent(cfg).run(
            session.brief(),
            deps=deps,
            model=model,
            model_settings=model_settings("reviewer"),
            usage_limits=UsageLimits(request_limit=cfg.budget.max_model_requests),
            timeout=cfg.budget.timeout_s,
        )
        summary = result.output.summary
    except Exception as exc:  # noqa: BLE001 - reported on the card and the run; issues stay
        status, reason = _stop_reason(exc, cfg)
        log.warning("reviewer %s %s: %s", cfg.id, status, type(exc).__name__)
    missed = await session.finish_unreached(reason or "the agent finished without judging it")
    if status == "finished":
        # The model's words when they make no claim of compliance; else the facts.
        facts = _facts(run, work, session)
        summary = make_honest(summary.strip(), fallback=facts) or facts
    else:
        summary = f"Stopped early: {reason}. The issues it stored are kept."
    counts = f"{_plural(len(work.findings), 'issue')}" + (
        f", {len(session.raised)} raised itself" if session.raised else ""
    )
    run.agent_reports[cfg.id] = {
        "status": status,
        "summary": summary,
        "issues_raised": list(session.raised),
        "checks_not_completed": missed,
        "model_requests": model.responses,
    }
    run.step(work, "report", f"Report: {counts}", done=True, detail=summary)
    run.sink.progress(run.state())
    if rule_first is None and first is not None:
        run.presence(work, first, None, "done")


def _facts(run: _Run, work: _AgentWork, session: ReviewerSession) -> str:
    # A reviewer's summary told from what it did, for when its own will not do.
    sheets = work.scope_sheets(run.index)
    rules = len(work.lookup) + len(work.judged)
    did = [f"Checked {_plural(len(sheets), 'sheet')}"]
    if rules:
        did.append(f"against {_plural(rules, 'rule')}")
    if work.cross_revisions:
        did.append(f"and compared {_plural(len(work.cross_revisions), 'new revision')}")
    text = " ".join(did) + f"; {_plural(len(work.findings), 'issue')} raised"
    if session.raised:
        text += f", {len(session.raised)} of them its own observations"
    return text + ". The issues need a person's review."


def _select_agents(agent_ids: list[str] | None) -> list[AgentConfig]:
    configs = get_agent_configs()
    reviewers = [c for c in configs.values() if c.kind == "reviewer"]
    if not agent_ids:
        return [c for c in reviewers if "on_request" in c.triggers and c.id != "cross-discipline"]
    wanted = set(agent_ids)
    return [c for c in reviewers if c.id in wanted]


async def run_review(
    project_id: str,
    agent_ids: list[str] | None = None,
    scope: dict | None = None,
    sink: EventSink | None = None,
    visitor_id: str | None = None,
) -> ReviewOutcome:
    """Run a review with the chosen reviewers and stream its events.

    Online each reviewer is a Pydantic AI agent working with its tools;
    offline (no model key) each is the deterministic rule runner.

    Args:
        project_id: The project.
        agent_ids: Reviewer ids, e.g. ["architecture", "company-assistant"];
            empty runs every on-request reviewer except the cross-discipline check.
        scope: Narrowing, e.g. {"sheet_numbers": ["A-101"]}; None is the whole project.
        sink: Where events go; a silent sink when None.
        visitor_id: Who started it, for the hourly limit (checked by the caller).

    Returns:
        The outcome with the run report; online, the report also holds each
        reviewer's own report under "agent_reports". Findings stay stored if
        the task is cancelled; the run is then marked "stopped" and the cancel
        propagates.
    """
    from llm.models import agents_online

    sink = sink or NullSink()
    scope = dict(scope or {})
    agents = _select_agents(agent_ids)
    online = agents_online()
    with session_scope() as session:
        index, works, plan = _plan(session, project_id, agents, scope)
        sources = len(company_scope(session, project_id=project_id).documents)
        past = _read_safely(session, lambda: PastReviews(session, project_id), "past reviews")
        run_row = Run(
            project_id=project_id,
            kind="review",
            agent_ids=[w.cfg.id for w in works],
            scope=scope,
            visitor_id=visitor_id,
            status="running",
            report={"plan": plan},
        )
        session.add(run_row)
        session.flush()
        run_id = run_row.id
    run = _Run(run_id, project_id, works, sink, index)
    run.company_sources = sources
    run.use_past(past)
    sink.progress(run.state())

    def extra() -> dict | None:
        return {"agent_reports": run.agent_reports} if online else None

    status = "failed"
    try:
        if online:
            sink.step("review_agents")
            async with asyncio.TaskGroup() as tg:
                for work in works:
                    tg.create_task(_agent_review(run, work))
            sink.step("review_agents", finished=True)
        else:
            sink.step("lookup_checks")
            async with asyncio.TaskGroup() as tg:
                for work in works:
                    tg.create_task(_lookup_phase(run, work))
            sink.step("lookup_checks", finished=True)
            sink.step("judged_checks")
            async with asyncio.TaskGroup() as tg:
                for work in works:
                    tg.create_task(_judged_offline(run, work))
            sink.step("judged_checks", finished=True)
        status = "finished"
    except asyncio.CancelledError:
        status = "stopped"
        _finish(run_id, status, extra())
        raise
    finally:
        if status == "failed":
            _finish(run_id, status, extra())
    report = _finish(run_id, status, extra())
    if run.first_finding_s is not None:
        report["first_finding_s"] = round(run.first_finding_s, 3)
    for work in works:
        run.presence(
            work,
            next((c.scope[0] for c in work.lookup + work.judged if c.scope), None),
            None,
            "done",
        )
    sink.progress(run.state("finished"))
    sink.custom("run.report", report)
    with session_scope() as session:
        found = [session.get(Finding, fid) for fid in run.found]
        outs = findings_out(session, [f for f in found if f is not None])
    return ReviewOutcome(
        run_id=run_id,
        report=report,
        findings=outs,
        new_count=len(run.new_ids),
        notices=run.notices,
        unconfirmed_rules=int(plan.get("unconfirmed", 0)),
    )


def _finish(run_id: str, status: str, extra: dict | None = None) -> dict:
    with session_scope() as session:
        row = session.get(Run, run_id)
        if row is None:
            return {}
        if row.status != "running" and row.status == status:
            return {k: v for k, v in (row.report or {}).items() if k not in ("plan", "message")}
        row.status = status
        return finish_run_report(session, row, extra)
