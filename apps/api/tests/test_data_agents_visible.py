"""`GET /agents/{id}` and `GET /meta/tools`: what each agent may do, from its definition."""

import importlib

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from agents.config import get_agent_configs
from agents.tools import TOOLS
from index.models import Rule, RuleList
from tests import g_support
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture


@pytest.fixture
def client(engine):
    from main import app

    with TestClient(app) as c:
        yield c


def _definition(agent_id: str) -> dict:
    # The agent's Python definition, as written in its module.
    module = importlib.import_module(f"agents.definitions.{agent_id.replace('-', '_')}")
    return module.DEFINITION.model_dump()


def test_agent_detail_has_the_contract_shape_and_comes_from_the_definition(client):
    detail = client.get("/agents/architecture").json()
    assert set(detail) == {
        "id", "name", "role", "colour", "rule_count", "kind",
        "instructions", "triggers", "scope", "limits", "rule_lists", "tools",
    }  # fmt: skip
    source = _definition("architecture")
    assert detail["id"] == "architecture" and detail["kind"] == "reviewer"
    assert detail["name"] == source["name"] and detail["role"] == source["role"]
    assert detail["colour"] == source["colour"].lower()
    assert detail["instructions"] == source["instructions"]
    assert detail["triggers"] == source["triggers"]
    assert detail["scope"] == {"disciplines": ["architectural"]}
    assert detail["limits"] == {"max_findings_per_rule": 20, "min_confidence": 0.3}


def test_tools_are_exactly_the_ones_the_definition_lists_with_registry_descriptions(client):
    for agent_id in get_agent_configs():
        detail = client.get(f"/agents/{agent_id}").json()
        actions = _definition(agent_id)["actions"]
        listed = [*actions.get("server", []), *actions.get("browser", [])]
        assert [t["name"] for t in detail["tools"]] == listed, agent_id
        for tool in detail["tools"]:
            assert set(tool) == {"name", "kind", "description"}
            spec = TOOLS[tool["name"]]
            assert tool["kind"] == spec.kind and tool["description"] == spec.description
            assert len(tool["description"]) > 10  # a real sentence, not a placeholder

    # A tool in the registry that the agent's definition does not list is not shown.
    architecture = {t["name"] for t in client.get("/agents/architecture").json()["tools"]}
    assert "draft_notice" in TOOLS and "draft_notice" not in architecture
    assert "start_review" not in architecture and "notice_review" not in architecture
    coordinator = {t["name"] for t in client.get("/agents/coordinator").json()["tools"]}
    assert "start_review" in coordinator and "raise_issue" not in coordinator


def test_rule_lists_count_the_rules_a_review_would_run(client, engine):
    with Session(engine) as s:
        pid = mini_set(s)["project_id"]
        s.add(RuleList(id="rl-co", project_id=pid, key="company-abc", name="Practice checklist",
                       agent_id="company-assistant", source="company_document"))  # fmt: skip
        s.flush()
        for i, (enabled, confirmed) in enumerate([(True, True), (True, False), (False, True)]):
            s.add(Rule(project_id=pid, rule_list_id="rl-co", key=f"company-abc.{i}", text="x",
                       enabled=enabled, confirmed=confirmed))  # fmt: skip
        s.commit()

    listed = {a["id"]: a for a in client.get(f"/agents?project_id={pid}").json()}
    for agent_id, agent in listed.items():
        detail = client.get(f"/agents/{agent_id}?project_id={pid}").json()
        # The detail agrees with the agents list, and its lists add up to it.
        assert detail["rule_count"] == agent["rule_count"], agent_id
        assert sum(rl["rule_count"] for rl in detail["rule_lists"]) == detail["rule_count"]

    architecture = client.get(f"/agents/architecture?project_id={pid}").json()
    assert [rl["key"] for rl in architecture["rule_lists"]] == ["arch-core"]
    assert architecture["rule_lists"][0]["name"] == "Architecture core checks"
    before = architecture["rule_count"]
    assert before > 0

    company = client.get(f"/agents/company-assistant?project_id={pid}").json()
    assert company["rule_lists"] == [
        {"key": "company-abc", "name": "Practice checklist", "rule_count": 1}
    ]  # only the rule that is both enabled and confirmed
    assert client.get(f"/agents/coordinator?project_id={pid}").json()["rule_lists"] == []

    with Session(engine) as s:
        rule = s.exec(
            select(Rule).where(Rule.project_id == pid, Rule.key.startswith("arch-core."))
        ).first()
        rule.enabled = False
        s.add(rule)
        s.commit()
    after = client.get(f"/agents/architecture?project_id={pid}").json()["rule_count"]
    assert after == before - 1


def test_without_a_project_the_built_in_lists_are_shown(client):
    detail = client.get("/agents/architecture").json()
    assert [rl["key"] for rl in detail["rule_lists"]] == ["arch-core"]
    assert detail["rule_count"] == detail["rule_lists"][0]["rule_count"] > 0
    # Lists made from a practice's documents exist only inside a project.
    assert client.get("/agents/company-assistant").json()["rule_lists"] == []


def test_unknown_agent_or_project_is_404(client):
    assert client.get("/agents/not-an-agent").status_code == 404
    missing = client.get("/agents/architecture?project_id=" + "0" * 32)
    assert missing.status_code == 404 and "Project" in missing.json()["detail"]


def test_meta_tools_lists_the_whole_registry_and_who_may_use_each(client):
    tools = client.get("/meta/tools").json()
    assert {t["name"] for t in tools} == set(TOOLS)
    assert [t["kind"] for t in tools] == sorted(t["kind"] for t in tools)[::-1]  # server first
    by_name = {t["name"]: t for t in tools}
    for tool in tools:
        assert set(tool) == {"name", "kind", "description", "parameters", "writes", "agents"}
        assert tool["parameters"]["type"] == "object"
        assert tool["writes"] == sorted(TOOLS[tool["name"]].writes)

    assert by_name["start_review"]["agents"] == ["coordinator"]
    assert by_name["query_elements"]["writes"] == []  # read-only
    assert "finding" in by_name["raise_issue"]["writes"]
    assert set(by_name["raise_issue"]["agents"]) == {
        "architecture", "company-assistant", "cross-discipline"
    }  # fmt: skip
    # What /meta/tools says an agent may use is what /agents/{id} lists for it.
    for agent_id in get_agent_configs():
        mine = {t["name"] for t in tools if agent_id in t["agents"]}
        assert mine == {t["name"] for t in client.get(f"/agents/{agent_id}").json()["tools"]}
