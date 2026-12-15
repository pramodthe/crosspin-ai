"""Agents panel and the coordinator's AG-UI endpoint (contract 3.2, 4)."""

from __future__ import annotations

import json
import logging
from typing import Annotated, Literal

from ag_ui.core import RunAgentInput
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from sqlmodel import Session

from agents.config import (
    AgentConfig,
    AgentLimits,
    AgentScope,
    coordinator_config,
    get_agent_configs,
)
from agents.events import EventSink
from agents.stream import stream_turn
from agents.tools import TOOLS, TurnContext
from auth.access import UserDep, authorize, project_in_query, require_user
from db import get_session
from index.models import Project, Rule, RuleList
from rules.selection import project_rules

router = APIRouter(tags=["agents"])
SessionDep = Annotated[Session, Depends(get_session)]
log = logging.getLogger("drc.agents")


@router.get("/agents", dependencies=[Depends(project_in_query)])
def list_agents(
    session: SessionDep, project_id: Annotated[str | None, Query()] = None
) -> list[dict]:
    """Return every agent: the coordinator first, then reviewers (R13.5).

    Needs no session, unless a project is named.

    Args:
        project_id: When given, `rule_count` counts the agent's enabled and
            confirmed rules in that project; otherwise it is 0.
        session: Database session.

    Returns:
        `AgentOut[]`.

    Raises:
        HTTPException: 401 if a project is named without a session; 404 if
            it is not in one of the person's workspaces.
    """
    lists: dict[str, RuleList] = {}
    rules: list[Rule] = []
    if project_id:
        # Its own lists and its workspace's company lists that are on for it.
        selected = project_rules(session, project_id)
        lists = {rl.id: rl for rl in selected.lists}
        rules = [r for r in selected.rules if r.enabled and r.confirmed]
    out = []
    for cfg in get_agent_configs().values():
        count = sum(
            1
            for r in rules
            if r.rule_list_id in lists
            and (
                lists[r.rule_list_id].agent_id == cfg.id
                or cfg.matches_rule_list(lists[r.rule_list_id].key)
            )
        )
        out.append(
            {
                "id": cfg.id,
                "name": cfg.name,
                "role": cfg.role,
                "colour": cfg.colour,
                "rule_count": count,
                "kind": cfg.kind,
            }
        )
    return out


class AgentRuleList(BaseModel):
    """One rule list an agent runs."""

    key: str = Field(description='e.g. "arch-core", or "company-<document id>".')
    name: str
    rule_count: int = Field(description="Rules a review would run: enabled and confirmed.")


class AgentTool(BaseModel):
    """One tool an agent may use."""

    name: str
    kind: Literal["server", "browser"] = Field(
        description="Server tools run in the API; browser tools act on the canvas."
    )
    description: str


class AgentDetail(BaseModel):
    """One agent in full (`AgentDetail` in types.ts)."""

    id: str
    name: str
    role: str = Field(description="One sentence on what the agent is for.")
    colour: str
    rule_count: int = Field(description="The sum of `rule_lists[].rule_count`.")
    kind: Literal["chat", "reviewer"]
    instructions: str = Field(description="The model instructions from its definition.")
    triggers: list[str] = Field(
        description='When it runs: "on_request", "on_revision", "on_company_document".'
    )
    scope: AgentScope
    limits: AgentLimits
    rule_lists: list[AgentRuleList]
    tools: list[AgentTool] = Field(
        description="Everything it may do; the server refuses any other tool for it."
    )


def agent_tools(cfg: AgentConfig) -> list[dict]:
    """Return the tools an agent may use, each with its description.

    A tool is listed only when the agent's definition names it and the tool
    registry has it; these are the tools its Pydantic AI agent is built with,
    and the server refuses every other tool for this agent.

    Args:
        cfg: The agent's definition.

    Returns:
        [{"name", "kind": "server" | "browser", "description"}, ...], server
        tools first, each group in the order of the definition. Empty if it
        lists none.
    """
    out = []
    for name in cfg.tool_names():
        spec = TOOLS.get(name)
        if spec is not None:
            out.append({"name": spec.name, "kind": spec.kind, "description": spec.description})
    return out


def _agent_rule_lists(session: Session, cfg: AgentConfig, project_id: str | None) -> list[dict]:
    # With a project: its rule lists that belong to the agent, counting rules
    # that are enabled and confirmed (the ones a review runs). Without one:
    # the built-in lists, counting the rules enabled in the rule files.
    if not project_id:
        from rules.seed import load_rule_files

        return [
            {"key": rf.key, "name": rf.name, "rule_count": sum(1 for r in rf.rules if r.enabled)}
            for rf in load_rule_files()
            if rf.agent == cfg.id or cfg.matches_rule_list(rf.key)
        ]
    # Its own lists and its workspace's company lists that are on for it.
    selected = project_rules(session, project_id)
    counts: dict[str, int] = {}
    for r in selected.rules:
        if r.enabled and r.confirmed:
            counts[r.rule_list_id] = counts.get(r.rule_list_id, 0) + 1
    return [
        {"key": rl.key, "name": rl.name, "rule_count": counts.get(rl.id, 0)}
        for rl in sorted(selected.lists, key=lambda x: x.key)
        if rl.agent_id == cfg.id or cfg.matches_rule_list(rl.key)
    ]


