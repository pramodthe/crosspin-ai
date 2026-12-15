"""Agent definitions in Python: the start-up check and the permission gate (R13)."""

import importlib

import pytest
from pydantic import ValidationError

import agents.config as agent_config
from agents.config import (
    ActionNotAllowed,
    AgentConfig,
    AgentConfigError,
    ensure_allowed,
    load_agent_configs,
)


def _architecture() -> dict:
    return importlib.import_module("agents.definitions.architecture").DEFINITION.model_dump()


def _all() -> list[dict]:
    return [cfg.model_dump() for cfg in load_agent_configs().values()]


def test_the_definitions_load_in_order_with_their_colours_and_sources():
    configs = load_agent_configs()
    assert list(configs) == ["coordinator", "architecture", "company-assistant", "cross-discipline"]
    colours = {k: v.colour for k, v in configs.items()}
    assert colours == {
        "coordinator": "#7c3aed",
        "architecture": "#0891b2",
        "company-assistant": "#16a34a",
        "cross-discipline": "#db2777",
    }
    assert configs["coordinator"].kind == "chat"
    assert configs["company-assistant"].matches_rule_list("company-abc")
    assert configs["architecture"].source_file == "apps/api/agents/definitions/architecture.py"
    # Every reviewer reports with raise_issue and holds no canvas tool.
    for cfg in configs.values():
        if cfg.kind == "reviewer":
            assert "raise_issue" in cfg.actions.server and cfg.actions.browser == []
            assert cfg.judge_instructions and cfg.budget.max_model_requests <= 25


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"colour": "blue"}, "colour"),
        ({"actions": {"server": ["raise_issue", "send_email"], "browser": []}}, "send_email"),
        ({"kind": "robot"}, "kind"),
        ({"surprise": 1}, "surprise"),
        ({"rule_lists": ["no-such-list"]}, "no-such-list"),
        ({"actions": {"server": ["run_rule_checks"], "browser": []}}, "raise_issue"),
        ({"actions": {"server": ["raise_issue"], "browser": []}}, "run_rule_checks"),
        (
            {
                "actions": {
                    "server": ["run_rule_checks", "raise_issue"],
                    "browser": ["canvas_go_to"],
                }
            },  # noqa: E501
            "browser tools",
        ),
        ({"budget": {"max_model_requests": 0}}, "max_model_requests"),
        ({"instructions": ""}, "instructions"),
    ],
)
def test_an_invalid_definition_is_refused_naming_the_agent_and_the_problem(change, problem):
    definitions = _all()
    definitions[1] = {**_architecture(), **change}
    with pytest.raises(AgentConfigError) as exc:
        load_agent_configs(definitions)
    assert "architecture" in str(exc.value)
    assert problem in str(exc.value)


def test_the_chat_agent_may_not_hold_review_tools_and_there_is_exactly_one():
    definitions = _all()
    definitions[0]["actions"]["server"].append("raise_issue")
    with pytest.raises(AgentConfigError, match="coordinator.*review tools"):
        load_agent_configs(definitions)
    with pytest.raises(AgentConfigError, match="exactly one agent with kind 'chat'"):
        load_agent_configs(_all()[1:])
    twice = _all() + [_architecture()]
    with pytest.raises(AgentConfigError, match="duplicate agent id 'architecture'"):
        load_agent_configs(twice)


def test_a_broken_definition_module_stops_start_up_naming_its_file(monkeypatch):
    real = importlib.import_module
    bad = {**_architecture(), "colour": "teal"}

    def broken(name: str):
        if name == "agents.definitions.architecture":
            AgentConfig.model_validate(bad)  # what a module with a bad definition raises
        return real(name)

    monkeypatch.setattr(agent_config.importlib, "import_module", broken)
    with pytest.raises(AgentConfigError) as exc:
        load_agent_configs()
    assert "apps/api/agents/definitions/architecture.py" in str(exc.value)
    assert "colour" in str(exc.value)
    with pytest.raises(ValidationError):
        broken("agents.definitions.architecture")


def test_ensure_allowed_refuses_unlisted_tools():
    configs = load_agent_configs()
    ensure_allowed(configs["coordinator"], "draft_notice")
    ensure_allowed(configs["architecture"], "run_rule_checks")
    with pytest.raises(ActionNotAllowed):
        ensure_allowed(configs["architecture"], "draft_notice")
    with pytest.raises(ActionNotAllowed):
        ensure_allowed(configs["coordinator"], "raise_issue")
