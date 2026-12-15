"""Honest wording: catch text that claims a design complies or is safe (R21.1).

Every finding body, chat reply, run report and notice is passed through
`check_wording` in tests, and generated (model) text is passed through
`make_honest` before it is stored or shown.

Limits: this is a phrase list, not a language model. It ignores text inside
double quotes (a passage quoted from a company document is not our claim) and
disclaimers such as "This does not mean the change is safe".
"""

from __future__ import annotations

import re

STANDING_NOTICE = (
    "Findings need a person's review. This tool checks presence and consistency; "
    "it does not certify compliance."
)

# Phrases that claim compliance or correctness (contract 5.7), plus close variants.
_CLAIMS = [
    r"compl(?:y|ies|ied|ying)",
    r"compliant",
    r"in compliance",
    r"compliance with",
    r"meets? (?:the )?(?:building )?codes?",
    r"meets? (?:the |all )?(?:requirements|standards?|regulations?)",
    r"conforms? (?:to|with)",
    r"(?:is|are|was|were) (?:all )?correct",
    r"no issues",
    r"safe(?:ly)?",
    r"certif(?:y|ies|ied) (?:that|the)",
]
_CLAIM_RE = re.compile(r"\b(?:" + "|".join(_CLAIMS) + r")\b", re.IGNORECASE)

# A claim phrase after one of these, in the same sentence, is a disclaimer.
_DISCLAIMER_RE = re.compile(
    r"\b(?:does not|doesn't|do not|don't|did not|cannot|can't|never|not)\s+"
    r"(?:\w+\s+){0,2}?(?:mean|means|certify|certifies|say|says|state|states|claim|claims|"
    r"confirm|confirms|show|shows|prove|proves|tell|tells|guarantee|guarantees)\b",
    re.IGNORECASE,
)
# "does not certify the set" disclaims; but "is not compliant" still judges
# compliance (R16.6), so only a negated "certify" is let through.
_NEGATED_RE = re.compile(
    r"\b(?:not|never|cannot|can't|doesn't|don't|isn't|aren't|won't|wasn't)\s+(?:\w+\s+){0,2}$",
    re.IGNORECASE,
)
_QUOTED_RE = re.compile(r'"[^"]*"|“[^”]*”')
_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]?")


def check_wording(text: str) -> list[str]:
    """Return the phrases in a text that claim compliance, correctness or safety.

    Args:
        text: A finding body, reply, report or notice, e.g. "The set complies."

    Returns:
        The offending phrases in the order they appear, e.g. ["complies"].
        Empty if the text makes no such claim.
    """
    if not text:
        return []
    unquoted = _QUOTED_RE.sub(" ", text)
    found: list[str] = []
    for sentence in _SENTENCE_RE.findall(unquoted):
        for match in _CLAIM_RE.finditer(sentence):
            before = sentence[: match.start()]
            if _DISCLAIMER_RE.search(before):
                continue
            if match.group(0).lower().startswith("certif") and _NEGATED_RE.search(before):
                continue
            found.append(match.group(0))
    return found


def make_honest(text: str, fallback: str | None = None) -> str:
    """Return text that makes no compliance claim, replacing or annotating it.

    Args:
        text: Generated text, e.g. a model's finding explanation.
        fallback: Text to use instead when `text` makes a claim; when None the
            standing notice is appended to the text instead.

    Returns:
        `text` unchanged when it passes `check_wording`; otherwise `fallback`,
        or `text` followed by the standing notice.
    """
    if not check_wording(text):
        return text
    if fallback is not None:
        return fallback
    return f"{text}\n\n(Correction: {STANDING_NOTICE})"
