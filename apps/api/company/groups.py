"""Which group an upload belongs to: Requirements or Past reviews.

`docs/company-knowledge-v2.md`: company knowledge is fed by two kinds of
upload. **Requirements** say what to follow (a certifier's documentation
requirements, an office checklist, a drafting standard, a specification);
each becomes checks. **Past reviews** teach what reviewers flag and how they
write it (marked-up PDFs, review letters, RFI and comment registers).

A document's stored `kind` decides its group:

    requirements, standard, specification, details, other   -> "requirements"
    past_review, past_project                                -> "past_reviews"
    spreadsheet   -> "past_reviews" when its headers look like a comment
                     register (a column named like Comment, Remark, Issue,
                     Query or RFI), otherwise "requirements"

Older kinds keep working; new uploads use "requirements" or "past_review".
"""

from __future__ import annotations

import re

REQUIREMENTS = "requirements"
PAST_REVIEWS = "past_reviews"

REQUIREMENT_KINDS = ("requirements", "standard", "specification", "details", "other")
PAST_REVIEW_KINDS = ("past_review", "past_project")
RULE_KINDS = ("requirements", "standard")  # kinds whose rules are proposed from the text

# Header words that make a spreadsheet a comment register, and words that
# make a header something else (a drawing register's "Issue date", "Rev").
_REGISTER_WORDS = re.compile(
    r"\b(?:comments?|remarks?|issues?|query|queries|rfis?|observations?)\b", re.IGNORECASE
)
_NOT_REGISTER_WORDS = re.compile(r"\b(?:date|rev|revision|no\.?|number|status)\b", re.IGNORECASE)


def is_comment_register(headers: list[str]) -> bool:
    """Return whether a table's headers look like an RFI or comment register.

    Args:
        headers: The header row, e.g. ["No.", "Sheet", "From", "Comment", "Status"].

    Returns:
        True when a column is named like Comment, Remark, Issue, Query or RFI
        (e.g. "Comment", "Reviewer remarks", "RFI"); a column such as "Issue
        date" or "RFI No." does not count on its own.
    """
    for header in headers:
        text = str(header or "")
        if _REGISTER_WORDS.search(text) and not _NOT_REGISTER_WORDS.search(text):
            return True
    return False


def tables_look_like_register(tables: list[dict] | None) -> bool:
    """Return whether any worksheet of a spreadsheet is a comment register.

    Args:
        tables: `CompanyDocument.tables`: [{"headers": [...], ...}, ...].

    Returns:
        True if a worksheet's headers pass `is_comment_register`.
    """
    return any(is_comment_register(list(t.get("headers") or [])) for t in tables or [])


def document_group(kind: str | None, tables: list[dict] | None = None) -> str:
    """Return the group of a company document: "requirements" or "past_reviews".

    Args:
        kind: The stored kind, e.g. "past_review", "standard" or "spreadsheet".
        tables: The spreadsheet's tables, used to tell a comment register from
            a schedule; None or empty counts as not a register.

    Returns:
        "past_reviews" for past reviews (and spreadsheets that are comment
        registers); "requirements" for everything else.
    """
    if kind in PAST_REVIEW_KINDS:
        return PAST_REVIEWS
    if kind == "spreadsheet":
        return PAST_REVIEWS if tables_look_like_register(tables) else REQUIREMENTS
    return REQUIREMENTS


def proposes_rules(kind: str | None) -> bool:
    """Return whether rules are proposed from a document of this kind (its requirements)."""
    return kind in RULE_KINDS
