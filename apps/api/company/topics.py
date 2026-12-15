"""What a past review comment is about: its category and, when known, its recurring problem.

Offline learning (no model) needs to tell that "W5 not shown in window
schedule. Provide schedule entry." and "D3 not in door schedule, can't
order" are the same recurring problem. This module holds:

    - `normalise_comment()`: tags -> "<tag>", detail references -> "<ref>",
      sheet numbers -> "<sheet>", numbers -> "<n>", lower case, so two
      comments about different windows read the same;
    - `TOPICS`: a small table of recurring problems, each with its category,
      a plain title ("Window and door tags missing from the schedule"), a
      description, the suggested check it maps to (`company.suggested_checks`)
      and the keywords that recognise it;
    - `categorise()`: a category from keywords, for comments no topic fits.

    topic_for("W5 not shown in window schedule.").key  -> "schedule.tag-not-scheduled"
    categorise("Smoke alarm locations not shown.")     -> "fire"

The workstream that writes findings can use the same functions to put a
finding in a category (`categorise(finding title)`) and compare it with the
patterns. Order matters: the first topic whose keywords all match wins, so
the more specific ones come first (a lintel "sized for" an opening is about
the lintel, not a schedule width).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from company.review_text import comment_body
from index.models import PATTERN_CATEGORIES

_REF_RE = re.compile(r"\b\d{1,3}\s*/\s*[A-Z]{1,3}[-.]?\d{2,4}[A-Z]?\b")
_SHEET_RE = re.compile(r"(?<![\w/])(?!(?:AS|NZS|NCC|BCA)\b)[A-Z]{1,3}[-.]\d{2,4}[A-Z]?\b")
_TAG_RE = re.compile(r"(?<![\w/-])[A-Z]{1,2}\d{1,3}[A-Z]?\b")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
_WORD_RE = re.compile(r"<[a-z]+>|[a-z][a-z'\-]*")
_STOP = {
    "a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "at", "by", "with", "is",
    "are", "be", "been", "this", "that", "these", "those", "it", "its", "as", "from", "all",
    "any", "each", "every", "please", "provide", "show", "shown", "shows", "not", "no",
    "will", "shall", "should", "must", "has", "have", "does", "do", "per", "refer",
    "drawing", "drawings", "sheet", "sheets", "plan", "plans", "<n>", "<tag>", "<sheet>",
    "<ref>", "also", "can", "cannot", "can't", "we", "you", "our", "your",
}  # fmt: skip


def normalise_comment(text: str) -> str:
    """Return a comment in a form where comments about different elements read the same.

    Args:
        text: e.g. "W5 not shown in window schedule (A-501). Provide entry."

    Returns:
        e.g. "<tag> not shown in window schedule (<sheet>). provide entry.";
        reply lines are dropped first.
    """
    body = comment_body(text)
    body = _REF_RE.sub(" <REF> ", body)
    body = _SHEET_RE.sub(" <SHEET> ", body)
    body = _TAG_RE.sub(" <TAG> ", body)
    body = _NUMBER_RE.sub(" <N> ", body)
    return re.sub(r"\s+", " ", body).strip().lower()


def comment_words(text: str) -> set[str]:
    """Return the meaningful words of a comment, for overlap grouping.

    Args:
        text: The comment as written.

    Returns:
        Lower-case words without stop words, tags or numbers, e.g.
        {"window", "schedule", "entry"}. Empty if none remain.
    """
    return {w for w in _WORD_RE.findall(normalise_comment(text)) if w not in _STOP and len(w) > 2}


def overlap(a: set[str], b: set[str]) -> float:
    """Return how much two word sets share: shared words / the smaller set (0 to 1)."""
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


@dataclass(frozen=True)
class Topic:
    """One recurring problem in the offline title table.

    Attributes:
        key: Stable name, e.g. "schedule.tag-not-scheduled"; stored on the
            pattern (`ReviewPattern.key`) so new comments find it again.
        category: One of `index.models.PATTERN_CATEGORIES`.
        title: The pattern's plain title.
        description: What reviewers ask for, in one or two sentences.
        check: The suggested lookup check's key in `company.suggested_checks`;
            None for a problem only a person or a model can judge.
        rule_text: The suggested check in plain words (used for a judged rule).
        all_of: Regular expressions that must all match the comment (lower case).
        none_of: Regular expressions that must not match.
    """

    key: str
    category: str
    title: str
    description: str
    check: str | None
    rule_text: str
    all_of: tuple[str, ...]
    none_of: tuple[str, ...] = ()

    def matches(self, text: str) -> bool:
        """Return whether a lower-case comment is about this problem."""
        return all(re.search(p, text) for p in self.all_of) and not any(
            re.search(p, text) for p in self.none_of
        )


_MISSING = (
    r"\b(?:not shown|not in|not included|missing|omitted|no row|no entry|not listed|"
    r"not scheduled|add(?:ed)? to|provide (?:a )?schedule|not found in|isn't in|is not in)\b"
)
_NOT_TAGGED = (
    r"\b(?:not tagged|no tag|untagged|not shown on (?:the )?(?:plans?|elevations?|drawings?)|"
    r"not found on|not on (?:the )?(?:plans?|elevations?)|tag or (?:delete|remove)|"
    r"(?:delete|remove) from (?:the )?schedule|scheduled but)\b"
)
_MISMATCH = (
    r"\b(?:match|matches|differ\w*|disagree\w*|inconsistent|coordinate|conflict\w*|"
    r"does not equal|doesn't equal|but|vs|versus|not agree)\b"
)

TOPICS: tuple[Topic, ...] = (
    Topic(
        "structure.lintel-not-resized",
        "structure",
        "Lintels not re-sized after openings changed",
        "When a window or door opening changes size, reviewers ask for the lintel over it to be "
        "re-sized by the engineer and the lintel schedule updated.",
        None,
        "When an opening changes size, its lintel is re-sized and the lintel schedule updated.",
        (
            r"\blintels?\b",
            r"\b(?:resiz\w*|re-siz\w*|re-design\w*|redesign\w*|sized for|not updated|widen\w*|grew|"
            r"increas\w*|now|revised|changed|to suit|check\w*|confirm\w*)\b",
        ),
    ),
    Topic(
        "dimension.schedule-mismatch",
        "dimension",
        "Schedule sizes do not match the plan dimensions",
        "Reviewers ask for a window or door's size in the schedule to agree with the dimension "
        "on the plan.",
        "width-matches-schedule",
        "A window or door's scheduled width agrees with its dimension on the plan.",
        (
            r"\bschedul\w*",
            r"\b(?:width|wide|dimension\w*|size|sizes|<n>\s*mm|\d{3,4})\b",
            _MISMATCH,
        ),
        (r"\blintel",),
    ),
    Topic(
        "schedule.row-not-tagged",
        "schedule",
        "Scheduled windows and doors not tagged on the drawings",
        "Reviewers ask for every item in the window and door schedules to be tagged on a plan or "
        "elevation, or removed from the schedule.",
        "schedule-row-has-tag",
        "Every row of the window and door schedules has a tag on a plan or elevation.",
        (r"\bschedul\w*", _NOT_TAGGED),
    ),
    Topic(
        "schedule.tag-not-scheduled",
        "schedule",
        "Window and door tags missing from the schedule",
        "Reviewers ask for every window and door tagged on the drawings to have an entry in the "
        "matching schedule.",
        "tag-has-schedule-row",
        "Every window and door tag has a row in its schedule.",
        (r"\bschedul\w*", _MISSING),
    ),
    Topic(
        "reference.missing-sheet",
        "reference",
        "Detail references point to sheets not in the set",
        "Reviewers ask for every detail and section reference to point to a sheet that is issued "
        "with the set.",
        "reference-resolves",
        "Every detail or section reference points to a sheet in the set.",
        (
            r"\b(?:details?|sections?|referenced?|references|callouts?|\d+\s*/\s*[a-z]{1,3}-?\d+)\b",
            r"\b(?:not provided|not included|missing|not in (?:the )?set|does not exist|not found|"
            r"not issued|not supplied|no such sheet|cannot be found|can't find|not part of)\b",
        ),
    ),
    Topic(
        "title_block.revision",
        "title_block",
        "Revision missing from the title block",
        "Reviewers ask for a revision to be shown in the title block of every sheet.",
        "title-revision",
        "Every sheet's title block has a revision.",
        (
            r"\b(?:revision|rev)\b",
            r"\b(?:title ?block|missing|provide|not shown|blank|no revision|has no|without)\b",
        ),
        (r"\brevision cloud",),
    ),
    Topic(
        "title_block.scale",
        "title_block",
        "Scale missing from the title block",
        "Reviewers ask for a scale to be shown in the title block of every sheet.",
        "title-scale",
        "Every sheet's title block has a scale.",
        (
            r"\bscale\b",
            r"\b(?:title ?block|missing|provide|not shown|blank|no scale|has no|without)\b",
        ),
        (r"\bdo not scale\b",),
    ),
    Topic(
        "title_block.date",
        "title_block",
        "Date missing from the title block",
        "Reviewers ask for the drawing date to be shown in the title block of every sheet.",
        "title-date",
        "Every sheet's title block has a date.",
        (
            r"\bdate[ds]?\b|\bundated\b",
            r"\b(?:title ?block|missing|provide|not shown|blank|no date|has no|without|undated)\b",
        ),
    ),
    Topic(
        "title_block.incomplete",
        "title_block",
        "Title block details incomplete",
        "Reviewers ask for the title block of every sheet to be filled in.",
        None,
        "Every sheet's title block is complete.",
        (r"\btitle ?blocks?\b",),
    ),
    Topic(
        "waterproofing.wet-areas",
        "waterproofing",
        "Waterproofing notes missing for wet areas",
        "Reviewers ask for wet areas to carry a waterproofing note or detail to AS 3740.",
        "waterproofing-note",
        "The general notes include a waterproofing note for wet areas.",
        (r"\b(?:waterproof\w*|membranes?|wet areas?|as ?3740|tanking|shower recess)\b",),
    ),
    Topic(
        "levels.floor-levels",
        "levels",
        "Floor levels (FFL and RLs) not shown",
        "Reviewers ask for finished floor levels and reduced levels to be shown to every room and "
        "on the elevations.",
        None,
        "Finished floor levels (FFL) and RLs are shown to every room.",
        (r"\b(?:ffls?|floor levels?|rls?|reduced levels?|finished floor|ceiling heights?)\b",),
    ),
    Topic(
        "dimension.overall",
        "dimension",
        "Overall dimensions do not add up",
        "Reviewers ask for overall dimensions to equal the sum of the dimension strings.",
        None,
        "Overall dimensions equal the sum of the dimension strings.",
        (
            r"\b(?:overall|sum of|add up|adds up|strings?)\b",
            r"\b(?:dimension\w*|dims?|strings?|add up|adds up)\b",
        ),
    ),
    Topic(
        "structure.bearing",
        "structure",
        "Beam and lintel bearings not shown",
        "Reviewers ask for the bearing of beams and lintels to be shown and dimensioned.",
        None,
        "The bearing of every beam and lintel is shown.",
        (r"\bbearings?\b",),
    ),
    Topic(
        "structure.bracing",
        "structure",
        "Bracing and tie-down details not shown",
        "Reviewers ask for the engineer's bracing and tie-down details to be shown.",
        None,
        "Bracing and tie-down details are shown.",
        (r"\b(?:bracing|tie-?downs?|tie downs?|hold-?downs?)\b",),
    ),
    Topic(
        "fire.smoke-alarms",
        "fire",
        "Smoke alarm locations not shown",
        "Reviewers ask for smoke alarm locations to be shown on the plans.",
        None,
        "Smoke alarm locations are shown on the plans.",
        (r"\bsmoke (?:alarms?|detectors?)\b",),
    ),
    Topic(
        "fire.bushfire",
        "fire",
        "Bushfire (BAL) construction not noted",
        "Reviewers ask for the bushfire attack level and its construction requirements to be "
        "noted.",
        None,
        "The bushfire attack level (BAL) and its construction requirements are noted.",
        (r"\b(?:bal|bushfire|bal-\w+)\b",),
    ),
    Topic(
        "access.balustrades",
        "access",
        "Balustrade and handrail heights not shown",
        "Reviewers ask for balustrade and handrail heights and openings to be shown.",
        None,
        "Balustrade and handrail heights are shown.",
        (r"\b(?:balustrad\w*|handrails?|barriers?)\b",),
    ),
    Topic(
        "access.stairs",
        "access",
        "Stair risers, goings and landings not shown",
        "Reviewers ask for stair riser and going dimensions and landings to be shown.",
        None,
        "Stair riser, going and landing dimensions are shown.",
        (r"\b(?:stairs?|risers?|goings?|landings?)\b",),
    ),
    Topic(
        "energy.rating",
        "energy",
        "Energy rating requirements not shown on the drawings",
        "Reviewers ask for the energy rating's requirements (insulation, glazing, sealing) to be "
        "shown on the drawings.",
        None,
        "The energy rating's requirements are shown on the drawings.",
        (r"\b(?:nathers|energy|star rating|insulation|basix|section j|r-?values?|thermal)\b",),
    ),
    Topic(
        "notes.glazing",
        "notes",
        "Glazing types and safety glass not noted",
        "Reviewers ask for glazing types and safety glazing to AS 1288 to be noted.",
        None,
        "Glazing types and safety glazing are noted.",
        (r"\b(?:glazing|safety glass|as ?1288|obscure)\b",),
    ),
    Topic(
        "reference.sheet-list",
        "reference",
        "Sheet list does not match the sheets issued",
        "Reviewers ask for the sheet list to name exactly the sheets issued.",
        "sheet-list-matches",
        "The sheet list names every sheet in the set, and only those.",
        (r"\b(?:sheet list|drawing (?:list|register)|drawing schedule)\b",),
    ),
)

_CATEGORY_WORDS: tuple[tuple[str, str], ...] = (
    ("waterproofing", r"\b(?:waterproof\w*|wet areas?|membranes?|showers?|as ?3740)\b"),
    (
        "structure",
        r"\b(?:lintels?|beams?|bearings?|footings?|slabs?|columns?|rafters?|joists?|"
        r"truss\w*|bracing|engineer\w*|structural|steel|piers?|tie-?downs?)\b",
    ),
    ("fire", r"\b(?:fire|smoke|bal|bushfire|frl|fire-rated)\b"),
    ("access", r"\b(?:stairs?|balustrad\w*|handrails?|ramps?|access\w*|landings?|risers?)\b"),
    ("energy", r"\b(?:energy|nathers|insulation|thermal|star rating|basix|r-?values?)\b"),
    ("schedule", r"\bschedul\w*"),
    ("reference", r"\b(?:details?|sections?|referenc\w*|callouts?)\b"),
    ("title_block", r"\b(?:title ?blocks?|revision|rev|scale|drawing number|drawn by)\b"),
    ("levels", r"\b(?:levels?|rls?|ffls?|heights?)\b"),
    ("dimension", r"\b(?:dimension\w*|dims?|widths?|lengths?|setbacks?|overall)\b"),
    ("notes", r"\b(?:notes?|specif\w*|glazing)\b"),
)


def _lower(text: str) -> str:
    return re.sub(r"\s+", " ", comment_body(text)).lower()


def topic_for(text: str) -> Topic | None:
    """Return the recurring problem a comment is about, from the title table.

    Args:
        text: The comment as written, e.g. "Revision missing from title block."

    Returns:
        The first matching `Topic` (e.g. key "title_block.revision"); None
        when no entry fits.
    """
    low = _lower(text)
    return next((t for t in TOPICS if t.matches(low)), None)


def categorise(text: str) -> str:
    """Return the category of a comment (or a finding's title) from its words.

    Args:
        text: e.g. "Tie-down details not shown." or "W3: schedule says 1200".

    Returns:
        One of `index.models.PATTERN_CATEGORIES`: the topic's category when a
        table entry fits, else the first category whose keywords appear,
        else "other".
    """
    topic = topic_for(text)
    if topic is not None:
        return topic.category
    low = _lower(text)
    return next((c for c, p in _CATEGORY_WORDS if re.search(p, low)), "other")


def topic_by_key(key: str | None) -> Topic | None:
    """Return the table entry with this key, e.g. "title_block.scale"; None if unknown."""
    return next((t for t in TOPICS if t.key == key), None) if key else None


assert all(t.category in PATTERN_CATEGORIES for t in TOPICS)
