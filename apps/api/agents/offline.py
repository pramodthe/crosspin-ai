"""Scripted coordinator used when no model is configured (contract 6.3, B6).

`detect_intent()` maps a message to one intent with regular expressions
(case-insensitive); `handle_offline()` carries it out with the same tools the
model would use (`agents.tools.execute_tool`), so allowed-action checks and
AG-UI events are identical online and offline.

Intents: review ("check this set", "review", "before I issue"), company
("check against our checklist"), in_schedule ("is W3 in the schedule", "is
this window in the schedule"), go_to ("show A-101", "show me D4"), overlay
("overlay A-101 on S-101", "overlay"), changes ("what does revision B
affect", "what changed", "draft a notice"), revision_event ("[event]
Revision uploaded ..."), measure ("measure W3", "how wide is W3"), refuse
("fix", "edit the drawing", "email", "send"), and help for anything else.

Four intents answer from the knowledge base and name their sources:
guideline ("what does our checklist say about waterproofing", "what does
our standard say about wet-area set-downs") quotes the practice's company
knowledge with `search_company_knowledge`, naming the entities the passage
mentions; past_reviews ("what does the certifier usually flag", "what do
reviewers keep raising about windows") lists the recurring problems of the
past reviews with `past_review_patterns`, quoting a comment of each as the
reviewer wrote it; seen_before ("have we seen a missing schedule row
before") looks through earlier issues and lessons with `search_knowledge`;
links ("what is linked to W3", "what depends on W3", "what does W3 affect")
follows the recorded links with `explain_links`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agents.config import get_agent_configs
from agents.tools import TurnContext, execute_tool, find_tag, schedule_rows_for
from agents.wording import make_honest
from config import get_settings
from db import session_scope
from index.models import Finding
from knowledge.past_reviews import role_of
from rules.dsl import ProjectIndex
from rules.selection import agent_rules, project_rules

_SHEET_RE = re.compile(r"\b([ASEMHPCL]{1,2})-(\d{2,4})\b|\b([AS])(\d{3})\b", re.IGNORECASE)
_TAG_RE = re.compile(r"(?<![\w-])([WDLBCF])(\d{1,3})(?![\w-])", re.IGNORECASE)
_BEFORE_ISSUE_RE = re.compile(
    r"\bbefore (?:i|we) (?:issue|send|submit)\b(?: (?:it|this|them|the set))?", re.IGNORECASE
)

# A company document, as people name one: "our checklist", "the QA standard".
_DOC = (
    r"(?:checklists?|guidelines?|standards?|manuals?|polic(?:y|ies)|procedures?"
    r"|(?:company |practice |qa )?documents?)"
)
_SAYS = r"(?:say|says|said|state|states|require|requires|mention|mentions|cover|covers|ask|asks)"
# "what does our checklist say about ...", "according to our standard, ...",
# "what is our rule for ...": a question about what the practice's documents say.
_GUIDELINE_RE = re.compile(
    rf"\b(?:do|does|did|would) (?:our|the|my|your) (?:[\w'-]+ ){{0,4}}?{_DOC}"
    rf"(?: [\w'-]+){{0,3}}? {_SAYS}\b"
    rf"|\baccording to (?:our|the|my|your) (?:[\w'-]+ ){{0,4}}?{_DOC}\b"
    r"|\bwhat (?:is|are) (?:our|the practice's) (?:rule|requirement|guideline|standard|policy)s?"
    r" (?:for|on|about)\b",
    re.IGNORECASE,
)
# "what does the certifier usually flag", "what do reviewers keep raising",
# "recurring comments from the engineer", "what did past reviews flag": a
# question about what past reviewers flag.
_REVIEWER = (
    r"(?:certifiers?|building surveyors?|surveyors?|councils?|engineers?|builders?|clients?"
    r"|consultants?|reviewers?|checkers?)"
)
_FLAG = (
    r"(?:flag(?:s|ged|ging)?|rais(?:e|es|ed|ing)|pick(?:s|ed|ing)? up|quer(?:y|ies|ied|ying)"
    r"|ask(?:s|ed|ing)? (?:for|about)|comment(?:s|ed|ing)? on|mark(?:s|ed|ing)? up"
    r"|look(?:s|ed|ing)? for|reject(?:s|ed|ing)?|come back with|coming back with)"
)
# What is left of a past-reviews question once the verb and the reviewer are gone.
_PAST_TOPIC_RE = re.compile(
    rf"^\s*(?:{_FLAG}|say|says|said|mention|mentions|show|shows)\b"
    rf"|\b(?:from|by|of)?\s*(?:the |our |a |your )?{_REVIEWER}\b",
    re.IGNORECASE,
)
_PAST_REVIEWS_RE = re.compile(
    rf"\b{_REVIEWER}(?: [\w'-]+){{0,3}}? (?:usually|often|always|normally|typically|commonly"
    rf"|mostly|keeps?|tends? to)(?: [\w'-]+){{0,2}}? {_FLAG}"
    rf"|\bwhat (?:do|does|did|would|will) (?:the |our |my |a |your )?{_REVIEWER}"
    rf"(?: [\w'-]+){{0,3}}? {_FLAG}"
    r"|\bpast (?:reviews?|markups?|review comments?)\b"
    r"|\b(?:recurring|usual|typical|frequent|common) (?:review )?(?:comments?|markups?|rfis?)\b",
    re.IGNORECASE,
)
# "have we seen ... before", "has this come up before", "similar issues".
_SEEN_BEFORE_RE = re.compile(
    r"\bhave (?:we|you|i) (?:ever |already )?"
    r"(?:seen|had|met|found|raised|flagged|come across|run into)\b"
    r"|\b(?:seen|happened|come up|came up|occurred) (?:[\w'-]+ ){0,6}?before\b"
    r"|\b(?:past|previous|earlier|similar) (?:issues?|projects?|problems?|cases?|jobs?)\b"
    r"|\blessons? learn(?:ed|t)\b",
    re.IGNORECASE,
)
# "what is linked to W3", "what depends on W3": a question about recorded links.
_LINKS_RE = re.compile(
    r"\blink(?:s|ed)?\b|\bconnected (?:to|with)\b|\brelate[sd]? to\b"
    r"|\bdepend(?:s|ent|ing)? on\b|\brel(?:y|ies) on\b",
    re.IGNORECASE,
)
_AFFECT_RE = re.compile(r"\baffect(?:s|ed)?\b", re.IGNORECASE)
# Words that make "what does ... affect" a question about a revision.
_REVISION_RE = re.compile(
    r"\brevisions?\b|\brev\b|\bchanged\b|\bnotices?\b|\bcross.?discipline\b", re.IGNORECASE
)
# Lead-ins and endings removed from a question to leave what it is about.
_TOPIC_LEAD_RE = re.compile(
    r"^(?:\s|,|:)*(?:anything|something|us|me)?\s*(?:about|on|for|regarding|concerning)?\s+",
    re.IGNORECASE,
)
_TOPIC_TAIL_RE = re.compile(
    r"\s*\b(?:before|already|in the past|previously"
    r"|(?:in|on|across|from) (?:the |our |my )?(?:other|past|previous|earlier|older)"
    r" (?:projects?|jobs?|sets?))\b\s*",
    re.IGNORECASE,
)
# Question words in front of a topic that say nothing about it ("has this").
_TOPIC_HEAD_RE = re.compile(
    r"^(?:(?:has|have|had|did|does|do|is|are|was|were|any|what|which|show|list|and|so)\b\s*)+",
    re.IGNORECASE,
)
_PRONOUNS = frozenset({"", "this", "that", "it", "these", "those", "this one", "that one", "one"})

_INTENTS: list[tuple[str, re.Pattern[str]]] = [
    ("revision_event", re.compile(r"^\s*\[event\]\s*revision uploaded", re.IGNORECASE)),
    (
        "refuse",
        re.compile(
            r"\b(?:e-?mail|send|forward|mail it|post it)\b"
            r"|\b(?:fix|repair|edit|modify|redraw|delete)\b"
            r"|\b(?:change|update|correct) (?:the|this|that|my) (?:drawing|sheet|dimension"
            r"|schedule|window|door|plan)",
            re.IGNORECASE,
        ),
    ),
    ("past_reviews", _PAST_REVIEWS_RE),
    ("guideline", _GUIDELINE_RE),
    ("seen_before", _SEEN_BEFORE_RE),
    (
        "company",
        re.compile(
            r"\b(?:checklist|company|practice (?:standards?|checklist|rules?)|our (?:standards?"
            r"|rules|list))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "review",
        re.compile(
            r"\bcheck (?:this|the|my|our|it|everything)\b|\breview\b|\bbefore (?:i|we) issue\b"
            r"|\brun (?:a |the )?(?:review|checks?)\b",
            re.IGNORECASE,
        ),
    ),
    ("links", _LINKS_RE),
    (
        "changes",
        re.compile(
            r"\bwhat (?:does|did|will) (?:revision|rev)\b|\bwhat(?: has| have)? changed\b"
            r"|\baffect(?:s|ed)?\b"
            r"|\bnotices?\b|\bcross.?discipline\b",
            re.IGNORECASE,
        ),
    ),
    ("in_schedule", re.compile(r"\bschedul(?:e|ed)\b", re.IGNORECASE)),
    (
        "measure",
        re.compile(
            r"\bmeasure\b|\bhow (?:wide|long|big)\b|\bwidth of\b|\bwhat is the width\b",
            re.IGNORECASE,
        ),
    ),
    ("overlay", re.compile(r"\boverlay\b|\bsuperimpose\b|\bstack\b", re.IGNORECASE)),
    (
        "go_to",
        re.compile(r"\b(?:show|go to|goto|open|zoom|take me to|where is|find)\b", re.IGNORECASE),
    ),
]


@dataclass
class Intent:
    """A recognised request.

    Attributes:
        name: e.g. "review", "in_schedule", "help".
        sheets: Sheet numbers named, upper case, in order, e.g. ["A-101", "S-101"].
        tags: Tags named, upper case, e.g. ["W3"].
        this: True when the message says "this" (use the canvas selection).
        topic: For "guideline", "past_reviews" and "seen_before", what the
            question is about, e.g. "the drawing date"; "" for other intents
            or when the message names nothing ("have we seen this before").
        document: For "guideline", the kind of document the question names,
            lower case, e.g. "standard" or "checklist"; "" otherwise.
    """

    name: str
    sheets: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    this: bool = False
    topic: str = ""
    document: str = ""


def _and_list(items: list[str]) -> str:
    """Join names for a sentence, e.g. ["A-101", "A-201"] -> "A-101 and A-201"."""
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def detect_intent(message: str) -> Intent:
    """Recognise what a message asks for.

    Args:
        message: The user's message, e.g. "Is W3 in the schedule?".

    Returns:
        The intent with the sheet numbers and tags it names; "help" when
        nothing matches.
    """
    text = message.strip()
    sheets = []
    for m in _SHEET_RE.finditer(text):
        prefix, digits = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        sheets.append(f"{prefix.upper()}-{digits}")
    tags = [f"{m.group(1).upper()}{m.group(2)}" for m in _TAG_RE.finditer(text)]
    this = bool(re.search(r"\bthis\b|\bselected\b", text, re.IGNORECASE))
    for name, pattern in _INTENTS:
        # "before I send it" is about issuing the set, not a request to send.
        target = _BEFORE_ISSUE_RE.sub(" ", text) if name == "refuse" else text
        match = pattern.search(target)
        if match is None:
            continue
        if name == "links" and not (tags or this):
            continue  # "links" without an element to start from is not this question
        if name == "changes" and tags and _AFFECT_RE.search(text) and not _REVISION_RE.search(text):
            name = "links"  # "what does W3 affect": about the element, not a revision
        topic = _topic(text, match) if name in ("guideline", "seen_before", "past_reviews") else ""
        if name == "past_reviews" and topic:
            # "flag on wet areas", "from the builder": keep what it is about.
            topic = _clean_topic(_PAST_TOPIC_RE.sub(" ", topic))
        named = re.search(_DOC, match.group(0), re.IGNORECASE) if name == "guideline" else None
        document = named.group(0).lower() if named else ""
        return Intent(name, sheets, tags, this, topic, document)
    return Intent("help", sheets, tags, this)


def _topic(text: str, match: re.Match[str]) -> str:
    # What a knowledge question is about: the words after its lead-in ("what
    # does our checklist say about" / "have we seen"), without "before", "in
    # past projects" or the question mark. Falls back to the words in front
    # of the lead-in; "" when the message names nothing ("has this come up").
    return _clean_topic(text[match.end() :]) or _clean_topic(text[: match.start()])


def _clean_topic(part: str) -> str:
    part = _TOPIC_TAIL_RE.sub(" ", part)
    for _ in range(2):  # "what about scales": the question word, then the lead-in
        part = _TOPIC_LEAD_RE.sub("", " " + part + " ")
        part = _TOPIC_HEAD_RE.sub("", part.strip(" \t\n?!.,:"))
    part = " ".join(part.strip(" \t\n?!.,:").split())
    return "" if part.lower() in _PRONOUNS else part


HELP_TEXT = (
    "I can help with these, on the drawings in this project:\n"
    '- "Check this set before I issue it" runs the reviewers and pins findings.\n'
    '- "Is W3 in the schedule?" answers from the element index and shows it.\n'
    '- "Show A-101" or "Show me D4" moves the canvas.\n'
    '- "Overlay A-101 on S-101" stacks two sheets on the grid.\n'
    '- "What does revision B affect?" checks structural sheets and drafts a notice.\n'
    '- "Check against our checklist" runs your company rules.\n'
    '- "How wide is W3?" shows the measurement.\n'
    '- "What does our checklist say about waterproofing?" quotes your documents.\n'
    '- "What does the certifier usually flag?" lists what past reviewers keep raising.\n'
    '- "Have we seen a missing schedule row before?" looks through earlier issues and '
    "lessons.\n"
    '- "What is linked to W3?" follows the recorded links between sheets.\n'
    "I cannot edit drawings or send messages."
)


def refusal_text(message: str) -> str:
    """Return the reply to a request the coordinator is not allowed to do (R11.7)."""
    if re.search(r"\b(?:e-?mail|send|forward|mail|post)\b", message, re.IGNORECASE):
        return (
            "I can't send emails or messages to anyone; this tool never sends anything. "
            "I can draft a notice for the consultant that you can edit, copy and send yourself: "
            'ask "What does revision B affect?" to draft one from the cross-discipline check.'
        )
    return (
        "I can't change the drawings; this tool only reviews them. "
        "I can show the problem on the canvas, pin it as a finding for the drafter, "
        "or draft a notice for the consultant to review."
    )


def _selected_tag(ctx: TurnContext, index: ProjectIndex) -> str | None:
    selection = (ctx.canvas or {}).get("selection") or {}
    for item in selection.get("elements") or []:
        if item.get("tag"):
            return str(item["tag"]).upper()
    for eid in selection.get("elementIds") or []:
        el = index.elements.get(eid)
        if el is not None and el.mark:
            return el.mark
    return None


def _load_index(ctx: TurnContext) -> ProjectIndex:
    with session_scope() as session:
        return ProjectIndex.load(session, ctx.project_id)


def _fmt_attrs(attrs: dict) -> str:
    parts = []
    for key, label in (
        ("width_mm", "width"),
        ("height_mm", "height"),
        ("opening_width_mm", "opening"),
        ("type", "type"),
    ):
        if attrs.get(key) not in (None, ""):
            unit = " mm" if key.endswith("_mm") else ""
            parts.append(f"{label} {attrs[key]}{unit}")
    return ", ".join(parts)


async def _review(ctx: TurnContext, company_only: bool = False) -> None:
    from agents.review import RateLimited, check_rate_limit

    total = ready = 0
    with session_scope() as session:
        try:
            check_rate_limit(session, ctx.visitor_id)
        except RateLimited as exc:
            limit = get_settings().run_rate_limit_per_hour
            ctx.sink.text(
                f"You have started {limit} review runs in the last hour, which is the limit. "
                f"You can start another after {exc.reset_at.strftime('%H:%M')} UTC. "
                "Issues from earlier runs are still on the canvas."
            )
            return
        if company_only:
            # The project's own company lists and the workspace's company
            # library lists that are on for this project.
            selected = project_rules(session, ctx.project_id)
            rules = agent_rules(selected, lambda rl: rl.agent_id == "company-assistant")
            total, ready = len(rules), sum(1 for r in rules if r.enabled and r.confirmed)
    configs = get_agent_configs()
    if company_only:
        if not total:
            ctx.sink.text(
                "There are no company checks in this project yet. Add your requirements or past "
                "reviews in Company knowledge, then ask again."
            )
            return
        if not ready:
            ctx.sink.text(
                f"{total} checks from your company knowledge are switched off: switch them "
                "on in Company knowledge or the project's checklist, then ask again. Checks "
                "that are off never run."
            )
            return
        agent_ids = ["company-assistant"]
    else:
        agent_ids = [a for a in ctx.included_agent_ids if a in configs] or None
    names = [configs[a].name for a in (agent_ids or []) if a in configs] or [
        c.name
        for c in configs.values()
        if c.kind == "reviewer" and "on_request" in c.triggers and c.id != "cross-discipline"
    ]
    ctx.sink.text(
        f"Starting a review with {_and_list(names)}. Issues appear on the canvas as they are found."
    )
    result = await execute_tool(ctx, "start_review", {"agent_ids": agent_ids})
    if "error" in result:
        ctx.sink.text(f"The review could not start: {result['error']}.")
        return
    outcome = ctx.last_review
    report = outcome.report
    ctx.sink.step("summary")
    if outcome.findings:
        await execute_tool(ctx, "canvas_go_to", {"finding_id": outcome.findings[0]["id"]})
    ctx.sink.text(review_summary(outcome, report))
    ctx.sink.step("summary", finished=True)


def review_summary(outcome, report: dict) -> str:  # noqa: ANN001 - ReviewOutcome
    """Return the chat summary of a finished review (always states the scope, R21.2).

    Args:
        outcome: The `ReviewOutcome`.
        report: Its run report.

    Returns:
        Two short paragraphs: how many issues and from which agents (with
        the first one named), then the scope checked and what was not
        completed or not run. The report card and the issue cards carry the
        detail, so this stays brief.
    """
    total = len(outcome.findings)
    lead = []
    if total:
        by_agent = _and_list(
            [
                f"{a['findings']} from the {a['name']}"
                for a in report.get("agents", [])
                if a["findings"]
            ]
        )
        new = outcome.new_count
        fresh = "" if new == total else f" {new} are new." if new else " None are new."
        lead.append(
            f"The review raised **{total} issue{'s' if total != 1 else ''}**: {by_agent}.{fresh}"
        )
        lead.append(f"I've moved to the first one: {outcome.findings[0]['title']}.")
    else:
        lead.append("The review raised no issues.")
    tail = [report.get("scope_statement", "")]
    if outcome.unconfirmed_rules:
        tail.append(
            f"{outcome.unconfirmed_rules} company checks are not switched on yet and were not run."
        )
    return " ".join(lead) + "\n\n" + " ".join(p for p in tail if p)


async def _in_schedule(ctx: TurnContext, intent: Intent) -> None:
    index = _load_index(ctx)
    tag = intent.tags[0] if intent.tags else _selected_tag(ctx, index)
    if not tag:
        ctx.sink.text(
            'Select a window or door on the canvas, or name it, for example "Is W3 in the '
            'schedule?".'
        )
        return
    tags = find_tag(index, tag)
    rows: list = []
    for t in tags:
        rows += [
            r for r in index.linked(t.id, "scheduled_by", "out") if r.id not in {x.id for x in rows}
        ]
    if not rows:
        rows = schedule_rows_for(index, tag)
    if tags:
        await execute_tool(ctx, "canvas_go_to", {"element_id": tags[0].id})
    if tags or rows:
        await execute_tool(
            ctx, "canvas_highlight", {"element_ids": [e.id for e in tags + rows], "label": tag}
        )
    tag_sheets = sorted({index.sheet_number(t.revision_id) for t in tags})
    kind = index.tag_kind_of(tags[0]) if tags else (index.row_kind(rows[0]) if rows else None)
    kind_word = kind or "matching"
    if tags and rows:
        row = rows[0]
        attrs = _fmt_attrs(row.attributes)
        ctx.sink.text(
            f"Yes. {tag} is tagged on {_and_list(tag_sheets)}, and has a row in the "
            f"{index.row_kind(row) or kind_word} "
            f"schedule on {index.sheet_number(row.revision_id)}"
            + (f" ({attrs})." if attrs else ".")
        )
    elif tags:
        checked = index.schedule_sheets(kind) or index.schedule_sheets(None)
        ctx.sink.text(
            f"No. {tag} is tagged on {_and_list(tag_sheets)}, but I found no row for {tag} in a "
            f"{kind_word} schedule. "
            "Schedules checked: "
            f"{', '.join(checked) if checked else 'none found in the current sheets'}."
        )
    elif rows:
        ctx.sink.text(
            f"{tag} has a row in the {index.row_kind(rows[0]) or kind_word} schedule on "
            f"{index.sheet_number(rows[0].revision_id)}, but I found no {tag} tag on any current "
            "sheet."
        )
    else:
        sheets = ", ".join(sorted(index.sheet_number(r) for r in index.sheets)) or "none ready yet"
        ctx.sink.text(f"I found no element tagged {tag} on the current sheets ({sheets}).")


async def _go_to(ctx: TurnContext, intent: Intent) -> None:
    if intent.sheets:
        res = await execute_tool(ctx, "canvas_go_to", {"sheet_number": intent.sheets[0]})
        if "error" in res:
            ctx.sink.text(f"I couldn't find sheet {intent.sheets[0]} in this project.")
        else:
            ctx.sink.text(f"Showing {intent.sheets[0]}.")
        return
    index = _load_index(ctx)
    tag = intent.tags[0] if intent.tags else _selected_tag(ctx, index)
    if not tag:
        ctx.sink.text('Which sheet or element? For example "Show A-101" or "Show me D4".')
        return
    res = await execute_tool(ctx, "canvas_go_to", {"tag": tag})
    if "error" in res:
        ctx.sink.text(f"I found no element tagged {tag} on the current sheets.")
        return
    await execute_tool(ctx, "canvas_highlight", {"tags": [tag], "label": tag})
    places = sorted(
        {
            index.sheet_number(e.revision_id)
            for e in find_tag(index, tag) + schedule_rows_for(index, tag)
        }
    )
    ctx.sink.text(f"Showing {tag} ({', '.join(places)}).")


def _plan_sheets(index: ProjectIndex, discipline: str) -> list[str]:
    scored = []
    for rev, info in index.sheets.items():
        if info.discipline != discipline:
            continue
        grids = len(index.of_type(rev, "gridline")) + len(index.of_type(rev, "grid_intersection"))
        scored.append((-grids, info.sheet_number))
    return [n for g, n in sorted(scored) if g < 0] or [n for _, n in sorted(scored)]


async def _overlay(ctx: TurnContext, intent: Intent) -> None:
    index = _load_index(ctx)
    if len(intent.sheets) >= 2:
        other, base = intent.sheets[0], intent.sheets[1]  # "overlay X on Y": Y stays put
    else:
        active = (ctx.canvas or {}).get("activeSheetNumber") or (
            intent.sheets[0] if intent.sheets else None
        )
        if not active:
            plans = _plan_sheets(index, "architectural")
            active = plans[0] if plans else None
        info = next(
            (
                i
                for i in index.sheets.values()
                if active and i.sheet_number.upper() == active.upper()
            ),
            None,
        )
        if info is None:
            ctx.sink.text('Open a sheet first, or name two, for example "Overlay A-101 on S-101".')
            return
        other_disc = "structural" if info.discipline == "architectural" else "architectural"
        candidates = _plan_sheets(index, other_disc)
        suffix = info.sheet_number.split("-")[-1]
        candidates.sort(key=lambda n: 0 if n.endswith(suffix) else 1)
        if not candidates:
            ctx.sink.text(f"There is no {other_disc} sheet to overlay on {info.sheet_number}.")
            return
        base, other = info.sheet_number, candidates[0]
    res = await execute_tool(
        ctx, "canvas_overlay", {"base_sheet_number": base, "other_sheet_number": other}
    )
    if "error" in res:
        ctx.sink.text(f"I couldn't overlay {other} on {base}: {res['error']}.")
        return
    alignment = (res.get("args") or [{}])[0].get("alignment") or {}
    if alignment.get("needs_manual_points"):
        ctx.sink.text(
            f"I couldn't find two matching grid intersections on {base} and {other}. "
            "Pick two matching points on each sheet to align them."
        )
        return
    labels = ", ".join(alignment.get("matched_labels") or []) or "the sheet position"
    mismatch = alignment.get("max_mismatch_mm")
    text = f"Overlaid {other} on {base}, aligned on {labels}."
    if mismatch is not None:
        text += f" Largest remaining mismatch between matched grid points: {mismatch:.1f} mm."
    if alignment.get("warning"):
        text += f" {alignment['warning']}."
    ctx.sink.text(text)


async def _changes(ctx: TurnContext, intent: Intent, event: bool = False) -> None:
    res = await execute_tool(ctx, "run_cross_discipline", {"sheet_numbers": intent.sheets or None})
    if "error" in res:
        ctx.sink.text(f"The cross-discipline check could not run: {res['error']}.")
        return
    cross = ctx.last_cross or {}
    if cross.get("findings"):
        await execute_tool(ctx, "canvas_go_to", {"finding_id": cross["findings"][0]["id"]})
    for notice in cross.get("notices", []):
        await execute_tool(ctx, "notice_review", {"notice_id": notice["id"]})
    # The changes card lists every change; the reply names only what was compared.
    parts = []
    changes = cross.get("changes") or []
    if changes:
        compared = _and_list(
            [
                f"{c['sheet_number']} rev {c.get('old_revision') or '?'} to "
                f"{c.get('new_revision') or '?'}"
                for c in changes
            ]
        )
        parts.append(f"I compared {compared}.")
    parts.append(cross.get("message") or res.get("message") or "")
    if cross.get("notices"):
        parts.append("Edit the notice below, then approve and copy it; you send it yourself.")
    ctx.sink.text(" ".join(p for p in parts if p))


async def _measure(ctx: TurnContext, intent: Intent) -> None:
    index = _load_index(ctx)
    tag = intent.tags[0] if intent.tags else _selected_tag(ctx, index)
    if not tag:
        ctx.sink.text('Which element? For example "How wide is W3?".')
        return
    m = await execute_tool(ctx, "measure", {"tag": tag})
    if "error" in m:
        ctx.sink.text(f"I can't measure {tag}: {m['error']}.")
        return
    if m.get("distance_mm") is None:
        ctx.sink.text(
            f"The sheet with {tag} has no scale set, so I can't measure it. Calibrate the sheet "
            "first."
        )
        return
    await execute_tool(ctx, "canvas_show_measure", {"tag": tag})
    text_value = m.get("dimension_text_mm")
    reads = f"The dimension for {tag} reads {text_value} mm; " if text_value is not None else ""
    ctx.sink.text(
        f"{reads}measured on the sheet: {m['distance_mm']:.0f} mm (dx {m['dx_mm']:.0f}, dy "
        f"{m['dy_mm']:.0f})."
    )


# ---------------------------------------------------------------------------
# Answers from the knowledge base
# ---------------------------------------------------------------------------

MAX_NAMED = 3  # sources named in one reply, so it stays two or three sentences

# How a link reads from the thing it starts at, and from the thing it points to.
_RELATION_FROM = {
    "scheduled_by": "scheduled by",
    "supports": "supports",
    "dimension_of": "dimension of",
    "references": "refers to",
    "same_position": "same grid position as",
    "evidence": "pinned on",
    "from_rule": "raised by",
    "quotes": "quotes",
    "drawn_from": "drawn from",
}
_RELATION_TO = {
    "scheduled_by": "schedules",
    "supports": "supported by",
    "dimension_of": "dimensioned by",
    "references": "referred to by",
    "same_position": "same grid position as",
    "evidence": "has",
    "from_rule": "raised",
    "quotes": "quoted by",
    "drawn_from": "behind",
}


def _quote(text: str | None, limit: int = 240) -> str:
    # Text from a document, an issue or a person, ready to sit inside "...".
    flat = " ".join((text or "").split()).replace('"', "'")
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _more(items: list[str], limit: int = MAX_NAMED) -> str:
    # "a, b and c", or "a, b, c and 2 more" when the list is long.
    shown = list(items[:limit])
    if len(items) > limit:
        shown.append(f"{len(items) - limit} more")
    return _and_list(shown)


async def _guideline(ctx: TurnContext, intent: Intent) -> None:
    topic = intent.topic or _and_list(intent.tags + intent.sheets)
    if not topic:
        ctx.sink.text(
            'What should I look up? For example "What does our checklist say about waterproofing?".'
        )
        return
    result = await execute_tool(ctx, "search_company_knowledge", {"query": topic})
    passages = result.get("passages") or []
    if intent.document and not intent.document.startswith(("document", "company", "practice")):
        # "What does our standard say": quote a standard or checklist first.
        passages.sort(key=lambda p: p.get("document_kind") not in ("standard", "requirements"))
    entities = [e for e in result.get("entities") or [] if e.get("source")]
    if "error" in result or not (passages or entities):
        ctx.sink.text(
            f'I found nothing about "{_quote(topic, 80)}" in your company knowledge. That only '
            "tells you that no stored passage mentions it in the sources this project uses; "
            "add a standard or checklist in Company knowledge to search more."
        )
        return
    parts = []
    if passages:
        first = passages[0]
        parts.append(f'"{_quote(first["source"], 120)}" says: "{_quote(first["quoted_text"])}"')
        named = [_entity_phrase(e) for e in first.get("entities") or []]
        if named:
            parts.append(f"It names {_more(named)}.")
        others = [f'"{_quote(p["source"], 120)}"' for p in passages[1:3]]
        if others:
            parts.append(f"Other passages that may bear on it: {_and_list(others)}.")
    else:
        entity = entities[0]
        source = entity["source"]
        where = f"page {source['page']}, " if source["page"] > 1 else ""
        parts.append(
            f"Your company knowledge has {_entity_phrase(entity)}, from "
            f'"{_quote(source["document"], 120)}", {where}line {source["line"]}: '
            f'"{_quote(source["quoted_text"])}"'
        )
    parts.append("These are quotes from your documents, not a check of the drawings.")
    fallback = (
        f"I found {len(passages)} passages in your company knowledge; open Company knowledge "
        "to read them."
    )
    ctx.sink.text(make_honest(" ".join(parts), fallback=fallback))


def _entity_phrase(entity: dict) -> str:
    # '"window" (element type)'.
    kind = str(entity.get("type") or "").replace("_", " ")
    return f'"{_quote(entity.get("name"), 80)}" ({kind})'


def _times(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _comment_where(example: dict) -> str:
    # 'Certifier, "3 Ridge Lane", A-501' for a past comment.
    role = str(example.get("reviewer_role") or "")
    who = role.replace("_", " ").capitalize() if role and role != "other" else ""
    who = who or f'"{_quote(example.get("reviewer"), 60)}"'
    parts = [who]
    if example.get("project_name"):
        parts.append(f'"{_quote(example["project_name"], 60)}"')
    else:
        parts.append(f'"{_quote(example.get("file"), 80)}"')
    if example.get("sheet_number"):
        parts.append(_quote(example["sheet_number"], 20))
    return ", ".join(parts)


async def _past_reviews(ctx: TurnContext, intent: Intent, message: str) -> None:
    role = role_of(message)
    subject = intent.topic
    args = {k: v for k, v in (("role", role), ("subject", subject)) if v}
    result = await execute_tool(ctx, "past_review_patterns", args)
    patterns = result.get("patterns") or []
    who = f"the {role}" if role else "past reviewers"
    about = f' about "{_quote(subject, 60)}"' if subject else ""
    if "error" in result or not patterns:
        ctx.sink.text(
            f"I found no comments from {who}{about} in the past reviews this project uses. Add "
            "past reviews (marked-up sets, review letters, RFI or comment registers) in Company "
            "knowledge so the agents can learn from them."
        )
        return
    said = []
    for p in patterns[:MAX_NAMED]:
        text = (
            f'"{_quote(p["title"], 120)}", raised {_times(p["raised"], "time")} on '
            f"{_times(p['projects'], 'project')}"
        )
        example = next(iter(p.get("examples") or []), None)
        if example:
            text += f', e.g. "{_quote(example["quoted_text"], 160)}" ({_comment_where(example)})'
        said.append(text)
    more = len(patterns) - MAX_NAMED
    tail = f"; and {_times(more, 'more problem')}" if more > 0 else ""
    flags = "flags" if role else "flag"
    parts = [
        f"In the past reviews this project uses, {who}{about} most often {flags}: "
        + "; ".join(said)
        + tail
        + ".",
        "These are comments from earlier jobs, not findings on this set.",
    ]
    fallback = (
        f"I found {_times(len(patterns), 'recurring problem')} in the past reviews; open Company "
        "knowledge, Past reviews, to read them."
    )
    ctx.sink.text(make_honest(" ".join(parts), fallback=fallback))


def _selected_issue_title(ctx: TurnContext) -> tuple[str | None, str]:
    # The issue selected on the canvas: (its id, its title); (None, "") without one.
    finding_id = ((ctx.canvas or {}).get("selection") or {}).get("findingId")
    if not finding_id:
        return None, ""
    with session_scope() as session:
        finding = session.get(Finding, finding_id)
        if finding is None or finding.project_id != ctx.project_id:
            return None, ""
        return finding.id, finding.title


def _issue_phrase(hit: dict) -> str:
    # 'Issue 3 on A-101 (open), "D4 has no schedule row"'.
    number = hit.get("issue_number")
    name = f"Issue {number}" if number else "An issue"
    title = str(hit.get("source") or "")
    prefix = f"Issue {number}: "
    title = title[len(prefix) :] if number and title.startswith(prefix) else title
    where = f' in "{_quote(hit["project"], 60)}"' if hit.get("project") else ""
    where += f" on {hit['sheet_number']}" if hit.get("sheet_number") else ""
    status = f" ({hit['status']})" if hit.get("status") else ""
    return f'{name}{where}{status}, "{_quote(title, 110)}"'


async def _seen_before(ctx: TurnContext, intent: Intent) -> None:
    selected_id, selected_title = (None, "")
    topic = intent.topic or _and_list(intent.tags + intent.sheets)
    if not topic:
        selected_id, selected_title = _selected_issue_title(ctx)
        topic = selected_title
    if not topic:
        ctx.sink.text(
            'What should I look for? Select an issue, or ask for example "Have we seen a missing '
            'schedule row before?".'
        )
        return
    result = await execute_tool(
        ctx,
        "search_knowledge",
        {"query": topic, "scope": "workspace", "kinds": ["issue", "lesson"]},
    )
    hits = [
        h
        for h in result.get("hits") or []
        if not (selected_id and h.get("finding_id") == selected_id)  # not its own precedent
    ]
    issues = [h for h in hits if h.get("kind") == "issue"]
    lessons = [h for h in hits if h.get("kind") == "lesson"]
    if "error" in result or not (issues or lessons):
        ctx.sink.text(
            f'I found no earlier issue or lesson like "{_quote(topic, 80)}" in this practice\'s '
            "projects. That only tells you that nothing like it is stored yet."
        )
        return
    parts = []
    if issues:
        named = "; ".join(_issue_phrase(h) for h in issues[:MAX_NAMED])
        extra = f" ({len(issues) - MAX_NAMED} more found)" if len(issues) > MAX_NAMED else ""
        parts.append(f"The closest earlier issues: {named}{extra}.")
        ended = next((h for h in issues[:MAX_NAMED] if h.get("outcome")), None)
        if ended is not None:
            outcome = str(ended["outcome"]).rstrip()
            outcome += "" if outcome.endswith((".", '"', "!", "?")) else "."
            parts.append(f"How issue {ended.get('issue_number')} ended: {outcome}")
    if lessons:
        titles = [f'"{_quote(h["source"], 110)}"' for h in lessons[:MAX_NAMED]]
        word = "Lesson learned" if len(titles) == 1 else "Lessons learned"
        parts.append(f"{word}: {_and_list(titles)}.")
    fallback = (
        f"I found {len(issues)} earlier issues and {len(lessons)} lessons that may be alike; "
        "open Knowledge to read them."
    )
    ctx.sink.text(make_honest(" ".join(parts), fallback=fallback))


def _link_phrase(thing: dict) -> str:
    # "L3 row on S-501 (supports W3 row on A-501)".
    label = str(thing.get("label") or "")
    step = thing.get("linked_by") or {}
    relation = str(step.get("relation") or "")
    if step.get("from_label") == label and relation in _RELATION_FROM:
        return f"{label} ({_RELATION_FROM[relation]} {step.get('to_label')})"
    if relation in _RELATION_TO:
        return f"{label} ({_RELATION_TO[relation]} {step.get('from_label')})"
    return label


async def _links(ctx: TurnContext, intent: Intent) -> None:
    selection = (ctx.canvas or {}).get("selection") or {}
    selected = next(iter(selection.get("elementIds") or []), None)
    if intent.tags:
        args, name = {"tag": intent.tags[0]}, intent.tags[0]
    elif selected:
        args, name = {"element_id": selected}, "the selected element"
    else:
        ctx.sink.text(
            'Which element? Select one on the canvas, or name it, for example "What is linked '
            'to W3?".'
        )
        return
    result = await execute_tool(ctx, "explain_links", args)
    if "error" in result:
        ctx.sink.text(f"I found no recorded links for {name}: {result['error']}.")
        return
    reached = result.get("reached") or []
    starts = list(dict.fromkeys(t["label"] for t in reached if t.get("steps_away") == 0))
    direct = list(dict.fromkeys(_link_phrase(t) for t in reached if t.get("steps_away") == 1))
    further = list(
        dict.fromkeys(_link_phrase(t) for t in reached if (t.get("steps_away") or 0) > 1)
    )
    fallback = (
        f"I found {len(direct) + len(further)} things linked to {name}; select it on the canvas "
        "to see the Linked to list."
    )
    parts = [f"I started from {_more(starts, 4)}."]
    if not direct:
        parts.append(
            "No link from there is recorded. That only tells you that none is recorded, not "
            "that nothing depends on it."
        )
    else:
        parts.append(f"Linked directly: {_more(direct, 4)}.")
    if further:
        parts.append(f"One step further: {_more(further, 4)}.")
    # Labels come from the drawings (a note's heading, say), so check the wording.
    ctx.sink.text(make_honest(" ".join(parts), fallback=fallback))


async def handle_offline(ctx: TurnContext, message: str) -> None:
    """Answer one message with the scripted intent router (contract 6.3).

    Args:
        ctx: The turn context.
        message: The latest user message.
    """
    intent = detect_intent(message)
    if intent.name == "refuse":
        ctx.sink.text(refusal_text(message))
    elif intent.name == "review":
        await _review(ctx)
    elif intent.name == "company":
        await _review(ctx, company_only=True)
    elif intent.name == "in_schedule":
        await _in_schedule(ctx, intent)
    elif intent.name == "go_to":
        await _go_to(ctx, intent)
    elif intent.name == "overlay":
        await _overlay(ctx, intent)
    elif intent.name in ("changes", "revision_event"):
        await _changes(ctx, intent, event=intent.name == "revision_event")
    elif intent.name == "measure":
        await _measure(ctx, intent)
    elif intent.name == "guideline":
        await _guideline(ctx, intent)
    elif intent.name == "past_reviews":
        await _past_reviews(ctx, intent, message)
    elif intent.name == "seen_before":
        await _seen_before(ctx, intent)
    elif intent.name == "links":
        await _links(ctx, intent)
    else:
        ctx.sink.text(HELP_TEXT)
