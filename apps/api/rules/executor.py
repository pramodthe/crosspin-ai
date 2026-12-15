"""Run lookup rules over the element index and turn flags into finding drafts.

No model is used here (R14.3). The review orchestrator (`agents/review.py`)
calls `execute_lookup()` per rule, writes one check result per sheet and
passes each draft to `rules.findings_store.store_finding`.

Scope: a rule's own `scope` decides which sheets it applies to; the agent's
scope is used for rules that do not state one; a run can narrow both (to some
sheets or one discipline). `sheets_with: [note]` in a rule's scope keeps only
sheets that have at least one element of those types.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session

from index.models import CompanyDocument, Rule
from rules.dsl import (
    DEFAULT_TEMPLATES,
    Flag,
    PlanResult,
    ProjectIndex,
    parse_plan,
    render,
    run_plan,
    template_for_plan,
)
from rules.findings_store import compute_fingerprint, element_key, evidence_item


@dataclass
class RuleSpec:
    """A rule as the engine needs it, detached from the database session.

    Attributes:
        rule_id: The stored rule's id.
        key: e.g. "arch-core.tag-has-schedule-row".
        text: The plain-English rule.
        kind: "lookup" or "judged".
        plan: The check plan (lookup rules).
        scope: The rule's own scope, e.g. {"disciplines": ["architectural"]}.
        finding_template: {"title": ..., "body": ..., "severity": ...}.
        source_document_id: The company document it came from, if any.
        source_document_name: That document's file name.
        source_page: The page of the quoted passage.
        source_quote: The passage, word for word.
        pattern_id: For a check suggested by past reviews, its recurring
            problem (`ReviewPattern`); None otherwise.
        pattern_title: That problem's title, e.g. "Window and door tags
            missing from the schedule".
    """

    rule_id: str | None
    key: str
    text: str
    kind: str
    plan: dict = field(default_factory=dict)
    scope: dict = field(default_factory=dict)
    finding_template: dict = field(default_factory=dict)
    source_document_id: str | None = None
    source_document_name: str | None = None
    source_page: int | None = None
    source_quote: str | None = None
    pattern_id: str | None = None
    pattern_title: str | None = None

    @classmethod
    def from_rule(
        cls, rule: Rule, doc: CompanyDocument | None = None, pattern: dict | None = None
    ) -> RuleSpec:
        """Return the spec of a stored rule (and its company document, if any).

        Args:
            rule: The stored rule.
            doc: The company document it quotes, if any.
            pattern: For a check suggested by past reviews, its recurring
                problem ({"id", "title", ...} from
                `rules.selection.ProjectRules.patterns`). Its issues then
                quote no passage: they cite the past comments instead.
        """
        if pattern is not None:
            return cls(
                rule_id=rule.id,
                key=rule.key,
                text=rule.text,
                kind=rule.kind,
                plan=dict(rule.plan or {}),
                scope=dict(rule.scope or {}),
                finding_template=dict(rule.finding_template or {}),
                pattern_id=pattern.get("id"),
                pattern_title=pattern.get("title") or None,
            )
        return cls(
            rule_id=rule.id,
            key=rule.key,
            text=rule.text,
            kind=rule.kind,
            plan=dict(rule.plan or {}),
            scope=dict(rule.scope or {}),
            finding_template=dict(rule.finding_template or {}),
            source_document_id=rule.source_document_id,
            source_document_name=doc.file_name if doc else None,
            source_page=rule.source_page,
            source_quote=rule.source_quote,
        )


@dataclass
class FindingDraft:
    """A finding ready for `store_finding`.

    Attributes:
        title: Short title.
        body: Explanation: what was found and where.
        evidence: Evidence items (at least one).
        fingerprint: Identity across runs.
        severity: "info", "check" or "warning".
        confidence: 0 to 1.
        kind: "rule" for rule findings.
        model_served: The model that judged it, for judged rules.
        revision_id: The sheet revision it is mainly about.
        recommendation: A suggested next step for a person; "" when there is none.
    """

    title: str
    body: str
    evidence: list[dict]
    fingerprint: str
    severity: str = "check"
    confidence: float = 1.0
    kind: str = "rule"
    model_served: str | None = None
    revision_id: str = ""
    recommendation: str = ""


def scope_revisions(
    index: ProjectIndex,
    rule_scope: dict | None,
    agent_disciplines: list[str] | None,
    run_scope: dict | None,
) -> list[str]:
    """Return the sheet revisions a rule applies to in a run, by sheet number.

    Args:
        index: The project snapshot.
        rule_scope: The rule's scope, e.g. {"disciplines": ["architectural"],
            "sheets_with": ["note"]}; empty uses the agent's disciplines.
        agent_disciplines: The agent's disciplines; empty means all.
        run_scope: The run's narrowing: {"sheet_revision_ids": [...]},
            {"sheet_numbers": ["A-101"]} and/or {"disciplines": [...]}.

    Returns:
        Sheet revision ids sorted by sheet number. Empty if none apply.
    """
    rule_scope = rule_scope or {}
    run_scope = run_scope or {}
    disciplines = rule_scope.get("disciplines") or agent_disciplines or []
    revs = []
    for rev_id, info in index.sheets.items():
        if disciplines and info.discipline not in disciplines:
            continue
        if run_scope.get("disciplines") and info.discipline not in run_scope["disciplines"]:
            continue
        if run_scope.get("sheet_revision_ids") and rev_id not in run_scope["sheet_revision_ids"]:
            continue
        numbers = [n.upper() for n in run_scope.get("sheet_numbers") or []]
        if numbers and info.sheet_number.upper() not in numbers:
            continue
        needed = rule_scope.get("sheets_with") or []
        if needed and not any(
            index.note_blocks(rev_id) if t == "note" else index.of_type(rev_id, t) for t in needed
        ):
            continue
        revs.append(rev_id)
    return sorted(revs, key=index.sheet_number)


def _template(rule: RuleSpec, op: str) -> dict[str, str]:
    base = template_for_plan(rule.plan) if rule.plan.get("op") == op else {}
    base = base or dict(DEFAULT_TEMPLATES.get(op, {"title": rule.text, "body": rule.text}))
    base.update({k: v for k, v in rule.finding_template.items() if isinstance(v, str) and v})
    return base


def company_wording(rule: RuleSpec, title: str, body: str, sheet: str) -> tuple[str, str]:
    """Word a company-rule finding as an item to check against its passage (R16.5, R16.6).

    Args:
        rule: The company rule, with its document name, page and quote.
        title: The plain finding title, e.g. "A-501 title block has no date".
        body: What was found, e.g. "No date was found in the title block of A-501."
        sheet: The sheet number, e.g. "A-501".

    Returns:
        (title, body), the body quoting the passage with document name and page.
    """
    doc = rule.source_document_name or "company document"
    page = f", page {rule.source_page}" if rule.source_page else ""
    new_title = f"Check {sheet} against {doc}: {title}"
    new_body = (
        f'Check {sheet} against this passage from {doc}{page}: "{rule.source_quote or rule.text}". '
        f"What was found: {body}"
    )
    return new_title, new_body


def flag_to_draft(rule: RuleSpec, flag: Flag, index: ProjectIndex, op: str) -> FindingDraft:
    """Turn one flag into a finding draft with evidence and fingerprint.

    Args:
        rule: The rule that raised it.
        flag: The flag.
        index: The project snapshot (for sheet numbers and boxes).
        op: The plan's primitive name, for the default wording.

    Returns:
        The draft. Evidence is the flag's elements, or its region when it has none.
    """
    tpl = _template(rule, op)
    values: dict[str, Any] = {"rule": rule.text, **flag.values}
    title = render(tpl["title"], values)
    body = render(tpl["body"], values)
    recommendation = render(tpl.get("recommendation", ""), values)
    sheet = index.sheet_number(flag.revision_id)
    # A check from past reviews cites the past comments on the issue itself
    # ("Raised before"); its wording stays the plain finding.
    if rule.source_document_id and not rule.pattern_id:
        title, body = company_wording(rule, title, body, sheet)
    if flag.elements:
        evidence = [
            evidence_item(
                el.revision_id,
                el.bbox_pt,
                element_id=el.id,
                bbox_mm=el.bbox_mm,
                label=(flag.labels[i] if i < len(flag.labels) else None),
            )
            for i, el in enumerate(flag.elements)
        ]
        keys = [
            element_key(
                el.type,
                index.sheet_number(el.revision_id),
                el.tag,
                el.attributes,
                el.bbox_pt,
                el.body_text if el.type == "reference" else None,
            )
            for el in flag.elements
        ]
    else:
        region = flag.region_pt or index.sheet_bbox(flag.revision_id)
        evidence = [
            evidence_item(flag.revision_id, region, label=flag.labels[0] if flag.labels else None)
        ]
        keys = []
    if rule.source_quote and evidence:
        evidence[0]["quote"] = rule.source_quote
    fingerprint = compute_fingerprint(rule.key, keys, [sheet], flag.discriminator)
    # An issue resting only on what the vision model read but the sheet's own
    # text or lines did not confirm is only as sure as those readings; one
    # confirmed or text-layer reading among them makes it sure.
    unconfirmed = [
        el.confidence
        for el in flag.elements
        if (el.attributes or {}).get("source") == "vision"
        and not (el.attributes or {}).get("confirmed")
    ]
    if len(unconfirmed) < len(flag.elements):
        unconfirmed = []
    return FindingDraft(
        title=title,
        body=body,
        evidence=evidence,
        fingerprint=fingerprint,
        severity=str(tpl.get("severity") or "check"),
        confidence=min(unconfirmed) if unconfirmed else 1.0,
        revision_id=flag.revision_id,
        recommendation=recommendation,
    )


def execute_lookup(
    rule: RuleSpec, index: ProjectIndex, scope: list[str]
) -> tuple[PlanResult, list[FindingDraft]]:
    """Run one lookup rule over the sheets in scope.

    Args:
        rule: A rule of kind "lookup".
        index: The project snapshot.
        scope: Sheet revision ids from `scope_revisions`.

    Returns:
        The status per sheet and one draft per flag, in the order found.
        Both empty-handed (no flags) when nothing was found.

    Raises:
        pydantic.ValidationError: If the rule's plan is invalid.
    """
    plan = parse_plan(rule.plan)
    result = run_plan(plan, index, scope)
    drafts = [flag_to_draft(rule, f, index, plan.op) for f in result.flags]
    return result, drafts


def dry_run_count(
    session: Session, project_id: str, plan: dict, rule_scope: dict | None = None
) -> int:
    """Count how many findings a lookup plan would raise on the project now (R14.2).

    Args:
        session: Open database session.
        project_id: The project.
        plan: The check plan.
        rule_scope: The rule's scope; empty means every sheet.

    Returns:
        The number of flags. 0 when nothing is ingested yet.

    Raises:
        pydantic.ValidationError: If the plan is invalid.
    """
    index = ProjectIndex.load(session, project_id)
    scope = scope_revisions(index, rule_scope, None, None)
    return len(run_plan(plan, index, scope).flags)
