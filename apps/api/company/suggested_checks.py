"""Suggested checks: each recurring problem becomes a company rule the Company agent runs.

`docs/company-knowledge-v2.md` section 3.5. A pattern whose problem matches
an existing check plan (`rules/dsl.py`) gets a lookup rule with that plan,
switched on; any other pattern gets a judged rule worded from its
description, switched off until a person turns it on (so offline reviews are
not cluttered with "not completed").

The checks that exist (`CHECKS`), by key:

    tag-has-schedule-row     every window and door tag has a schedule row
    schedule-row-has-tag     every schedule row has a tag
    reference-resolves       every detail reference points to a sheet in the set
    width-matches-schedule   a scheduled width equals the plan dimension
    title-revision / title-scale / title-date   a title block field is present
    waterproofing-note       the general notes mention waterproofing
    sheet-list-matches       the sheet list names exactly the sheets in the set

The rules live in one company rule list per workspace, "Past review checks"
(`key="review-patterns"`, `source="review_patterns"`, agent
"company-assistant", no project). Patterns that map to the same lookup check
share one rule (`review-patterns.<check key>`); a judged rule belongs to one
pattern (`review-patterns.p-<pattern id>`). Pattern rules are confirmed (a
person switches them, rather than confirming them), and have no source
document: a pattern can come from several files.

`check_for_plan()` tells which check a rule's plan is, so findings from the
built-in rules can be matched with the patterns too.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlmodel import Session, col, select

from index.models import ReviewPattern, Rule, RuleList, utcnow
from rules.compiler import JUDGED_INTERPRETATION
from rules.dsl import describe_plan, parse_plan, scope_for_plan, template_for_plan

LIST_KEY = "review-patterns"
LIST_SOURCE = "review_patterns"
LIST_NAME = "Past review checks"
AGENT_ID = "company-assistant"


@dataclass(frozen=True)
class Check:
    """One existing check plan a pattern can map to.

    Attributes:
        key: e.g. "tag-has-schedule-row".
        category: The pattern category it serves, e.g. "schedule".
        text: The check in plain words, shown as the rule's text.
        plan: The lookup plan (`rules/dsl.py`).
        disciplines: The sheets it applies to, as the built-in rules do.
    """

    key: str
    category: str
    text: str
    plan: dict
    disciplines: tuple[str, ...] = ("architectural",)


_WINDOW_DOOR = {"type": "tag", "tag_kind": ["window", "door"]}
_BOTH = ("architectural", "structural")

CHECKS: dict[str, Check] = {
    c.key: c
    for c in (
        Check(
            "tag-has-schedule-row",
            "schedule",
            "Every window and door tag has a row in its schedule.",
            {"op": "every_has_link", "select": _WINDOW_DOOR, "link": "scheduled_by"},
        ),
        Check(
            "schedule-row-has-tag",
            "schedule",
            "Every row of the window and door schedules has a tag on a plan or elevation.",
            {"op": "every_row_has_tag", "schedule_kind": ["window", "door"]},
        ),
        Check(
            "reference-resolves",
            "reference",
            "Every detail or section reference points to a sheet that is in the set.",
            {"op": "reference_resolves"},
        ),
        Check(
            "width-matches-schedule",
            "dimension",
            "A window or door's scheduled width agrees with its dimension on the plan.",
            {
                "op": "linked_values_equal",
                "select": _WINDOW_DOOR,
                "left": {
                    "link": "dimension_of",
                    "direction": "in",
                    "attribute": "value_mm",
                    "label": "dimension",
                },  # fmt: skip
                "right": {
                    "link": "scheduled_by",
                    "direction": "out",
                    "attribute": "width_mm",
                    "label": "scheduled width",
                },  # fmt: skip
                "tolerance": 10,
            },
        ),
        Check(
            "title-revision",
            "title_block",
            "Every sheet's title block has a revision.",
            {"op": "field_present", "fields": ["revision"]},
            _BOTH,
        ),
        Check(
            "title-scale",
            "title_block",
            "Every sheet's title block has a scale.",
            {"op": "field_present", "fields": ["scale"]},
            _BOTH,
        ),
        Check(
            "title-date",
            "title_block",
            "Every sheet's title block has a date.",
            {"op": "field_present", "fields": ["date"]},
            _BOTH,
        ),
        Check(
            "waterproofing-note",
            "waterproofing",
            "The general notes include a waterproofing note for wet areas.",
            {"op": "text_present", "terms": ["waterproof"], "heading": "general"},
        ),
        Check(
            "sheet-list-matches",
            "reference",
            "The sheet list names every sheet in the set, and only those sheets.",
            {"op": "sheet_list_matches"},
        ),
    )
}


def _normal_plan(plan: dict) -> dict:
    return parse_plan(plan).model_dump(exclude_none=True)


def check_for_plan(plan: dict | None) -> str | None:
    """Return which suggested check a rule's plan is, e.g. a built-in rule's.

    Args:
        plan: A lookup plan, e.g. {"op": "field_present", "fields": ["scale"]}.

    Returns:
        The check's key, e.g. "title-scale"; None for an empty, invalid or
        unknown plan. A text check matches on its terms, whatever its heading.
    """
    if not plan:
        return None
    try:
        wanted = _normal_plan(plan)
    except Exception:  # noqa: BLE001 - any invalid plan simply is not a known check
        return None
    for check in CHECKS.values():
        known = _normal_plan(check.plan)
        if wanted == known:
            return check.key
        if wanted.get("op") == "text_present" == known.get("op"):
            if sorted(wanted.get("terms", [])) == sorted(known.get("terms", [])):
                return check.key
        if wanted.get("op") == "field_present" == known.get("op"):
            if wanted.get("fields") == known.get("fields"):
                return check.key
    return None


def _template(plan: dict) -> dict:
    # The built-in rule's wording when one has the same plan, so findings from
    # a pattern check read like the built-in ones.
    from rules.seed import RuleFileError, load_rule_files

    template = template_for_plan(plan)
    key = check_for_plan(plan)
    try:
        files = load_rule_files() if key else []
    except RuleFileError:
        return template
    for rule_file in files:
        for entry in rule_file.rules:
            if entry.kind == "lookup" and check_for_plan(entry.plan) == key:
                return {**template, **entry.finding.model_dump(exclude_none=True)}
    return template


def pattern_rule_list(session: Session, workspace_id: str) -> RuleList:
    """Return the workspace's "Past review checks" list, making it on first use."""
    found = session.exec(
        select(RuleList).where(
            RuleList.workspace_id == workspace_id,
            RuleList.key == LIST_KEY,
            col(RuleList.project_id).is_(None),
        )
    ).first()
    if found is not None:
        return found
    rule_list = RuleList(
        workspace_id=workspace_id,
        project_id=None,
        key=LIST_KEY,
        name=LIST_NAME,
        agent_id=AGENT_ID,
        source=LIST_SOURCE,
    )
    session.add(rule_list)
    session.flush()
    return rule_list


