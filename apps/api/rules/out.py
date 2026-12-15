"""REST shapes for rules and rule lists (`RuleOut`, `RuleListOut` in types.ts).

A project's checklist shows its own lists and its workspace's company lists
(`rules.selection.project_rules`). Each list and rule says which it is:
`scope` is "company" for a list of the company library (shared by every
project of the workspace; confirming or disabling one of its rules applies
to all of them) and "project" otherwise. `source_enabled` is False for a
company list whose document is switched off for the project; its rules are
then not run there.
"""

from __future__ import annotations

from sqlmodel import Session, select

from index.models import CompanyDocument, Rule, RuleList
from rules.selection import list_document_id, project_rules


def rule_out(
    rule: Rule,
    rule_list: RuleList,
    doc_name: str | None = None,
    *,
    scope: str | None = None,
    source_enabled: bool = True,
) -> dict:
    """Return one rule in the REST shape `RuleOut`.

    Args:
        rule: The rule.
        rule_list: The list it belongs to (for its source).
        doc_name: The company document's file name, for company rules.
        scope: "company" or "project"; None works it out from the list
            (a list with no project belongs to the whole workspace).
        source_enabled: False when the rule's document is switched off for
            the project being shown.

    Returns:
        The rule as a dict.
    """
    return {
        "id": rule.id,
        "rule_list_id": rule.rule_list_id,
        "key": rule.key,
        "text": rule.text,
        "kind": rule.kind,
        "interpretation": rule.interpretation,
        "enabled": rule.enabled,
        "confirmed": rule.confirmed,
        "dry_run_count": rule.dry_run_count,
        "source": rule_list.source,
        "source_document_name": doc_name,
        "source_page": rule.source_page,
        "source_quote": rule.source_quote,
        "scope": scope or _scope(rule_list),
        "source_enabled": source_enabled,
    }


def _scope(rule_list: RuleList) -> str:
    return "company" if rule_list.project_id is None else "project"


def _list_out(
    rule_list: RuleList,
    rules: list[Rule],
    doc_names: dict[str, str],
    *,
    scope: str,
    source_enabled: bool,
) -> dict:
    return {
        "id": rule_list.id,
        "key": rule_list.key,
        "name": rule_list.name,
        "agent_id": rule_list.agent_id,
        "source": rule_list.source,
        "scope": scope,
        "source_document_id": list_document_id(rule_list),
        "source_enabled": source_enabled,
        "rules": [
            rule_out(
                r,
                rule_list,
                doc_names.get(r.source_document_id or ""),
                scope=scope,
                source_enabled=source_enabled,
            )
            for r in rules
        ],
    }


def rule_lists_out(session: Session, project_id: str) -> list[dict]:
    """Return every rule list a project uses, with its rules (`RuleListOut[]`).

    Args:
        session: Open database session.
        project_id: The project.

    Returns:
        Built-in lists first, then company and user lists, oldest rule first
        within each. The workspace's company lists are included, labelled
        `scope: "company"`, also when their document is switched off for
        this project (`source_enabled: false`). Empty if the project has
        no lists.
    """
    selected = project_rules(session, project_id, include_switched_off=True)
    doc_names = {d.id: d.file_name for d in selected.documents.values()}
    return [
        _list_out(
            rl,
            selected.rules_of(rl),
            doc_names,
            scope=selected.scope_of(rl),
            source_enabled=selected.list_in_use(rl),
        )
        for rl in selected.lists
    ]


def rule_list_out(session: Session, rule_list: RuleList) -> dict:
    """Return one rule list with its rules (`RuleListOut`).

    A company list is shown as it is for the whole workspace
    (`source_enabled` true); a project's checklist says whether it is
    switched off there.
    """
    rules = list(
        session.exec(
            select(Rule).where(Rule.rule_list_id == rule_list.id).order_by(Rule.created_at, Rule.id)
        )
    )
    doc_ids = sorted({r.source_document_id for r in rules if r.source_document_id})
    doc_names = (
        {
            d.id: d.file_name
            for d in session.exec(
                select(CompanyDocument).where(CompanyDocument.id.in_(doc_ids))  # type: ignore[attr-defined]
            )
        }
        if doc_ids
        else {}
    )
    return _list_out(rule_list, rules, doc_names, scope=_scope(rule_list), source_enabled=True)
