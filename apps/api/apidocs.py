"""Turn the endpoints' docstrings into the API reference people read.

Every endpoint has a Google-style docstring. FastAPI on its own would show
the function name as the title ("Create Demo Project") and the raw docstring
below it. `install(app)` makes the interactive reference at `/docs`, the
schema at `/openapi.json` and the generated `docs/api.md` read from the same
words instead:

    - the first docstring line becomes the endpoint's summary;
    - the description keeps the explanation, then "Returns" and "Errors";
    - each path or query parameter gets its line from `Args:`.

Usage:

    app = FastAPI(...)
    app.include_router(...)
    apidocs.install(app)          # after every router is included

`parse_docstring()` is also used by `scripts/export_docs.py`.
"""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass, field

from fastapi import FastAPI

_METHODS = ("get", "post", "put", "patch", "delete")
_SECTION = re.compile(r"^(Args|Attributes|Returns|Yields|Raises):\s*$")
_ITEM = re.compile(r"^(\*{0,2}[A-Za-z_][A-Za-z0-9_.]*)(?: \([^)]*\))?:\s*(.*)$")
# Requirement and contract codes at the end of a summary, e.g. "(R1.1, R14.5)" or "(B9)".
_CODES = re.compile(r"\s*\((?:(?:contract|design\.md)\s[\d., ]+|[RBP]\d+[\d.]*)(?:[,;]\s*[^)]*)?\)")


@dataclass
class Doc:
    """A docstring split into its parts.

    Attributes:
        summary: The first line, e.g. "Create a workspace for a practice."
        body: The explanation between the summary and the first section.
        args: Argument name to description, from `Args:` (or `Attributes:`).
        returns: The text of `Returns:` (or `Yields:`), as one paragraph.
        raises: Exception name to description, from `Raises:`.
    """

    summary: str = ""
    body: str = ""
    args: dict[str, str] = field(default_factory=dict)
    returns: str = ""
    raises: dict[str, str] = field(default_factory=dict)

    @property
    def errors(self) -> str:
        """Return the HTTP errors in words, e.g. "404 if the project does not exist"."""
        return "; ".join(text for text in self.raises.values() if text)

    @property
    def title(self) -> str:
        """Return the summary as a title: no final full stop, no requirement codes."""
        return strip_codes(self.summary).rstrip(". ")

    def markdown(self) -> str:
        """Return the description for the reference: body, then Returns and Errors."""
        parts = [self.body] if self.body else []
        if self.returns:
            parts.append(f"**Returns:** {self.returns}")
        if self.errors:
            parts.append(f"**Errors:** {self.errors}")
        return "\n\n".join(parts)


def strip_codes(text: str) -> str:
    """Remove requirement and contract codes that mean nothing to an outside reader.

    Args:
        text: A sentence or paragraph, e.g. "Kept across runs (R9.7)."

    Returns:
        The text without bracketed codes such as "(R9.7)", "(R1.1, R14.5)",
        "(B9)" or "(contract 3.2, 4)", e.g. "Kept across runs." Other
        brackets are left alone.
    """
    return _CODES.sub("", text)


def _join(lines: list[str]) -> str:
    return " ".join(line.strip() for line in lines if line.strip())


def parse_docstring(text: str | None) -> Doc:
    """Split a Google-style docstring into summary, body and sections.

    Args:
        text: The docstring, e.g. `function.__doc__`; None or "" is allowed.

    Returns:
        The parts. Every part is empty for a missing docstring; a docstring
        with no sections has only `summary` and `body`.
    """
    if not text:
        return Doc()
    lines = inspect.cleandoc(text).splitlines()
    doc = Doc(summary=lines[0].strip())
    body: list[str] = []
    section: str | None = None
    block: list[str] = []

    def close() -> None:
        if section is None:
            return
        if section in ("Returns", "Yields"):
            doc.returns = _join(block)
            return
        target = doc.raises if section == "Raises" else doc.args
        name = None
        for line in block:
            item = _ITEM.match(line.strip()) if len(line) - len(line.lstrip()) <= 4 else None
            if item:
                name = item.group(1).lstrip("*")
                target[name] = item.group(2).strip()
            elif name and line.strip():
                target[name] = f"{target[name]} {line.strip()}".strip()

    for line in lines[1:]:
        heading = _SECTION.match(line)
        if heading:
            close()
            section, block = heading.group(1), []
        elif section is None:
            body.append(line)
        else:
            block.append(line)
    close()
    doc.body = "\n".join(body).strip()
    return doc


def has_automatic_summary(operation: dict) -> bool:
    """Tell whether an operation's summary was made by FastAPI from the function name.

    Args:
        operation: An operation object as FastAPI first builds it.

    Returns:
        True when the summary is missing or is the function name in title
        case ("Create Workspace"); False when the route gave `summary=`.
    """
    summary = operation.get("summary", "")
    # The operation id starts with the function name: "create_workspace_...".
    made_from_name = summary.lower().replace(" ", "_") + "_"
    return not summary or operation.get("operationId", "").startswith(made_from_name)


def describe_operation(operation: dict) -> None:
    """Rewrite one OpenAPI operation in place from the docstring it carries.

    FastAPI puts the endpoint's whole docstring in `description` and, unless
    the route names one, makes `summary` from the function name. This sets
    the summary to the first docstring line, the description to the
    explanation plus "Returns" and "Errors", and fills parameter
    descriptions from `Args:`. A summary given on the route is kept.

    Args:
        operation: The operation object of one path and method.
    """
    doc = parse_docstring(operation.get("description"))
    if not doc.summary:
        return
    if has_automatic_summary(operation):
        operation["summary"] = doc.title
        operation["description"] = doc.markdown()
    else:
        operation["description"] = "\n\n".join(p for p in (doc.summary, doc.markdown()) if p)
    if not operation["description"]:
        del operation["description"]
    for parameter in operation.get("parameters", []):
        described = doc.args.get(parameter.get("name", ""))
        if described and not parameter.get("description"):
            parameter["description"] = described


def install(app: FastAPI) -> None:
    """Make the app's API reference read from the endpoints' docstrings.

    Call it once, after every router is included. It changes what `/docs`
    and `/openapi.json` say, never how an endpoint behaves.

    Args:
        app: The application whose routes are already registered.
    """
    build = app.openapi

    def openapi() -> dict:
        if app.openapi_schema is None:
            schema = build()  # FastAPI stores it on the app and returns it
            for item in schema.get("paths", {}).values():
                for method, operation in item.items():
                    if method in _METHODS:
                        describe_operation(operation)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]