def _lookup_rule(session: Session, rule_list: RuleList, check: Check) -> Rule:
    key = f"{LIST_KEY}.{check.key}"
    found = session.exec(
        select(Rule).where(Rule.rule_list_id == rule_list.id, Rule.key == key)
    ).first()
    if found is not None:
        return found
    plan = _normal_plan(check.plan)
    rule = Rule(
        workspace_id=rule_list.workspace_id,
        project_id=None,
        rule_list_id=rule_list.id,
        key=key,
        text=check.text,
        kind="lookup",
        plan=plan,
        scope={**scope_for_plan(plan), "disciplines": list(check.disciplines)},
        finding_template=_template(plan),
        interpretation=describe_plan(plan),
        enabled=True,
        confirmed=True,
    )
    session.add(rule)
    session.flush()
    return rule


def _judged_rule(session: Session, rule_list: RuleList, pattern: ReviewPattern, text: str) -> Rule:
    rule = Rule(
        workspace_id=rule_list.workspace_id,
        project_id=None,
        rule_list_id=rule_list.id,
        key=f"{LIST_KEY}.p-{pattern.id[:8]}",
        text=text,
        kind="judged",
        plan={},
        scope={"disciplines": ["architectural", "structural"]},
        finding_template={"title": pattern.title, "severity": "check"},
        interpretation=JUDGED_INTERPRETATION,
        enabled=False,
        confirmed=True,
    )
    session.add(rule)
    session.flush()
    return rule


def link_check(
    session: Session, pattern: ReviewPattern, check_key: str | None, rule_text: str | None = None
) -> Rule:
    """Give a pattern its suggested check, unless it already has one.

    Args:
        session: Open database session (flushed, not committed).
        pattern: The pattern, flushed (it has an id).
        check_key: A key of `CHECKS` when the problem matches a lookup check;
            None (or an unknown key) for a judged rule.
        rule_text: The judged rule's wording, e.g. "Lintels are re-sized when
            an opening changes size."; None words it from the title.

    Returns:
        The pattern's rule. A lookup rule is shared by every pattern with that
        check and starts on; a judged rule starts off. A pattern that already
        has a rule keeps it (and its on/off state).
    """
    if pattern.rule_id:
        existing = session.get(Rule, pattern.rule_id)
        if existing is not None:
            return existing
    rule_list = pattern_rule_list(session, pattern.workspace_id)
    check = CHECKS.get(check_key or "")
    if check is not None:
        rule = _lookup_rule(session, rule_list, check)
        pattern.check_kind = "lookup"
    else:
        wording = rule_text or f"Check for this problem reviewers keep raising: {pattern.title}."
        rule = _judged_rule(session, rule_list, pattern, wording)
        pattern.check_kind = "judged"
    pattern.rule_id = rule.id
    pattern.updated_at = utcnow()
    session.add(pattern)
    session.flush()
    return rule


def set_check_enabled(session: Session, pattern: ReviewPattern, enabled: bool) -> bool:
    """Switch a pattern's check on or off; a shared lookup rule switches for all its patterns.

    Returns:
        True when something changed; False when the pattern has no rule or it
        was already in that state.
    """
    rule = session.get(Rule, pattern.rule_id) if pattern.rule_id else None
    if rule is None or (rule.enabled == enabled and rule.confirmed):
        return False
    rule.enabled = enabled
    rule.confirmed = True
    session.add(rule)
    session.flush()
    return True


def remove_unused_rules(session: Session, workspace_id: str) -> int:
    """Delete the workspace's pattern rules that no pattern uses any more.

    Returns:
        How many rules were deleted. The list itself is deleted when empty.
    """
    rule_list = session.exec(
        select(RuleList).where(
            RuleList.workspace_id == workspace_id,
            RuleList.key == LIST_KEY,
            col(RuleList.project_id).is_(None),
        )
    ).first()
    if rule_list is None:
        return 0
    used = set(
        session.exec(
            select(ReviewPattern.rule_id).where(
                ReviewPattern.workspace_id == workspace_id, col(ReviewPattern.rule_id).is_not(None)
            )
        ).all()
    )
    rules = list(session.exec(select(Rule).where(Rule.rule_list_id == rule_list.id)))
    removed = 0
    for rule in rules:
        if rule.id not in used:
            session.delete(rule)
            removed += 1
    session.flush()
    if removed == len(rules):
        session.delete(rule_list)
        session.flush()
    return removed
