"""Inspectors: drawing checks that come from a document the practice uploaded.

`inspectors.specs` turns a processed company document (a code, a standard, a
certifier's checklist) into a team of inspector specs, one per topic the
document itself names. `inspectors.runner` runs those inspectors over a
project's drawing sheets: each inspector is a Pydantic AI agent with its own
isolated context (its topic's passages and the sheet's tiles) and two tools,
and every finding it submits is verified against the document before it is
stored.

Nothing here knows any building code. The clauses a drawing is checked
against are only ever the passages of the uploaded document.
"""
