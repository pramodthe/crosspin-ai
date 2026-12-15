"""Load the built-in rule lists (`rules/*.yaml`) and copy them into a new project.

`load_rule_files()` validates every rule file (each lookup plan against the
primitives) and caches the result; a broken file raises `RuleFileError`
naming the file and the problem. `seed_project_rules()` gives a new project
its own copy of every list, so enabling or disabling a rule in one project
does not affect others (R14.5).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlmodel import Session

from index.models import Rule, RuleList
from rules.dsl import describe_plan, parse_plan, template_for_plan


class RuleFileError(Exception):
    """A built-in rule file is invalid; the message names the file and the problem."""


class RuleFinding(BaseModel):
    """Finding wording for a built-in rule."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    body: str | None = None
    severity: Literal["info", "check", "warning"] = "check"


class RuleEntry(BaseModel):
    """One rule in a built-in rule file."""

    model_config = ConfigDict(extra="forbid")

    id: str
    text: str = Field(min_length=3)
    kind: Literal["lookup", "judged"] = "lookup"
    scope: dict = Field(default_factory=dict)
    plan: dict = Field(default_factory=dict)
    interpretation: str | None = None
    finding: RuleFinding = Field(default_factory=RuleFinding)
    enabled: bool = True

    @model_validator(mode="after")
    def _plan_valid(self) -> RuleEntry:
        if self.kind == "lookup":
            parse_plan(self.plan)  # raises with the primitive's problem
        return self


class RuleFile(BaseModel):
    """A built-in rule list file."""

    model_config = ConfigDict(extra="forbid")

    key: str
    name: str
    agent: str
    rules: list[RuleEntry]

    @model_validator(mode="after")
    def _keys_prefixed(self) -> RuleFile:
        seen: set[str] = set()
        for r in self.rules:
            if not r.id.startswith(self.key + "."):
                raise ValueError(f"rule id '{r.id}' must start with '{self.key}.'")
            if r.id in seen:
                raise ValueError(f"duplicate rule id '{r.id}'")
            seen.add(r.id)
        return self


def _load(path: Path) -> RuleFile:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return RuleFile.model_validate(data)
    except yaml.YAMLError as exc:
        raise RuleFileError(f"rules/{path.name}: not valid YAML ({exc})") from exc
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or '(file)'}: {e['msg']}" for e in exc.errors()
        )
        raise RuleFileError(f"rules/{path.name}: {problems}") from exc


def load_rule_files(rules_dir: Path | None = None) -> list[RuleFile]:
    """Load and validate every built-in rule file.

    Args:
        rules_dir: Folder of YAML files; the repository's `rules/` by default.

    Returns:
        The rule files in file-name order. Empty if the folder has none.

    Raises:
        RuleFileError: If a file is invalid, naming the file and the problem.
    """
    if rules_dir is None:
        return list(_cached_rule_files())
    return [_load(p) for p in sorted(rules_dir.glob("*.yaml"))]


@lru_cache(maxsize=1)
def _cached_rule_files() -> tuple[RuleFile, ...]:
    from config import get_settings

    folder = get_settings().rules_dir
    return tuple(_load(p) for p in sorted(folder.glob("*.yaml"))) if folder.is_dir() else ()


def seed_project_rules(session: Session, project_id: str) -> None:
    """Create the project's rule lists and rules from `rules/*.yaml`.

    Each project gets its own copy so a user can enable or disable rules in
    one project without affecting others (R14.5). Does not commit.

    Args:
        session: Open database session.
        project_id: The newly created project.

    Raises:
        RuleFileError: If a built-in rule file is invalid.
    """
    for rf in load_rule_files():
        rule_list = RuleList(
            project_id=project_id, key=rf.key, name=rf.name, agent_id=rf.agent, source="built_in"
        )
        session.add(rule_list)
        session.flush()
        for entry in rf.rules:
            template = template_for_plan(entry.plan)
            template.update(entry.finding.model_dump(exclude_none=True))
            interpretation = entry.interpretation or (
                describe_plan(entry.plan) if entry.kind == "lookup" else ""
            )
            session.add(
                Rule(
                    project_id=project_id,
                    rule_list_id=rule_list.id,
                    key=entry.id,
                    text=entry.text,
                    kind=entry.kind,
                    plan=dict(entry.plan),
                    scope=dict(entry.scope),
                    finding_template=template,
                    interpretation=interpretation,
                    enabled=entry.enabled,
                    confirmed=True,
                )
            )
    session.flush()
