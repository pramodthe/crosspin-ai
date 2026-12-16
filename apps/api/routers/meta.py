"""What the system is made of, for people and tools that want to inspect it.

`GET /meta/tools` lists the whole tool registry (`agents/tools.py`): every
tool an agent could be given, what it does, the arguments it takes, the
tables it may write and which agents may use it. An agent's own list is in
`GET /agents/{id}`.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from agents.config import get_agent_configs
from agents.tools import TOOLS

router = APIRouter(tags=["meta"])

API_DESCRIPTION = """
REST and AG-UI interface of Crosspin AI: AI agents review PDF construction
drawing sets with a project team.

- JSON is snake_case. Ids are 32 random hex characters and are never sequential.
- Sign up, log in or start as a guest under `/auth` to get a session token, then send
  `Authorization: Bearer <token>` with every request. A person reaches only the
  workspaces they belong to; anything else answers 404, as if it did not exist.
  Stored files are fetched through signed links that expire after about an hour.
- Errors come back as `{"detail": "a message for the user"}` with 400 (bad input),
  401 (no session, or it expired), 403 (a file link expired or was changed),
  404 (unknown id), 409 (email already used), 429 (too many attempts, or review limit
  reached) or 503 (sample files missing).
- `_pt` values are PDF points on the page (origin top-left, y down); `_mm` values are
  real-world millimetres. Boxes are `[x0, y0, x1, y1]`.
- The API calls them findings; the interface calls them issues.

Response shapes are the TypeScript interfaces in `apps/web/lib/api/types.ts`.
The written reference generated from this schema is `docs/api.md`.
""".strip()

# One entry per tag, in the order `/docs` and `docs/api.md` show them.
API_TAGS = [
    {"name": "auth", "description": "Accounts and sessions: sign up, log in, try as a guest."},
    {"name": "workspaces", "description": "A practice's home: its projects and knowledge base."},
    {"name": "projects", "description": "Create and open review projects."},
    {"name": "dashboard", "description": "Numbers for a workspace or a project, computed live."},
    {"name": "demo", "description": "The made-up sample project and its one-click demo steps."},
    {"name": "files", "description": "Upload files and fetch stored ones."},
    {"name": "documents", "description": "Register an uploaded PDF and finish reading it."},
    {"name": "sheets", "description": "Sheet revisions, their elements, scale and changes."},
    {"name": "alignments", "description": "Overlay two sheets on their shared grid."},
    {"name": "measurements", "description": "Measurements people keep on a sheet."},
    {"name": "findings", "description": "Issues raised by agents or pinned by people."},
    {"name": "rules", "description": "Rule lists and plain-English rules agents check."},
    {"name": "company", "description": "A practice's own documents, turned into rules."},
    {
        "name": "inspectors",
        "description": "Inspectors from an uploaded document, run over a project's sheets.",
    },
    {"name": "knowledge", "description": "Search across drawings, documents, issues and lessons."},
    {"name": "lessons", "description": "Lessons learned, drawn from past issues."},
    {"name": "agents", "description": "The agents, what each may do, and the chat endpoint."},
    {"name": "runs", "description": "Review runs and their reports."},
    {"name": "notices", "description": "Drafted notices to consultants. Nothing is ever sent."},
    {"name": "meta", "description": "Health and the tool registry."},
]


class ToolOut(BaseModel):
    """One tool of the registry."""

    name: str
    kind: Literal["server", "browser"] = Field(
        description="Server tools run in the API; browser tools act on the canvas."
    )
    description: str = Field(description="What it does and when to use it, as the model reads it.")
    parameters: dict = Field(description="JSON schema of its arguments.")
    writes: list[str] = Field(description="Tables it may write; empty for a read-only tool.")
    agents: list[str] = Field(description="Ids of the agents whose definition lists it.")


def tools_out() -> list[dict]:
    """Return every tool in the registry with who may use it.

    Returns:
        One dict per tool, server tools first, each group in registry order:
        {"name", "kind": "server" | "browser", "description", "parameters"
        (the JSON schema of its arguments), "writes" (tables it may write,
        sorted; empty for a read-only tool) and "agents" (ids of the agents
        whose definition lists it; empty if none does)}.
    """
    configs = get_agent_configs().values()
    out = []
    for spec in sorted(TOOLS.values(), key=lambda t: t.kind != "server"):
        out.append(
            {
                "name": spec.name,
                "kind": spec.kind,
                "description": spec.description,
                "parameters": spec.parameters,
                "writes": sorted(spec.writes),
                "agents": [cfg.id for cfg in configs if spec.name in cfg.tool_names()],
            }
        )
    return out


@router.get("/meta/tools", response_model=list[ToolOut])
def list_tools() -> list[dict]:
    """List every tool agents can be given, and which agents may use each.

    Returns:
        The tool registry: name, kind, description, parameters, writes and
        agents per tool. No tool edits a drawing, deletes a person's issue
        or sends anything outside the system.
    """
    return tools_out()