@router.get(
    "/agents/{agent_id}",
    response_model=AgentDetail,
    dependencies=[Depends(require_user), Depends(project_in_query)],
)
def get_agent_detail(
    agent_id: str, session: SessionDep, project_id: Annotated[str | None, Query()] = None
) -> dict:
    """Return one agent in full: what it is for, when it runs and what it may use.

    Everything comes from the agent's Python definition
    (`apps/api/agents/definitions/`) and the tool registry, so this is what
    the server enforces, not a description of it.

    Args:
        agent_id: The agent, e.g. "architecture".
        session: Database session.
        project_id: When given, `rule_lists` are that project's lists with
            their enabled and confirmed rules counted; otherwise the built-in
            lists with the rules enabled by default.

    Returns:
        `AgentDetail`: id, name, role, colour, kind, rule_count (the sum of
        `rule_lists[].rule_count`), instructions, triggers, scope, limits,
        rule_lists and tools. `rule_lists` is empty for an agent that runs no
        rules (the coordinator).

    Raises:
        HTTPException: 401 without a session; 404 if no agent has that id,
            or `project_id` is not in one of the person's workspaces.
    """
    cfg = get_agent_configs().get(agent_id)
    if cfg is None:
        raise HTTPException(404, detail="Agent not found.")
    if project_id and session.get(Project, project_id) is None:
        raise HTTPException(404, detail="Project not found.")
    rule_lists = _agent_rule_lists(session, cfg, project_id)
    return {
        "id": cfg.id,
        "name": cfg.name,
        "role": cfg.role,
        "colour": cfg.colour,
        "rule_count": sum(rl["rule_count"] for rl in rule_lists),
        "kind": cfg.kind,
        "instructions": cfg.instructions,
        "triggers": list(cfg.triggers),
        "scope": {"disciplines": list(cfg.scope.disciplines)},
        "limits": {
            "max_findings_per_rule": cfg.limits.max_findings_per_rule,
            "min_confidence": cfg.limits.min_confidence,
        },
        "rule_lists": rule_lists,
        "tools": agent_tools(cfg),
    }


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(getattr(p, "text", "") or "") for p in content)
    return ""


@router.post("/agents/coordinator/run")
async def run_coordinator(request: Request, user: UserDep) -> StreamingResponse:
    """Answer one chat message as an AG-UI server-sent event stream (contract 4).

    The body is an AG-UI `RunAgentInput` (camelCase). `forwardedProps`
    carries projectId, visitorId, displayName and includedAgentIds; the
    `canvas_state` context item carries the canvas state (R12.1). With a
    session, the hourly review limit counts the person's account instead
    of `visitorId`, and their name stands in for a missing `displayName`.

    Args:
        request: The HTTP request.
        user: The signed-in person.

    Returns:
        A `text/event-stream` of AG-UI events, RUN_STARTED first and
        RUN_FINISHED or RUN_ERROR last.

    Raises:
        HTTPException: 400 for a body that is not a RunAgentInput or has no
            project; 401 without a session; 404 if the project does not
            exist or is not in one of the person's workspaces.
    """
    try:
        payload = await request.json()
        run_input = RunAgentInput.model_validate(payload)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(400, detail="The request is not a valid AG-UI RunAgentInput.") from exc
    props = run_input.forwarded_props if isinstance(run_input.forwarded_props, dict) else {}
    project_id = str(props.get("projectId") or "")
    if not project_id:
        raise HTTPException(400, detail="forwardedProps.projectId is required.")
    authorize(user, "project_id", project_id)
    from db import session_scope

    with session_scope() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(404, detail="Project not found.")
    canvas: dict = {}
    for item in run_input.context or []:
        if item.description == "canvas_state":
            try:
                parsed = json.loads(item.value)
                canvas = parsed if isinstance(parsed, dict) else {}
            except (TypeError, ValueError):
                canvas = {}
    messages = [
        {"role": m.role, "content": _text(getattr(m, "content", ""))}
        for m in run_input.messages
        if m.role in ("user", "assistant")
    ]
    reviewers = {c.id for c in get_agent_configs().values() if c.kind == "reviewer"}
    included = [a for a in props.get("includedAgentIds") or [] if a in reviewers]
    ctx = TurnContext(
        project_id=project_id,
        sink=EventSink(run_input.thread_id, run_input.run_id),
        agent=coordinator_config(),
        # A browser can make up any visitor id; an account cannot be swapped.
        visitor_id=user.id if user else (str(props.get("visitorId") or "") or None),
        display_name=str(props.get("displayName") or "") or (user.name if user else ""),
        included_agent_ids=included,
        canvas=canvas,
    )
    return StreamingResponse(
        stream_turn(request, ctx, messages),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
