"""The generated documents in `docs/` must match the code, and read well.

`docs/openapi.json`, `docs/api.md` and `docs/agent-capabilities.md` are written by
`scripts/export_docs.py`. The first test fails when a committed file is out
of date and names the command that regenerates it.
"""

import json
import re
from pathlib import Path

import pytest
from sqlmodel import SQLModel

import apidocs
import config
import index.models  # noqa: F401  (registers the tables)
import storage
from agents.config import get_agent_configs
from agents.tools import TOOLS
from scripts import export_docs

REGENERATE = f"Regenerate them with:  {export_docs.COMMAND}"


@pytest.fixture(scope="module")
def built() -> dict[str, str]:
    return export_docs.build()


def test_committed_docs_match_the_code(built):
    stale = []
    for name, text in built.items():
        path = export_docs.DOCS_DIR / name
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            stale.append(f"docs/{name}")
    assert not stale, (
        f"{', '.join(stale)} no longer match the code (an endpoint, a docstring, an agent "
        f"file, a rule file, the tool registry or the web client's types changed). {REGENERATE}"
    )


def test_building_twice_gives_the_same_bytes_and_no_dates(built):
    assert export_docs.build() == built
    assert list(built) == ["openapi.json", "api.md", "agent-capabilities.md"]
    for name in ("api.md", "agent-capabilities.md"):
        assert not re.search(r"20\d{2}-\d{2}-\d{2}", built[name]) and "Generated on" not in built[name], name


def test_every_endpoint_has_a_tag_and_a_real_summary_and_is_in_api_md(built):
    schema = json.loads(built["openapi.json"])
    known_tags = {tag["name"] for tag in schema["tags"]}
    count = 0
    for path, item in schema["paths"].items():
        for method, operation in item.items():
            where = f"{method.upper()} {path}"
            count += 1
            assert operation.get("tags"), f"{where} has no tag"
            assert set(operation["tags"]) <= known_tags, f"{where}: tag missing from API_TAGS"
            summary = operation.get("summary", "")
            # A summary made from the function name ("Create Workspace") means no docstring.
            assert summary and not apidocs.has_automatic_summary(operation), (
                f"{where} needs a docstring whose first line says what it does"
            )
            assert f"### `{where}`" in built["api.md"], f"{where} is missing from docs/api.md"
    assert count > 50 and f": {count} endpoints in " in built["api.md"]


def test_api_md_says_what_each_endpoint_takes_and_returns(built):
    text = built["api.md"]
    sections = text.split("\n### `")[1:]
    endpoints = [s for s in sections if s.split(" ", 1)[0] in ("GET", "POST", "PATCH", "DELETE")]
    for section in endpoints:
        title = section.splitlines()[0]
        assert "**Response" in section.split("\n## ")[0], f"{title} states no response"
    # A typed body is listed field by field, and a typed response links to its fields.
    workspace = next(s for s in endpoints if s.startswith("POST /workspaces`"))
    assert "| `name` | string | yes |" in workspace
    assert "[WorkspaceOut](#workspaceout)" in workspace
    assert "### WorkspaceOut" in text and "### FindingOut" in text
    # Internal requirement codes are not shown to outside readers.
    assert "(R9." not in text and "(R21." not in text


def test_agents_md_has_the_matrix_every_agent_and_every_tool(built):
    text = built["agent-capabilities.md"]
    assert "built with **only the tools its definition lists**" in text
    assert "refuses anything not listed" in text
    configs = get_agent_configs()
    for cfg in configs.values():
        assert f"### {cfg.name} (`{cfg.id}`)" in text
        assert cfg.role in text
    rows = {
        line.split("|")[1].strip().strip("`"): [cell.strip() for cell in line.split("|")[3:-1]]
        for line in text.split("## Capability matrix")[1].split("## Tools")[0].splitlines()
        if line.startswith("| `")
    }
    assert set(rows) == set(TOOLS)
    for name, cells in rows.items():
        allowed = ["yes" if name in cfg.tool_names() else "" for cfg in configs.values()]
        assert cells == allowed, name
    for spec in TOOLS.values():
        assert " ".join(spec.description.split()).replace("|", "\\|") in text, spec.name


