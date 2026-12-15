"""Run reports: what was checked, what was found, and what was not checked (R19.4, R19.7).

`build_report()` assembles the `RunReport` shape (types.ts) from the
database: check results per agent and per rule, findings raised in the run,
model requests grouped by served model, checks not completed, and rules not
run. It also returns `rules`, one line per rule in scope (P9), which the
TypeScript type does not list yet.

The plan stored in `run.report["plan"]` when the run starts gives each
agent's total number of checks and the rules in scope, so a stopped run can
report the checks it never reached.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime

from sqlmodel import Session, select

from agents.config import agent_name
from index.models import CheckResult, Finding, LlmCall, Rule, Run, Sheet, SheetRevision, utcnow


def _aware(dt: datetime | None) -> datetime | None:
    # SQLite gives back naive datetimes; every stored time is UTC.
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _sheet_numbers(session: Session, revision_ids: set[str]) -> dict[str, str]:
    if not revision_ids:
        return {}
    rows = session.exec(
        select(SheetRevision.id, Sheet.sheet_number)
        .join(Sheet, Sheet.id == SheetRevision.sheet_id)  # type: ignore[arg-type]
        .where(SheetRevision.id.in_(revision_ids))  # type: ignore[attr-defined]
    ).all()
    return dict(rows)


def build_report(session: Session, run: Run) -> dict:
    """Return the run report in the `RunReport` shape, plus a per-rule list.

    Args:
        session: Open database session.
        run: The run, finished or still running.

    Returns:
        The report dict: run_id, kind, status, started_at, finished_at,
        duration_s, agents, models, not_completed, not_run, scope_statement,
        `rules` (every rule in scope with its counts, overall status and
        `scope`: "company" for a rule of the workspace's company library,
        "project" otherwise), `company_rules` (how many of them are company
        rules), `findings_total`, and
        for an online review `agent_reports` (per reviewer id: status,
        summary, issues_raised, checks_not_completed, model_requests).
    """
    plan = (run.report or {}).get("plan", {})
    results = list(session.exec(select(CheckResult).where(CheckResult.run_id == run.id)))
    rule_ids = {r.rule_id for r in results if r.rule_id} | set(plan.get("rule_ids", []))
    rules = (
        {r.id: r for r in session.exec(select(Rule).where(Rule.id.in_(rule_ids)))}
        if rule_ids
        else {}
    )  # type: ignore[attr-defined]
    numbers = _sheet_numbers(
        session,
        {r.sheet_revision_id for r in results if r.sheet_revision_id}
        | set(plan.get("sheet_revision_ids", [])),
    )
    findings = list(session.exec(select(Finding).where(Finding.run_id == run.id)))

    agents = []
    for agent_id in run.agent_ids or []:
        mine = [r for r in results if r.agent_id == agent_id]
        counts = Counter(r.status for r in mine)
        total = int(plan.get("agents", {}).get(agent_id, {}).get("checks_total", len(mine)))
        agents.append(
            {
                "id": agent_id,
                "name": agent_name("agent", agent_id),
                "checks_total": max(total, len(mine)),
                "checks_done": len(mine),
                "passed": counts.get("passed", 0),
                "flagged": counts.get("flagged", 0),
                "not_applicable": counts.get("not_applicable", 0),
                "not_completed": counts.get("not_completed", 0),
                "findings": sum(
                    1 for f in findings if f.author_id == agent_id and f.status != "dismissed"
                ),
            }
        )

    calls = list(session.exec(select(LlmCall).where(LlmCall.run_id == run.id)))
    served = Counter(c.model_served for c in calls if c.model_served and c.status == "ok")
    models = [{"model": m, "count": n} for m, n in served.most_common()]

    def rule_key(r: CheckResult) -> str:
        rule = rules.get(r.rule_id or "")
        return rule.key if rule else f"{r.agent_id}.compare"

    not_completed = [
        {
            "rule_key": rule_key(r),
            "sheet_number": numbers.get(r.sheet_revision_id or ""),
            "reason": r.detail,
        }
        for r in results
        if r.status == "not_completed"
    ]
    not_run = list(plan.get("not_run", []))

    # Per rule: counts and one overall status (P9).
    per_rule: dict[str, Counter] = defaultdict(Counter)
    for r in results:
        if r.rule_id:
            per_rule[r.rule_id][r.status] += 1
    planned = plan.get("rules", {})
    rules_out = []
    for rid, info in planned.items():
        c = per_rule.get(rid, Counter())
        done = sum(c.values())
        expected = int(info.get("checks", 0))
        if c.get("flagged"):
            status = "flagged"
        elif c.get("not_completed"):
            status = "not_completed"
        elif c.get("passed"):
            status = "passed"
        elif done:
            status = "not_applicable"
        else:
            status = "not_run" if expected else "not_applicable"
        rules_out.append(
            {
                "rule_id": rid,
                "rule_key": info.get("key"),
                "rule_text": info.get("text"),
                "agent_id": info.get("agent_id"),
                "kind": info.get("kind"),
                # "company" for a rule of the workspace's company library.
                "scope": info.get("scope") or "project",
                # The past reviews' recurring problem behind a suggested check; else None.
                "pattern_id": info.get("pattern_id"),
                "status": status,
                "passed": c.get("passed", 0),
                "flagged": c.get("flagged", 0),
                "not_applicable": c.get("not_applicable", 0),
                "not_completed": c.get("not_completed", 0),
            }
        )
        if run.status == "stopped" and done < expected:
            not_run.append(
                {
                    "rule_key": info.get("key"),
                    "reason": f"run stopped after {done} of {expected} checks",
                }
            )

    finished, started = _aware(run.finished_at), _aware(run.started_at)
    duration = (finished - started).total_seconds() if finished and started else None
    report = {
        "run_id": run.id,
        "kind": run.kind,
        "status": run.status,
        "started_at": started.isoformat() if started else None,
        "finished_at": finished.isoformat() if finished else None,
        "duration_s": round(duration, 2) if duration is not None else None,
        "agents": agents,
        "models": models,
        "not_completed": not_completed,
        "not_run": not_run,
        "scope_statement": scope_statement(
            run, plan, numbers, agents, not_completed, not_run, len(findings)
        ),
        "rules": rules_out,
        "company_rules": sum(1 for r in rules_out if r["scope"] == "company"),
        "findings_total": sum(1 for f in findings if f.status != "dismissed"),
    }
    agent_reports = (run.report or {}).get("agent_reports")
    if agent_reports:
        # Online reviews: what each reviewer agent said when it finished.
        report["agent_reports"] = agent_reports
    return report


def scope_statement(
    run: Run,
    plan: dict,
    numbers: dict[str, str],
    agents: list[dict],
    not_completed: list[dict],
    not_run: list[dict],
    finding_count: int,
) -> str:
    """Return one or two sentences stating what was checked (R21.2, R19.7).

    Args:
        run: The run.
        plan: The plan stored when the run started.
        numbers: Sheet revision id to sheet number.
        agents: The report's agent entries.
        not_completed: Checks not completed.
        not_run: Rules not run.
        finding_count: Findings raised in the run.

    Returns:
        e.g. "Checked 5 sheets (A-101, A-201, A-501, S-101, S-501) against
        10 rules (Architecture agent). 1 judged check was not completed."
        When company library rules ran, the rule count says how many, e.g.
        "against 16 rules, 6 of them from your company library".
    """
    if run.kind == "cross_discipline":
        text = (run.report or {}).get(
            "message"
        ) or "Compared new revisions with their previous revisions."
        return text
    sheets = sorted({numbers.get(r, "") for r in plan.get("sheet_revision_ids", [])} - {""})
    rule_count = len(plan.get("rules", {}))
    company = sum(1 for r in plan.get("rules", {}).values() if r.get("scope") == "company")
    names = ", ".join(a["name"] for a in agents) or "no agents"
    sheet_text = f"{len(sheets)} sheet{'s' if len(sheets) != 1 else ''}" + (
        f" ({', '.join(sheets)})" if sheets else ""
    )
    rules_text = f"{rule_count} rule{'s' if rule_count != 1 else ''}"
    if company:
        rules_text += f", {company} of them from your company library"
    parts = [f"Checked {sheet_text} against {rules_text} ({names})."]
    if finding_count == 0:
        parts.append(
            "These checks raised no findings; that does not mean the set has no problems, "
            "only that these checks found none."
        )
    if not_completed:
        n = len(not_completed)
        reasons = sorted({x["reason"] for x in not_completed})
        parts.append(
            f"{n} check{'s were' if n != 1 else ' was'} not completed ({'; '.join(reasons)})."
        )
    if not_run:
        n = len(not_run)
        parts.append(f"{n} rule{'s were' if n != 1 else ' was'} not run (listed in the report).")
    return " ".join(parts)


def finish_run_report(session: Session, run: Run, extra: dict | None = None) -> dict:
    """Build the report, store it on the run (keeping the plan) and return it.

    Args:
        session: Open database session (flushed, not committed).
        run: The run, with its final status set.
        extra: More keys to keep on the stored report, e.g. {"message": "..."}.

    Returns:
        The report as `build_report` returns it.
    """
    if run.finished_at is None and run.status != "running":
        run.finished_at = utcnow()
    stored = dict(run.report or {})
    stored.update(extra or {})
    run.report = stored
    report = build_report(session, run)
    run.report = {**stored, **report}
    session.add(run)
    session.flush()
    return report


def report_for(session: Session, run: Run) -> dict:
    """Return a run's report: the stored one when finished, else built live."""
    if run.status != "running" and (run.report or {}).get("run_id"):
        return {k: v for k, v in run.report.items() if k not in ("plan", "message")}
    return build_report(session, run)
