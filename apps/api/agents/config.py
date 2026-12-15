"""Agent definitions: their schema, the start-up check and the one permission gate (R13).

Each agent is defined in Python, one module per agent in `agents/definitions/`
(`agents/definitions/architecture.py` holds the Architecture agent). A
definition is an `AgentConfig`: id, name, kind, role, colour, instructions,
rule lists, scope, the tools it may use, triggers, limits and budget.
`agents/factory.py` turns a definition into a Pydantic AI agent with exactly
those tools registered, so a model cannot call any other tool.

Use `load_agent_configs()` at start-up: it checks every definition and refuses
to start when one is invalid, naming the agent and the problem (R13.2). Use
`get_agent_configs()` anywhere else (it caches the result). `ensure_allowed()`
is the single place where a tool requested in an agent's name is checked
against its definition (R13.4), a second check after the registration.
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

# Every server-side tool a definition may list (design.md 8.3 + contract 6.1).
# None of them edits a sheet or an element, deletes a person's finding, or sends
# anything outside the system (R13.6, R18.5); tests assert this on the registry.
SERVER_ACTIONS = frozenset(
    {
        "query_elements",
        "get_schedule",
        "get_sheet_text",
        "measure",
        "compare_revisions",
        "find_linked",
        "start_review",
        "list_findings",
        "draft_notice",
        "run_cross_discipline",
        "search_knowledge",
        "search_company_knowledge",
        "company_context",
        "past_review_patterns",
        "explain_links",
        "run_rule_checks",
        "judge_rule",
        "check_revisions",
        "raise_issue",
    }
)

# Server tools that act inside one review run (they record its checks and
# issues), so only reviewers may list them.
REVIEW_ACTIONS = frozenset({"run_rule_checks", "judge_rule", "check_revisions", "raise_issue"})

# Every browser-side tool (contract 4); the canvas carries them out.
BROWSER_ACTIONS = frozenset(
    {
        "canvas_go_to",
        "canvas_highlight",
        "canvas_clear_highlights",
        "canvas_set_layers",
        "canvas_overlay",
        "canvas_show_measure",
        "notice_review",
    }
)

TRIGGERS = frozenset({"on_request", "on_revision", "on_company_document"})
DISCIPLINES = ("architectural", "structural")
PEOPLE_COLOUR = "#f59e0b"

# The definition modules, in the order agents are listed: the chat agent first.
DEFINITION_MODULES = ("coordinator", "architecture", "company_assistant", "cross_discipline")


class AgentConfigError(Exception):
    """An agent definition is invalid; the message names the agent and the problem."""


class ActionNotAllowed(Exception):
    """An agent asked for a tool its definition does not list (R13.4)."""


class AgentScope(BaseModel):
    """Which sheets an agent reviews.

    Attributes:
        disciplines: Disciplines it reviews, e.g. ["architectural"]; empty means all.
    """

    model_config = ConfigDict(extra="forbid")

    disciplines: list[Literal["architectural", "structural"]] = Field(default_factory=list)


class AgentActions(BaseModel):
    """The tools an agent may use; anything else is refused (R13.4).

    Attributes:
        server: Server-side tools, e.g. ["run_rule_checks", "raise_issue"].
        browser: Canvas tools, e.g. ["canvas_go_to"].
    """

    model_config = ConfigDict(extra="forbid")

    server: list[str] = Field(default_factory=list)
    browser: list[str] = Field(default_factory=list)

    @field_validator("server")
    @classmethod
    def _known_server(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - SERVER_ACTIONS)
        if unknown:
            raise ValueError(
                f"unknown server action(s) {unknown}; allowed: {sorted(SERVER_ACTIONS)}"
            )
        return value

    @field_validator("browser")
    @classmethod
    def _known_browser(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - BROWSER_ACTIONS)
        if unknown:
            raise ValueError(
                f"unknown browser action(s) {unknown}; allowed: {sorted(BROWSER_ACTIONS)}"
            )
        return value


class AgentLimits(BaseModel):
    """Caps that keep an agent's output reviewable.

    Attributes:
        max_findings_per_rule: Most findings one rule may raise in one run, e.g. 20.
        min_confidence: Flags below this confidence are counted but not stored
            as findings, e.g. 0.3. Findings below 0.5 are still labelled low
            confidence and hidden by default (R21.3).
    """

    model_config = ConfigDict(extra="forbid")

    max_findings_per_rule: int = Field(default=20, ge=1, le=500)
    min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class AgentBudget(BaseModel):
    """How much one run of an agent may use before it is stopped.

    A run that reaches a limit is stopped and reported; what it already
    stored stays.

    Attributes:
        max_model_requests: Most model responses in one run, e.g. 25 (each
            round of tool calls is one).
        timeout_s: Seconds one run may take, e.g. 240.
        max_issues_per_run: Most issues the agent may raise itself with
            `raise_issue` in one review, e.g. 3; 0 allows none. Issues from
            rule checks do not count.
    """

    model_config = ConfigDict(extra="forbid")

    max_model_requests: int = Field(default=25, ge=1, le=100)
    timeout_s: float = Field(default=240.0, ge=10.0, le=1800.0)
    max_issues_per_run: int = Field(default=3, ge=0, le=50)


class AgentConfig(BaseModel):
    """One agent as its Python definition states it (design.md 8.2, contract 5.1).

    Attributes:
        id: Lower-case id, e.g. "architecture".
        name: Display name, e.g. "Architecture agent".
        kind: "chat" for the coordinator, "reviewer" for agents that review a set.
        role: One sentence shown in the agents panel.
        colour: Hex colour of the agent's pins and presence, e.g. "#0891b2".
        instructions: The model's instructions for this agent: what to do,
            in which order, and what it must never say.
        judge_instructions: For reviewers, the short preamble a judged rule's
            model request starts with; empty for the coordinator.
        rule_lists: Built-in rule list keys it runs, e.g. ["arch-core"]. A key
            ending in "*" matches lists created later, e.g. "company-*".
        scope: Which disciplines it reviews.
        actions: The server and browser tools it may use.
        triggers: When it runs, e.g. ["on_request"].
        limits: Caps on issues from rule checks.
        budget: Model requests, time and issues of its own allowed per run.
        issues_need_rule: When True, every issue it raises itself must name
            one of its rules (the company assistant: each issue quotes a passage).
        source_file: Where the definition lives, e.g.
            "apps/api/agents/definitions/architecture.py" (set by the loader).
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = Field(min_length=1)
    kind: Literal["chat", "reviewer"]
    role: str = Field(min_length=1)
    colour: str
    instructions: str = Field(min_length=1)
    judge_instructions: str = ""
    rule_lists: list[str] = Field(default_factory=list)
    scope: AgentScope = Field(default_factory=AgentScope)
    actions: AgentActions = Field(default_factory=AgentActions)
    triggers: list[str] = Field(default_factory=lambda: ["on_request"])
    limits: AgentLimits = Field(default_factory=AgentLimits)
    budget: AgentBudget = Field(default_factory=AgentBudget)
    issues_need_rule: bool = False
    source_file: str = ""

    @field_validator("id")
    @classmethod
    def _id_shape(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", value):
            raise ValueError(
                "id must be lower-case letters, digits and hyphens, e.g. 'architecture'"
            )
        return value

    @field_validator("colour")
    @classmethod
    def _colour_shape(cls, value: str) -> str:
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError("colour must be a hex colour such as '#2563eb'")
        return value.lower()

    @field_validator("triggers")
    @classmethod
    def _known_triggers(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - TRIGGERS)
        if unknown:
            raise ValueError(f"unknown trigger(s) {unknown}; allowed: {sorted(TRIGGERS)}")
        return value

    @model_validator(mode="after")
    def _tools_fit_the_kind(self) -> AgentConfig:
        server = set(self.actions.server)
        if self.kind == "reviewer":
            if "raise_issue" not in server:
                raise ValueError("a reviewer must list 'raise_issue' under actions.server")
            if self.rule_lists and "run_rule_checks" not in server:
                raise ValueError("a reviewer with rule lists must list 'run_rule_checks'")
            if self.actions.browser:
                raise ValueError(
                    "a reviewer may not list browser tools: it works in the background and "
                    "must not move the person's canvas"
                )
        else:
            review_only = sorted(server & REVIEW_ACTIONS)
            if review_only:
                raise ValueError(f"the chat agent may not list review tools {review_only}")
        return self

    def matches_rule_list(self, key: str) -> bool:
        """Return whether a rule list key belongs to this agent's `rule_lists`."""
        for pattern in self.rule_lists:
            if pattern.endswith("*") and key.startswith(pattern[:-1]):
                return True
            if pattern == key:
                return True
        return False

    def tool_names(self) -> list[str]:
        """Return every tool it may use: server tools, then browser tools, as listed."""
        return [*self.actions.server, *self.actions.browser]


def _describe(error: ValidationError) -> str:
    parts = []
    for item in error.errors():
        where = ".".join(str(p) for p in item["loc"]) or "(definition)"
        parts.append(f"{where}: {item['msg']}")
    return "; ".join(parts)


def _module_label(module: str) -> str:
    return f"apps/api/agents/definitions/{module}.py"


def _from_modules() -> list[tuple[str, AgentConfig]]:
    # Import each definition module; a definition that fails its schema fails
    # here, at start-up, named by its module.
    out = []
    for module in DEFINITION_MODULES:
        label = _module_label(module)
        try:
            loaded = importlib.import_module(f"agents.definitions.{module}")
        except ValidationError as exc:
            raise AgentConfigError(f"{label}: {_describe(exc)}") from exc
        definition = getattr(loaded, "DEFINITION", None)
        if not isinstance(definition, AgentConfig):
            raise AgentConfigError(f"{label}: has no DEFINITION = AgentConfig(...)")
        out.append((label, definition.model_copy(update={"source_file": label})))
    return out


def _from_given(definitions: Sequence[AgentConfig | Mapping]) -> list[tuple[str, AgentConfig]]:
    out = []
    for i, item in enumerate(definitions):
        data = item.model_dump() if isinstance(item, AgentConfig) else dict(item)
        label = f"agent '{data.get('id') or f'#{i + 1}'}'"
        try:
            cfg = AgentConfig.model_validate(data)
        except ValidationError as exc:
            raise AgentConfigError(f"{label}: {_describe(exc)}") from exc
        out.append((cfg.source_file or label, cfg))
    return out


def load_agent_configs(
    definitions: Sequence[AgentConfig | Mapping] | None = None,
) -> dict[str, AgentConfig]:
    """Check every agent definition and return them by id.

    Args:
        definitions: Definitions to check instead of the built-in ones, as
            `AgentConfig` objects or plain dicts (tests use this); None loads
            the modules in `agents/definitions/`.

    Returns:
        Agent id to its checked definition, e.g. {"architecture": AgentConfig(...)},
        the chat agent first, then reviewers in definition order.

    Raises:
        AgentConfigError: If a definition is invalid, naming the agent and the
            problem, e.g. "agent 'architecture': colour: colour must be a hex
            colour". Also for duplicate ids, a rule list that no built-in rule
            file has, a tool missing from the registry, or not exactly one chat
            agent. With the built-in definitions, an invalid built-in rule file
            (`rules/*.yaml`) is reported the same way.
    """
    from agents.tools import TOOLS
    from rules.seed import RuleFileError, load_rule_files

    loaded = _from_modules() if definitions is None else _from_given(definitions)
    try:
        rule_keys = {rf.key for rf in load_rule_files()}
    except RuleFileError as exc:
        raise AgentConfigError(str(exc)) from exc

    configs: dict[str, AgentConfig] = {}
    for label, cfg in loaded:
        where = f"{label} ({cfg.id})" if label.endswith(".py") else label
        if cfg.id in configs:
            raise AgentConfigError(f"{where}: duplicate agent id '{cfg.id}'")
        missing = [k for k in cfg.rule_lists if not k.endswith("*") and k not in rule_keys]
        if missing:
            raise AgentConfigError(f"{where}: rule_lists names unknown list(s) {missing}")
        unregistered = [t for t in cfg.tool_names() if t not in TOOLS]
        if unregistered:
            raise AgentConfigError(f"{where}: tools not in the registry {unregistered}")
        configs[cfg.id] = cfg

    chats = [c for c in configs.values() if c.kind == "chat"]
    if len(chats) != 1:
        raise AgentConfigError(
            f"agents: expected exactly one agent with kind 'chat', found {len(chats)}"
        )
    ordered = {chats[0].id: chats[0]}
    ordered.update({k: v for k, v in configs.items() if v.kind != "chat"})
    return ordered


@lru_cache(maxsize=1)
def get_agent_configs() -> dict[str, AgentConfig]:
    """Return the checked agent definitions, loading them on the first call."""
    return load_agent_configs()


def get_agent(agent_id: str) -> AgentConfig:
    """Return one agent's definition.

    Args:
        agent_id: e.g. "architecture".

    Returns:
        The definition.

    Raises:
        KeyError: If no agent has that id.
    """
    return get_agent_configs()[agent_id]


def coordinator_config() -> AgentConfig:
    """Return the chat agent's definition (the coordinator)."""
    return next(c for c in get_agent_configs().values() if c.kind == "chat")


def reviewer_configs() -> list[AgentConfig]:
    """Return every reviewer definition, in definition order."""
    return [c for c in get_agent_configs().values() if c.kind == "reviewer"]


def ensure_allowed(agent: AgentConfig, action: str) -> None:
    """Refuse a tool the agent's definition does not list (R13.4).

    Args:
        agent: The agent the tool is used for.
        action: A server or browser tool name, e.g. "draft_notice".

    Raises:
        ActionNotAllowed: If the tool is not in `agent.actions`.
    """
    if action not in agent.actions.server and action not in agent.actions.browser:
        raise ActionNotAllowed(f"{agent.name} is not allowed to use '{action}'")


def agent_colour(author_kind: str, author_id: str) -> str:
    """Return the pin colour for a finding's author (R9.2).

    Args:
        author_kind: "agent" or "user".
        author_id: The agent id, or the person's display name.

    Returns:
        A hex colour; people share one colour, unknown agents get grey.
    """
    if author_kind != "agent":
        return PEOPLE_COLOUR
    cfg = get_agent_configs().get(author_id)
    return cfg.colour if cfg else "#6b7280"


def agent_name(author_kind: str, author_id: str) -> str:
    """Return the display name for a finding's author, e.g. "Architecture agent"."""
    if author_kind != "agent":
        return author_id
    cfg = get_agent_configs().get(author_id)
    return cfg.name if cfg else author_id
