"""Score stored findings against a sample set's answer key (R23.1 to R23.3).

A finding matches an answer-key item when it is on the item's sheet and
names the same element, or (when one of the two names no element) comes
from the same kind of rule; when both have a world position the finding
must also lie within 500 mm of the item (R23.2). Cross-discipline items
match a mismatch or review-needed finding on the affected sheet that names
the affected or the changed element.

Low-confidence findings (below 0.5) are hidden by default in the product,
so they are reported separately and never counted as false alarms.

Use `score(session, project_id, answer_key)`; `evals/run.py` prints it.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from sqlmodel import Session, select

from index.models import Element, Finding, LlmCall, Rule, Sheet, SheetRevision
from rules.dsl import FIELD_LABELS

RADIUS_MM = 500.0
KIND_BY_OP = {
    "every_has_link": "tag-without-schedule-row",
    "every_row_has_tag": "schedule-row-without-tag",
    "reference_resolves": "reference-unresolved",
    "linked_values_equal": "size-mismatch",
    "field_present": "title-field-missing",
    "sheet_list_matches": "sheet-list-mismatch",
    "text_present": "note-missing",
}
KIND_BY_FINDING = {
    "mismatch": "cross-discipline-mismatch",
    "review_needed": "cross-discipline-review-needed",
    "possible_effect": "cross-discipline-possible-effect",
}
FIELD_BY_LABEL = {label: name for name, label in FIELD_LABELS.items()}


@dataclass
class FindingFacts:
    """What scoring needs to know about one finding.

    Attributes:
        id: The finding id.
        title: Its title.
        agent: The author agent id.
        rule_key: The rule it came from.
        kinds: Answer-key kinds it can stand for, e.g. {"company-checklist", "title-field-missing"}.
        sheets: Sheet numbers of its evidence.
        names: Element names it points at, upper case, e.g. {"D4"} or {"REVISION"}.
        positions: (sheet number, world mm point) per evidence item with a world box.
        confidence: Its confidence.
        model: The model that served it, for judged rules.
    """

    id: str
    title: str
    agent: str
    rule_key: str
    kinds: set[str]
    sheets: set[str]
    names: set[str]
    positions: list[tuple[str, tuple[float, float]]]
    confidence: float
    model: str | None


@dataclass
class ScoreResult:
    """The outcome of scoring one project against one answer key.

    Attributes:
        found: Answer-key ids matched by at least one finding, with the matching finding titles.
        missed: Answer-key items no finding matched.
        false_alarms: Default-visible findings that match no answer-key item.
        low_confidence: Findings below 0.5 (not counted either way).
        matched_findings: Ids of findings that matched an item.
        facts: Every finding's facts.
    """

    found: dict[str, list[str]] = field(default_factory=dict)
    missed: list[dict] = field(default_factory=list)
    false_alarms: list[FindingFacts] = field(default_factory=list)
    low_confidence: list[FindingFacts] = field(default_factory=list)
    matched_findings: set[str] = field(default_factory=set)
    facts: list[FindingFacts] = field(default_factory=list)


def load_answer_key(path: Path) -> list[dict]:
    """Return the answer-key items of a sample set, in file order."""
    return list(yaml.safe_load(path.read_text(encoding="utf-8")) or [])


def finding_facts(session: Session, project_id: str) -> list[FindingFacts]:
    """Collect the facts of every finding in a project, oldest first.

    Args:
        session: Open database session.
        project_id: The project.

    Returns:
        One `FindingFacts` per finding. Empty if there are none.
    """
    findings = list(
        session.exec(
            select(Finding).where(Finding.project_id == project_id).order_by(Finding.created_at)
        )
    )
    rules = {r.id: r for r in session.exec(select(Rule).where(Rule.project_id == project_id))}
    numbers = dict(
        session.exec(
            select(SheetRevision.id, Sheet.sheet_number)
            .join(Sheet, Sheet.id == SheetRevision.sheet_id)
            .where(SheetRevision.project_id == project_id)
        ).all()
    )
    element_ids = {
        e.get("element_id") for f in findings for e in f.evidence or [] if e.get("element_id")
    }
    elements = (
        {e.id: e for e in session.exec(select(Element).where(Element.id.in_(element_ids)))}
        if element_ids
        else {}
    )
    out = []
    for f in findings:
        rule = rules.get(f.rule_id or "")
        kinds: set[str] = set()
        if f.kind in KIND_BY_FINDING:
            kinds.add(KIND_BY_FINDING[f.kind])
        if rule is not None:
            kinds.add(
                KIND_BY_OP.get((rule.plan or {}).get("op", ""), "judged")
                if rule.kind == "lookup"
                else "judged"
            )
            if rule.source_document_id:
                kinds.add("company-checklist")
        names: set[str] = set()
        positions: list[tuple[str, tuple[float, float]]] = []
        sheets: set[str] = set()
        for ev in f.evidence or []:
            sheet = numbers.get(ev.get("sheet_revision_id", ""), "")
            sheets.add(sheet)
            el = elements.get(ev.get("element_id") or "")
            if el is not None:
                mark = el.tag or (el.attributes or {}).get("mark")
                if mark:
                    names.add(str(mark).upper())
                if el.type == "reference" and el.text:
                    names.add(el.text.strip().upper())
            label = (ev.get("label") or "").strip()
            if label.startswith("Title block: "):
                field_label = label.removeprefix("Title block: ")
                names.add(FIELD_BY_LABEL.get(field_label, field_label).upper())
            if label == "Notes":
                names.update({"NOTES", "GENERAL NOTES"})
            box = ev.get("bbox_mm")
            if box and len(box) == 4:
                positions.append((sheet, ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)))
        out.append(
            FindingFacts(
                id=f.id,
                title=f.title,
                agent=f.author_id,
                rule_key=f.rule_key or f.kind,
                kinds=kinds,
                sheets=sheets - {""},
                names=names,
                positions=positions,
                confidence=f.confidence,
                model=f.model_served,
            )
        )
    return out


def _near(item: dict, facts: FindingFacts) -> bool:
    near = item.get("near_mm")
    pts = [p for s, p in facts.positions if s == item.get("sheet")]
    if not near or not pts:
        return True  # no world position on one side: match by name or rule only
    return min(math.dist(near, p) for p in pts) <= RADIUS_MM


def matches(item: dict, facts: FindingFacts) -> bool:
    """Return whether a finding matches an answer-key item (R23.2)."""
    if "affected" in item:
        affected, trigger = item["affected"], item.get("trigger", {})
        kind_ok = bool(
            facts.kinds & {"cross-discipline-mismatch", "cross-discipline-review-needed"}
        )
        names = {str(affected.get("element", "")).upper(), str(trigger.get("element", "")).upper()}
        return kind_ok and affected.get("sheet") in facts.sheets and bool(facts.names & names)
    if item.get("sheet") not in facts.sheets:
        return False
    element = str(item.get("element") or "").upper()
    if element and facts.names:
        named = element in facts.names
    else:
        named = item.get("kind") in facts.kinds
    return named and _near(item, facts)


def score(session: Session, project_id: str, answer_key: list[dict]) -> ScoreResult:
    """Score a project's findings against an answer key.

    Args:
        session: Open database session.
        project_id: The evaluated project.
        answer_key: Items from `load_answer_key`.

    Returns:
        Found, missed, false alarms and low-confidence findings.
    """
    result = ScoreResult(facts=finding_facts(session, project_id))
    visible = [f for f in result.facts if f.confidence >= 0.5]
    result.low_confidence = [f for f in result.facts if f.confidence < 0.5]
    for item in answer_key:
        hits = [f for f in visible if matches(item, f)]
        if hits:
            result.found[item["id"]] = [h.title for h in hits]
            result.matched_findings.update(h.id for h in hits)
        else:
            result.missed.append(item)
    result.false_alarms = [f for f in visible if f.id not in result.matched_findings]
    return result


def breakdowns(session: Session, project_id: str, result: ScoreResult) -> dict:
    """Return per-agent, per-rule and per-served-model tables (R23.3).

    Args:
        session: Open database session.
        project_id: The evaluated project.
        result: The score.

    Returns:
        {"agents": {agent: {"findings", "matched", "false_alarms"}},
         "rules": {rule_key: {...same}}, "models": {model: requests}}.
    """
    agents: dict[str, Counter] = defaultdict(Counter)
    rules: dict[str, Counter] = defaultdict(Counter)
    for f in result.facts:
        if f.confidence < 0.5:
            agents[f.agent]["low_confidence"] += 1
            rules[f.rule_key]["low_confidence"] += 1
            continue
        for table, key in ((agents, f.agent), (rules, f.rule_key)):
            table[key]["findings"] += 1
            table[key]["matched" if f.id in result.matched_findings else "false_alarms"] += 1
    # The evaluation database holds only this evaluation, so every model
    # request in it counts (rule compiling and proposals have no run id).
    calls = list(session.exec(select(LlmCall)))
    models = Counter(c.model_served or f"(no model: {c.status})" for c in calls)
    return {"agents": dict(agents), "rules": dict(rules), "models": dict(models)}
