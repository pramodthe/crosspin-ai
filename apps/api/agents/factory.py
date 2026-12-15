"""Build one Pydantic AI agent per agent definition (agents/definitions/).

`build_agent(cfg)` returns an `Agent` whose tools are exactly the ones the
definition lists, each made from the tool registry (`agents/tools.py`) with
its description and argument schema. A model can only call a tool the agent
has, so a tool the definition does not list cannot run; every call also goes
through `execute_tool()`, which checks the definition a second time
(`ensure_allowed`), emits the events and runs the handler.

The agent's dependencies (`deps`) are the `TurnContext` of the chat turn or
of the reviewer's part of a review run. The Coordinator answers with text;
a reviewer ends with a `ReviewerReport`. No model is fixed here: callers pass
`llm.models.agent_model(...)` to each run, so tests can run the same agents
on a `FunctionModel` or `TestModel`.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import BaseModel, Field
from pydantic_ai import Agent, RunContext, Tool
from pydantic_ai.capabilities import RaiseContentFilterError

from agents.config import AgentConfig
from agents.tools import TOOLS, ToolSpec, TurnContext, execute_tool

log = logging.getLogger("drc.factory")

# A tool result longer than this is cut before it goes back to the model.
MAX_TOOL_RESULT_CHARS = 12000
# Times the model may correct a call it got wrong (an unknown tool, bad JSON).
TOOL_RETRIES = 2


class ReviewerReport(BaseModel):
    """What a reviewer says when it finishes its part of a review."""

    summary: str = Field(
        description="At most three sentences: what you checked and what you found, with issue "
        "numbers. Never say the set is correct, compliant or safe."
    )
    issues_raised: list[int] = Field(
        default_factory=list, description="Numbers of the issues you raised with raise_issue."
    )
    checks_not_completed: list[str] = Field(
        default_factory=list,
        description="Checks you could not complete, each in a few words, e.g. "
        "'wet-areas rule on A-201: model request failed'. Empty if none.",
    )


def _for_model(result: Any) -> str:
    text = json.dumps(result, default=str, ensure_ascii=False)
    if len(text) > MAX_TOOL_RESULT_CHARS:
        text = text[:MAX_TOOL_RESULT_CHARS] + '..."(truncated)"'
    return text


def pai_tool(spec: ToolSpec) -> Tool[TurnContext]:
    """Return a registry tool as a Pydantic AI tool that runs through `execute_tool`.

    Args:
        spec: The registry entry: name, description, JSON schema of its arguments.

    Returns:
        A tool that takes the run context, runs alone (never overlapping
        another tool call of the same run), and gives the model the result
        as JSON text, cut at 12000 characters. A handler that crashes gives
        the model an error instead of ending the run.
    """

    async def call(ctx: RunContext[TurnContext], **args: Any) -> str:
        try:
            result = await execute_tool(ctx.deps, spec.name, args, call_id=ctx.tool_call_id)
        except Exception:  # noqa: BLE001 - the model gets an error, the log gets the trace
            log.exception("tool failed tool=%s agent=%s", spec.name, ctx.deps.agent.id)
            result = {"error": f"{spec.name} failed; try another way or report it"}
        return _for_model(result)

    call.__name__ = spec.name
    return Tool.from_schema(
        call,
        name=spec.name,
        description=spec.description,
        json_schema=spec.parameters,
        takes_ctx=True,
        sequential=True,
    )


_built: dict[int, tuple[AgentConfig, Agent[TurnContext, Any]]] = {}


def build_agent(cfg: AgentConfig) -> Agent[TurnContext, Any]:
    """Return the Pydantic AI agent for one definition, building it on first use.

    Args:
        cfg: The agent's definition.

    Returns:
        An agent with the definition's instructions and exactly its tools,
        in the order listed. The Coordinator's output is text; a reviewer's
        is a `ReviewerReport`. A response the provider stopped as a refusal
        ends the run with `ContentFilterError` before any tool in it runs.
    """
    cached = _built.get(id(cfg))
    if cached is not None and cached[0] is cfg:
        return cached[1]
    agent: Agent[TurnContext, Any] = Agent(
        None,
        deps_type=TurnContext,
        output_type=str if cfg.kind == "chat" else ReviewerReport,
        instructions=cfg.instructions,
        tools=[pai_tool(TOOLS[name]) for name in cfg.tool_names()],
        name=cfg.id,
        retries=TOOL_RETRIES,
        capabilities=[RaiseContentFilterError()],
    )
    _built[id(cfg)] = (cfg, agent)
    return agent


def registered_tools(agent: Agent[TurnContext, Any]) -> list[str]:
    """Return the names of the function tools an agent has, in registration order."""
    return list(agent._function_toolset.tools)  # noqa: SLF001 - read-only, for checks and tests
