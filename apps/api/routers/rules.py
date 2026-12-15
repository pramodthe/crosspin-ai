"""Rule lists and rules (contract 3.2; R14.1 to R14.5)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from auth.access import require_project, require_rule, require_rule_list
from db import get_session, session_scope
from index.models import CompanyDocument, Project, Rule, RuleList
from rules.compiler import compile_rule
from rules.executor import dry_run_count
from rules.out import rule_lists_out, rule_out
from rules.seed import load_rule_files

router = APIRouter(tags=["rules"])
SessionDep = Annotated[Session, Depends(get_session)]


class RuleIn(BaseModel):
    """A new rule in plain English."""

    text: str = Field(min_length=3, max_length=1000)


class RulePatch(BaseModel):
    """Changes to a rule; editing the text recompiles it and unconfirms it."""

    enabled: bool | None = None
    confirmed: bool | None = None
    text: str | None = Field(default=None, min_length=3, max_length=1000)


def _built_in_keys() -> set[str]:
    return {r.id for rf in load_rule_files() for r in rf.rules}


def _out(session: Session, rule: Rule) -> dict:
    rule_list = session.get(RuleList, rule.rule_list_id)
    doc = session.get(CompanyDocument, rule.source_document_id) if rule.source_document_id else None
    return rule_out(rule, rule_list, doc.file_name if doc else None)  # type: ignore[arg-type]


def _dry_run(
    session: Session, project_id: str | None, kind: str, plan: dict, scope: dict | None = None
) -> int | None:
    # A company rule belongs to no one project, so there is no set to count on.
    if kind != "lookup" or not project_id:
        return None
    try:
        return dry_run_count(session, project_id, plan, scope or {})
    except Exception:  # noqa: BLE001 - a failed dry run shows as "unknown", not an error
        return None


@router.get("/projects/{project_id}/rule-lists", dependencies=[Depends(require_project)])
def get_rule_lists(project_id: str, session: SessionDep) -> list[dict]:
    """Return the project's rule lists with every rule's text, source, state and kind (R14.1).

    Raises:
        HTTPException: 404 if the project does not exist.
    """
    if session.get(Project, project_id) is None:
        raise HTTPException(404, detail="Project not found.")
    return rule_lists_out(session, project_id)


@router.post("/rule-lists/{rule_list_id}/rules", dependencies=[Depends(require_rule_list)])
async def add_rule(rule_list_id: str, body: RuleIn) -> dict:
    """Add a plain-English rule: compile it, dry-run it, and return it unconfirmed (R14.2).

    Args:
        rule_list_id: The list to add it to.
        body: The rule text.

    Returns:
        The new `RuleOut` with `confirmed=false`, its `interpretation` and
        `dry_run_count` (null for judged rules and for rules added to a
        company list, which belongs to no one project).

    Raises:
        HTTPException: 404 if the list does not exist.
    """
    with session_scope() as session:
        rule_list = session.get(RuleList, rule_list_id)
        if rule_list is None:
            raise HTTPException(404, detail="Rule list not found.")
        project_id, list_key = rule_list.project_id, rule_list.key
        workspace_id = rule_list.workspace_id
    compiled = await compile_rule(body.text)  # no session is held across the model request
    with session_scope() as session:
        count = sum(
            1 for _ in session.exec(select(Rule.id).where(Rule.rule_list_id == rule_list_id))
        )
        rule = Rule(
            project_id=project_id,  # None for a company list: the rule is the workspace's
            workspace_id=workspace_id,
            rule_list_id=rule_list_id,
            key=f"{list_key}.user-{count + 1}",
            text=body.text.strip(),
            kind=compiled.kind,
            plan=compiled.plan,
            scope=compiled.scope,
            finding_template=compiled.finding_template,
            interpretation=compiled.interpretation,
            enabled=True,
            confirmed=False,
            dry_run_count=_dry_run(
                session, project_id, compiled.kind, compiled.plan, compiled.scope
            ),
        )
        session.add(rule)
        session.flush()
        return _out(session, rule)


@router.patch("/rules/{rule_id}", dependencies=[Depends(require_rule)])
async def update_rule(rule_id: str, body: RulePatch) -> dict:
    """Enable, disable or confirm a rule, or change its text (which recompiles and unconfirms it).

    A company rule (from the workspace's company library) is one rule shared
    by every project of the workspace, so the change applies to all of them.

    Args:
        rule_id: The rule.
        body: The changes.

    Returns:
        The updated `RuleOut`.

    Raises:
        HTTPException: 404 if the rule does not exist.
    """
    with session_scope() as session:
        rule = session.get(Rule, rule_id)
        if rule is None:
            raise HTTPException(404, detail="Rule not found.")
        old_text = rule.text
    compiled = None
    if body.text is not None and body.text.strip() != old_text:
        compiled = await compile_rule(body.text)
    with session_scope() as session:
        rule = session.get(Rule, rule_id)
        if rule is None:
            raise HTTPException(404, detail="Rule not found.")
        if compiled is not None:
            rule.text = body.text.strip()  # type: ignore[union-attr]
            rule.kind = compiled.kind
            rule.plan = compiled.plan
            rule.scope = compiled.scope
            rule.finding_template = compiled.finding_template
            rule.interpretation = compiled.interpretation
            rule.dry_run_count = _dry_run(
                session, rule.project_id, compiled.kind, compiled.plan, compiled.scope
            )
            rule.confirmed = False
        if body.enabled is not None:
            rule.enabled = body.enabled
        if body.confirmed is not None and compiled is None:
            rule.confirmed = body.confirmed
        session.add(rule)
        session.flush()
        return _out(session, rule)


@router.delete("/rules/{rule_id}", status_code=204, dependencies=[Depends(require_rule)])
def delete_rule(rule_id: str, session: SessionDep) -> Response:
    """Delete a user or company rule; built-in rules can only be disabled.

    Raises:
        HTTPException: 404 if the rule does not exist; 400 for a built-in rule.
    """
    rule = session.get(Rule, rule_id)
    if rule is None:
        raise HTTPException(404, detail="Rule not found.")
    rule_list = session.get(RuleList, rule.rule_list_id)
    if rule_list is not None and rule_list.source == "built_in" and rule.key in _built_in_keys():
        raise HTTPException(
            400, detail="Built-in rules cannot be deleted; disable the rule instead."
        )
    session.delete(rule)
    session.commit()
    return Response(status_code=204)