def test_typescript_reader_understands_the_client_files():
    shapes = export_docs.parse_ts_shapes(
        """
        export type Kind = "a" | "b";
        export interface Base { id: string; }
        export interface Thing extends Base {
          kind: Kind; // which one { not a brace }
          /** Where it is. */
          box?: [number, number] | null;
          items: { name: string; count: number }[]; // most first
        }
        """
    )
    thing = shapes["Thing"]
    assert shapes["Kind"].alias == '"a" | "b"' and thing.extends == ["Base"]
    assert [(f.name, f.type, f.optional, f.note) for f in thing.fields] == [
        ("kind", "Kind", False, "which one { not a brace }"),
        ("box", "[number, number] | null", True, "Where it is."),
        ("items", "{ name: string; count: number }[]", False, "most first"),
    ]
    calls = export_docs.parse_client_calls(
        """
        async function request<T>(method: string, path: string): Promise<T> {}
        export const api = {
          one: (id: string) => request<Thing>("GET", `/things/${id}`),
          many: (id: string, q?: string) =>
            request<Thing[]>("GET", `/things/${id}/parts${q ? `?q=${q}` : ""}`),
          either: (s: { a: string } | { b: string }) =>
            request<{ ok: boolean }>("POST", "a" in s ? `/a/${s.a}/go` : `/b/${s.b}/go`, {}),
        };
        """
    )
    assert calls == {
        ("GET", "/things/{}"): "Thing",
        ("GET", "/things/{}/parts"): "Thing[]",
        ("POST", "/a/{}/go"): "{ ok: boolean }",
        ("POST", "/b/{}/go"): "{ ok: boolean }",
    }


def test_docstrings_become_summary_returns_and_errors():
    doc = apidocs.parse_docstring(
        """Return a thing (R1.2).

        More about it (R9.7).

        Args:
            thing_id: The thing, e.g. "t1".
            session: Database session.

        Returns:
            The thing. Empty if
            there is none.

        Raises:
            HTTPException: 404 if it does not exist.
        """
    )
    assert doc.title == "Return a thing"
    assert doc.args["thing_id"] == 'The thing, e.g. "t1".'
    assert doc.returns == "The thing. Empty if there is none."
    assert doc.errors == "404 if it does not exist."
    assert apidocs.strip_codes(doc.body) == "More about it."
    assert apidocs.strip_codes("Kept (see below) and (B9).") == "Kept (see below) and."


def test_links_inside_api_md_point_at_headings(built):
    text = built["api.md"]
    targets, seen = set(), {}
    for line in text.splitlines():
        heading = re.match(r"#{1,6} (.*)", line)
        if heading:
            slug = re.sub(r"[^a-z0-9 _-]", "", heading.group(1).lower()).replace(" ", "-")
            seen[slug] = seen.get(slug, 0) + 1
            # A repeated heading gets -1, -2, ... as Markdown viewers number them.
            targets.add(slug if seen[slug] == 1 else f"{slug}-{seen[slug] - 1}")
    links = set(re.findall(r"\]\(#([^)]+)\)", text))
    assert links and not links - targets, f"links to nothing: {sorted(links - targets)}"


def test_architecture_md_names_every_table_and_every_setting():
    """The hand-written document must not fall behind the models or the settings."""
    text = (export_docs.DOCS_DIR / "architecture.md").read_text(encoding="utf-8")
    diagram = text.split("```mermaid\nerDiagram", 1)[1].split("```", 1)[0]
    stored = text.split("### 3.1 In the database", 1)[1].split("### 3.2", 1)[0]
    for table in SQLModel.metadata.sorted_tables:
        assert re.search(rf"^  {table.name} \{{$", diagram, re.M), (
            f"table `{table.name}` is missing from the ER diagram in docs/architecture.md"
        )
        assert f"| `{table.name}` |" in stored, (
            f"table `{table.name}` is missing from 'What is stored where' in docs/architecture.md"
        )
    sources = (Path(config.__file__), Path(storage.__file__))
    read = set()
    for source in sources:
        code = source.read_text(encoding="utf-8")
        read |= set(re.findall(r'_env\(\s*"([A-Z0-9_]+)"', code))
        read |= set(re.findall(r'os\.environ\.get\(\s*"([A-Z0-9_]+)"', code))
    assert len(read) > 20
    configuration = text.split("## 9. Configuration", 1)[1].split("## 10.", 1)[0]
    missing = sorted(name for name in read if f"`{name}`" not in configuration)
    assert not missing, f"settings missing from 'Configuration' in docs/architecture.md: {missing}"
