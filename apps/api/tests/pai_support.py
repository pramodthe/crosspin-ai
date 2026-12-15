"""Test support for the Pydantic AI agents: a scripted model, no network.

`ScriptedModel` plays one script per agent on a `FunctionModel`, so the real
agents (their definitions, tools and guards) run exactly as online, but the
"model" is a list of steps. A step is one of:

    {"tools": [("run_rule_checks", {}), ...]}  call these tools
    {"text": "D4 is on A-101."}                 answer with text (the Coordinator)
    {"report": {"summary": "...", ...}}         end a reviewer with its report
    a callable (messages, info) -> one of the above

An agent whose script has run out answers "Done." (Coordinator) or ends with
a short report (reviewer). Everything the tools returned is kept per agent in
`returns`, and every request's messages and `AgentInfo` in `seen`.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from llm.models import set_model_override

MODEL_NAME = "scripted-model"

_AGENTS = (
    ("You are the coordinator", "coordinator"),
    ("You are the Architecture agent", "architecture"),
    ("You are the Company assistant", "company-assistant"),
    ("You are the Cross-discipline check", "cross-discipline"),
)


def agent_of(info: AgentInfo) -> str:
    """Return which agent a request comes from, by its instructions."""
    text = info.instructions or ""
    for needle, agent in _AGENTS:
        if needle in text:
            return agent
    raise AssertionError("a request from an agent the script does not know")


class ScriptedModel:
    """A `FunctionModel` that plays a script per agent (see the module docstring)."""

    def __init__(self, scripts: dict[str, list[Any]]):
        self.scripts = {agent: list(steps) for agent, steps in scripts.items()}
        self.seen: dict[str, list[tuple[list[ModelMessage], AgentInfo]]] = defaultdict(list)
        self.returns: dict[str, list[tuple[str, Any]]] = defaultdict(list)
        self._calls = 0
        self.model = FunctionModel(
            self._respond, stream_function=self._stream, model_name=MODEL_NAME
        )

    def _next(self, messages: list[ModelMessage], info: AgentInfo) -> tuple[str, dict]:
        agent = agent_of(info)
        self.seen[agent].append((messages, info))
        last = messages[-1]
        if isinstance(last, ModelRequest):
            for part in last.parts:
                if isinstance(part, ToolReturnPart):
                    self.returns[agent].append((part.tool_name, _parsed(part.content)))
                elif isinstance(part, RetryPromptPart):
                    self.returns[agent].append(
                        (part.tool_name or "", {"retry": part.model_response()})
                    )
        script = self.scripts.get(agent) or []
        if script:
            step = script.pop(0)
        elif agent == "coordinator":
            step = {"text": "Done."}
        else:
            step = {"report": {"summary": "Checked my rules."}}
        if callable(step):
            step = step(messages, info)
        return agent, step

    def _call_id(self) -> str:
        self._calls += 1
        return f"call_{self._calls}"

    async def _respond(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        _agent, step = self._next(messages, info)
        if "tools" in step:
            parts: list = [
                ToolCallPart(name, args, tool_call_id=self._call_id())
                for name, args in step["tools"]
            ]
        elif "report" in step:
            parts = [
                ToolCallPart(
                    info.output_tools[0].name, step["report"], tool_call_id=self._call_id()
                )
            ]
        else:
            parts = [TextPart(step["text"])]
        return ModelResponse(parts=parts, model_name=MODEL_NAME)

    async def _stream(self, messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[Any]:
        _agent, step = self._next(messages, info)
        if "tools" in step:
            for i, (name, args) in enumerate(step["tools"]):
                yield {
                    i: DeltaToolCall(
                        name=name, json_args=json.dumps(args), tool_call_id=self._call_id()
                    )
                }
        else:
            for piece in re.findall(r"\S+\s*", step["text"]):
                yield piece


def _parsed(content: Any) -> Any:
    if isinstance(content, str):
        try:
            return json.loads(content)
        except ValueError:
            return content
    return content


@pytest.fixture
def scripted() -> Callable[[dict[str, list[Any]]], ScriptedModel]:
    """Install a scripted model for every agent; removed after the test."""

    def install(scripts: dict[str, list[Any]]) -> ScriptedModel:
        model = ScriptedModel(scripts)
        set_model_override(model.model)
        return model

    yield install
    set_model_override(None)
