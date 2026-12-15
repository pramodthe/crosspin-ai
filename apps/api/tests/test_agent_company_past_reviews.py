"""Past reviews as the agents use them: "raised before", pattern checks, the new tool.

The past reviews are the made-up pair of `tests/agent_company_support.past_reviews`
(a certifier's markups on "3 Ridge Lane", a builder's RFI register on "14
Banksia Ct"), on the mini set, whose planted problems they overlap.
"""

import asyncio

import pytest
from sqlmodel import Session

from agents.config import get_agent, get_agent_configs
from agents.events import EventSink, event_dict
from agents.offline import detect_intent, handle_offline
from agents.review import describe_tool_call, run_review
from agents.tools import TOOLS, TurnContext, execute_tool
from agents.wording import check_wording
from index.models import Finding, Project
from knowledge.company_context import search_company
from knowledge.past_reviews import (
    PastReviews,
    element_targets,
    finding_categories,
    plan_signature,
    target_kind,
)
from knowledge.search import search
from rules.selection import project_rules
from tests import g_support
from tests.agent_company_support import (
    COMMENTS,
    ensure_workspace,
    index_comments,
    past_reviews,
    switch,
)
from tests.g_support import Builder, mini_set

engine = g_support.engine  # the shared temp-database fixture

CITATION_KEYS = {
    "source_kind",
    "comment_id",
    "document_id",
    "file_name",
    "page",
    "sheet_number",
    "project_name",
    "reviewer",
    "reviewer_role",
    "text",
    "pattern_id",
    "pattern_title",
    "label",
}


@pytest.fixture
def practice(engine) -> dict:
    # w1: the mini set (p1), a sibling project (p2), the two past reviews in
    # the library. w2: a stranger (p3) with its own copy of the same reviews.
    with Session(engine) as s:
        ids = mini_set(s)
        ensure_workspace(s, "w1")
        ensure_workspace(s, "w2")
        p1 = s.get(Project, ids["project_id"])
        p1.workspace_id = "w1"
        p2 = Builder(s, "Sibling", seed=False).project
        p2.workspace_id = "w1"
        p3 = Builder(s, "Stranger", seed=False).project
        p3.workspace_id = "w2"
        s.add_all([p1, p2, p3])
        s.flush()
        out = {"p1": p1.id, "p2": p2.id, "p3": p3.id, "ids": ids}
        out["w1"] = past_reviews(s, "w1")
        out["w2"] = past_reviews(s, "w2")
        s.commit()
    return out


def _comments(finding: dict) -> list[dict]:
    return [c for c in finding["company_citations"] if c.get("source_kind") == "review_comment"]


def _by_title(findings: list[dict], start: str, author: str = "architecture") -> dict:
    return next(f for f in findings if f["title"].startswith(start) and f["author_id"] == author)


def _texts(finding: dict) -> list[str]:
    return [c["text"] for c in _comments(finding)]


def _events(sink: EventSink, name: str) -> list[dict]:
    out = []
    for event in sink.history:
        data = event_dict(event)
        if data.get("name") == name:
            out.append(data["value"])
    return out


# ---------------------------------------------------------------------------
# What an issue and a comment are about
# ---------------------------------------------------------------------------


def test_issues_and_comments_are_matched_by_check_category_and_target():
    tags = {"op": "every_has_link", "select": {"type": "tag"}, "link": "scheduled_by"}
    assert finding_categories(plan=tags) == ["schedule"]
    assert finding_categories(rule_key="cross-discipline.mismatch", kind="mismatch") == [
        "structure"
    ]
    assert finding_categories(text="Wet areas carry a waterproofing note.")[0] == "waterproofing"
    assert finding_categories(plan={"op": "field_present", "fields": ["revision"]}) == [
        "title_block"
    ]
    assert finding_categories() == []
    revision = plan_signature({"op": "field_present", "fields": ["revision"]})
    assert revision != plan_signature({"op": "field_present", "fields": ["scale"]})
    assert plan_signature(tags) == plan_signature({**tags, "select": {"tag_kind": ["door"]}})
    assert [target_kind(t) for t in ("W5", "4/A-302", "A-501", "2400", "BATHROOM 2", None)] == [
        "tag",
        "reference",
        "title_block",
        "dimension",
        "note",
        None,
    ]
    assert element_targets(["schedule_row", "dimension", "gridline"]) == {"tag", "dimension"}


# ---------------------------------------------------------------------------
# "Raised before" on every agent's issues
# ---------------------------------------------------------------------------


async def test_an_offline_review_cites_past_comments_on_the_issues_they_raised_before(
    engine, practice
):
    sink = EventSink(record=True)
    outcome = await run_review(practice["p1"], ["architecture"], None, sink)
    w1 = practice["w1"]

    # The same check as the problem's own: the comments of that problem, at
    # most two, the one most like the issue first, then another reviewer.
    w6 = _by_title(outcome.findings, "W6 has no schedule row")
    assert _texts(w6) == [
        "W9 not shown in window schedule. Provide schedule entry.",
        "D7 missing from door schedule. Add to schedule.",
    ]
    first = _comments(w6)[0]
    assert set(first) == CITATION_KEYS
    assert first["comment_id"] == w1["comments"][first["text"]]
    assert (first["document_id"], first["file_name"]) == (
        w1["certifier"],
        "certifier-review-3-ridge-lane.pdf",
    )
    assert (first["page"], first["sheet_number"], first["project_name"]) == (
        1,
        "A-502",
        "3 Ridge Lane",
    )
    assert (first["reviewer"], first["reviewer_role"]) == (
        "Sample Building Surveying (made-up)",
        "certifier",
    )
    assert first["pattern_id"] == w1["patterns"]["tags"]
    assert first["pattern_title"] == "Window and door tags missing from the schedule"
    assert {c["reviewer_role"] for c in _comments(w6)} == {"certifier", "builder"}
    d4 = _by_title(outcome.findings, "D4 has no schedule row")
    assert _texts(d4)[0] == "D7 missing from door schedule. Add to schedule."

    # Cited on the issue (shown as "Raised before"), not repeated in the body.
    assert any(c["text"].startswith("W9 not shown in window schedule.") for c in _comments(w6))
    assert "Raised before" not in w6["body"]
    assert check_wording(w6["body"]) == [] and "unconfirmed" not in w6["body"]

    # The same check as a problem's: the revision, not the scale.
    revision = _by_title(outcome.findings, "A-201 title block has no revision")
    assert _texts(revision) == ["Revision missing from title block."]
    scale = _by_title(outcome.findings, "S-101 title block has no scale")
    assert _comments(scale) == [] and "Raised before" not in scale["body"]
    # The category and the target: a reference to a missing sheet.
    reference = _by_title(outcome.findings, "Reference 5/A-301 points to a missing sheet")
    assert _texts(reference) == ["Detail 4/A-302 referenced but sheet not provided."]
    # A width that disagrees with the schedule is another check: nothing to cite.
    width = _by_title(outcome.findings, "W2: schedule says")
    assert _comments(width) == []
    for f in outcome.findings:
        assert len(_comments(f)) <= 2

    # Announced with the issue, as "review_comment" hits.
    events = [c for c in _events(sink, "knowledge.cited") if c.get("finding_id") == w6["id"]]
    assert len(events) == 1
    hits = [h for h in events[0]["hits"] if h["source_kind"] == "review_comment"]
    assert [h["source_id"] for h in hits] == [c["comment_id"] for c in _comments(w6)]
    assert hits[0]["title"] == "Certifier, 3 Ridge Lane, A-502 (raised before)"
    assert hits[0]["meta"]["reviewer_role"] == "certifier" and hits[0]["sheet_number"] is None
    with Session(engine) as s:
        stored = s.get(Finding, w6["id"])
        assert stored.evidence[0]["citations"] == w6["company_citations"]


async def test_switched_off_past_reviews_are_never_cited(engine, practice):
    p1, w1 = practice["p1"], practice["w1"]
    with Session(engine) as s:
        switch(s, p1, w1["certifier"], enabled=False)
        s.commit()
    outcome = await run_review(p1, ["architecture"])
    w6 = _by_title(outcome.findings, "W6 has no schedule row")
    assert _texts(w6) == ["D7 missing from door schedule. Add to schedule."]
    assert all(c["document_id"] == w1["builder"] for f in outcome.findings for c in _comments(f))
    assert "3 Ridge Lane" not in w6["body"]
    # The sibling still uses both.
    with Session(engine) as s:
        assert len(PastReviews(s, practice["p2"]).comments) == len(COMMENTS)

    with Session(engine) as s:
        switch(s, p1, w1["builder"], enabled=False)
        s.commit()
    again = await run_review(p1, ["architecture"])
    assert all(_comments(f) == [] for f in again.findings)
    assert all("Raised before" not in f["body"] for f in again.findings)


def test_another_workspace_and_another_projects_uploads_are_never_seen(engine, practice):
    with Session(engine) as s:
        mine = PastReviews(s, practice["p1"])
        docs = {practice["w1"]["certifier"], practice["w1"]["builder"]}
        assert {c.document_id for c in mine.comments.values()} == docs
        assert set(mine.patterns) == set(practice["w1"]["patterns"].values())
        theirs = PastReviews(s, practice["p3"])
        assert set(theirs.patterns) == set(practice["w2"]["patterns"].values())
        # A past review uploaded to the sibling only stays the sibling's.
        own = past_reviews(s, "w1", project_id=practice["p2"])
        s.commit()
        assert {c.document_id for c in PastReviews(s, practice["p1"]).comments.values()} == docs
        sibling = PastReviews(s, practice["p2"])
        assert {own["certifier"], own["builder"]} <= {
            c.document_id for c in sibling.comments.values()
        }
        # A project in no workspace has none.
        lonely = Builder(s, "Lonely", seed=False).project
        s.commit()
        assert not PastReviews(s, lonely.id)


# ---------------------------------------------------------------------------
# Checks suggested by past reviews run in the Company assistant's review
# ---------------------------------------------------------------------------


def test_a_pattern_check_is_in_use_while_one_of_its_past_reviews_is_on(engine, practice):
    p1, w1 = practice["p1"], practice["w1"]
    rules = w1["rules"]
    with Session(engine) as s:
        selected = project_rules(s, p1)
        keys = {r.key for r in selected.rules}
        assert {"review-patterns.tags", "review-patterns.revision"} <= keys
        assert "review-patterns.waterproofing" in keys  # listed, but switched off
        assert selected.patterns[rules["tags"]]["id"] == w1["patterns"]["tags"]
        assert selected.patterns[rules["tags"]]["documents"] == sorted(
            [w1["certifier"], w1["builder"]]
        )
        # The tags problem was raised in both files; the revision only by the certifier.
        switch(s, p1, w1["certifier"], enabled=False)
        s.commit()
        selected = project_rules(s, p1)
        keys = {r.key for r in selected.rules}
        assert "review-patterns.tags" in keys and "review-patterns.revision" not in keys
        greyed = project_rules(s, p1, include_switched_off=True)
        assert "review-patterns.revision" in {r.key for r in greyed.rules}
        switch(s, p1, w1["builder"], enabled=False)
        s.commit()
        selected = project_rules(s, p1)
        assert not {r.key for r in selected.rules} & {"review-patterns.tags"}
        assert w1["list"] not in {rl.id for rl in selected.lists}
        # The sibling is untouched; another workspace never sees w1's checks.
        assert "review-patterns.tags" in {r.key for r in project_rules(s, practice["p2"]).rules}
        theirs = project_rules(s, practice["p3"])
        assert not {r.id for r in theirs.rules} & set(rules.values())


async def test_pattern_checks_run_in_the_company_assistants_review(engine, practice):
    p1, w1 = practice["p1"], practice["w1"]
    outcome = await run_review(p1, ["company-assistant"])
    plan = outcome.report.get("plan") or {}
    rules = {r["rule_key"]: r for r in outcome.report["rules"]}
    assert rules["review-patterns.tags"]["scope"] == "company"
    assert rules["review-patterns.tags"]["pattern_id"] == w1["patterns"]["tags"]
    assert rules["review-patterns.revision"]["pattern_id"] == w1["patterns"]["revision"]
    assert plan.get("pattern_rules", 2) >= 2
    with Session(engine) as s:
        found = [s.get(Finding, f["id"]) for f in outcome.findings]
    keys = {f.rule_key for f in found}
    assert {"review-patterns.tags", "review-patterns.revision"} <= keys
    w6 = _by_title(outcome.findings, "W6 has no schedule row", "company-assistant")
    # Worded like the built-in check, citing its comments on the issue.
    assert not w6["title"].startswith("Check ")
    assert "Past reviews flag this" not in w6["body"]
    assert w6["source_document_id"] is None and w6["source_quote"] is None
    assert {c["pattern_id"] for c in _comments(w6)} == {w1["patterns"]["tags"]}
    assert check_wording(w6["body"]) == []
    # The judged check stays off until a person turns it on.
    assert {"rule_key": "review-patterns.waterproofing", "reason": "disabled"} in (
        outcome.report.get("not_run") or plan.get("not_run") or []
    )

    with Session(engine) as s:
        switch(s, p1, w1["certifier"], enabled=False)
        switch(s, p1, w1["builder"], enabled=False)
        s.commit()
    again = await run_review(p1, ["company-assistant"])
    assert again.findings == []
    assert not [r for r in again.report["rules"] if r["rule_key"].startswith("review-patterns.")]


# ---------------------------------------------------------------------------
# The tools
# ---------------------------------------------------------------------------


def _ctx(project_id: str, agent: str = "coordinator", review=None) -> TurnContext:
    return TurnContext(
        project_id=project_id, sink=EventSink(record=True), agent=get_agent(agent), review=review
    )


def test_past_review_patterns_is_read_only_and_given_to_all_four_agents():
    spec = TOOLS["past_review_patterns"]
    assert spec.kind == "server" and spec.writes == frozenset()
    assert set(spec.parameters["properties"]) == {"subject", "role"}
    assert spec.parameters["required"] == []
    for cfg in get_agent_configs().values():
        assert "past_review_patterns" in cfg.actions.server, cfg.id
    for name in ("search_company_knowledge", "company_context", "raise_issue"):
        assert "unconfirmed" not in TOOLS[name].description


async def test_past_review_patterns_lists_what_reviewers_flag_with_examples(engine, practice):
    ctx = _ctx(practice["p1"])
    result = await execute_tool(ctx, "past_review_patterns", {})
    assert result["count"] == result["patterns_in_all"] == 4
    first = result["patterns"][0]
    assert first["title"] == "Window and door tags missing from the schedule"
    assert (first["raised"], first["projects"], first["category"]) == (3, 2, "schedule")
    assert first["reviewer_roles"] == ["certifier", "builder"]
    assert first["check"] == {"rule_key": "review-patterns.tags", "kind": "lookup", "enabled": True}
    assert 1 <= len(first["examples"]) <= 3
    example = first["examples"][0]
    assert set(example) == {
        "comment_id",
        "quoted_text",
        "reviewer",
        "reviewer_role",
        "file",
        "page",
        "sheet_number",
        "project_name",
    }
    # Different reviewers first in the examples.
    assert {e["reviewer_role"] for e in first["examples"][:2]} == {"certifier", "builder"}
    assert "never copy" in result["note"] and "unconfirmed" not in str(result)
    cited = _events(ctx.sink, "knowledge.cited")
    assert len(cited) == 1 and cited[0]["hits"]
    assert {h["source_kind"] for h in cited[0]["hits"]} == {"review_comment"}

    # By role and by subject; a tag counts as its element type.
    builder = await execute_tool(ctx, "past_review_patterns", {"role": "the builder"})
    assert builder["role"] == "builder"
    assert {p["title"] for p in builder["patterns"]} == {
        "Window and door tags missing from the schedule",
        "Waterproofing note missing for wet areas",
    }
    assert all(e["reviewer_role"] == "builder" for p in builder["patterns"] for e in p["examples"])
    surveyor = await execute_tool(ctx, "past_review_patterns", {"role": "building surveyor"})
    assert surveyor["count"] == 4
    wet = await execute_tool(ctx, "past_review_patterns", {"subject": "wet areas"})
    assert [p["title"] for p in wet["patterns"]] == ["Waterproofing note missing for wet areas"]
    tag = await execute_tool(ctx, "past_review_patterns", {"subject": "W6"})
    assert tag["patterns"][0]["title"] == "Window and door tags missing from the schedule"
    nothing = await execute_tool(ctx, "past_review_patterns", {"subject": "zebra crossing"})
    assert nothing["count"] == 0 and nothing["patterns"] == []
    bad = await execute_tool(ctx, "past_review_patterns", {"role": "plumber"})
    assert "error" in bad and "role must be one of" in bad["error"]

    # Switched off: nothing from it; another workspace's project sees its own only.
    with Session(engine) as s:
        switch(s, practice["p1"], practice["w1"]["certifier"], enabled=False)
        s.commit()
    left = await execute_tool(ctx, "past_review_patterns", {})
    assert {e["file"] for p in left["patterns"] for e in p["examples"]} == {
        "builder-rfi-register.csv"
    }
    stranger = await execute_tool(_ctx(practice["p3"]), "past_review_patterns", {})
    ids = {e["comment_id"] for p in stranger["patterns"] for e in p["examples"]}
    assert ids and not ids & set(practice["w1"]["comments"].values())


async def test_a_reviewer_reads_past_reviews_on_its_work_card(practice):
    class Steps:
        def __init__(self):
            self.done = []

        def tool_started(self, name, args):
            return name

        def tool_finished(self, step, name, args, result):
            self.done.append(describe_tool_call(name, args, result))

    steps = Steps()
    ctx = _ctx(practice["p1"], agent="company-assistant", review=steps)
    await execute_tool(ctx, "past_review_patterns", {"role": "certifier"})
    assert _events(ctx.sink, "knowledge.cited") == []
    label, detail = steps.done[0]
    assert label == "Read what past reviewers keep flagging (certifier): 4 recurring problems"
    assert detail.startswith("Window and door tags missing from the schedule")


async def test_company_context_and_search_include_what_past_reviews_raised(engine, practice):
    p1 = practice["p1"]
    ctx = _ctx(p1)
    about = await execute_tool(ctx, "company_context", {"subject": "W6"})
    raised = about["raised_before"]
    assert raised and raised[0]["title"] == "Window and door tags missing from the schedule"
    assert len(raised[0]["examples"]) <= 2 and "same voice" in about["note"]
    hits = _events(ctx.sink, "knowledge.cited")[0]["hits"]
    assert "review_comment" in {h["source_kind"] for h in hits}

    # Without indexed chunks the comments are found by their words.
    found = await execute_tool(ctx, "search_company_knowledge", {"query": "wet area waterproofing"})
    texts = [c["quoted_text"] for c in found["past_comments"]]
    assert "Wet area waterproofing not noted. Add note." in texts
    comment = found["past_comments"][0]
    assert comment["problem"] == "Waterproofing note missing for wet areas"
    assert {"reviewer", "reviewer_role", "file", "page", "sheet_number"} <= set(comment)
    assert found["count"] >= len(found["past_comments"])

    # Indexed as "review_comment" chunks, the knowledge search finds them in scope only.
    with Session(engine) as s:
        index_comments(s, "w1")
        index_comments(s, "w2")
        s.commit()
        hits = search(s, "waterproofing wet areas", project_id=p1, kinds=["review_comment"])
        own = set(practice["w1"]["comments"].values())
        assert hits["hits"] and {h["source_id"] for h in hits["hits"]} <= own
        answer = search_company(s, p1, "waterproofing note wet areas")
        assert {c["comment_id"] for c in answer["result"]["past_comments"]} <= own
        assert any(h["source_kind"] == "review_comment" for h in answer["cited"])
        switch(s, p1, practice["w1"]["certifier"], enabled=False)
        switch(s, p1, practice["w1"]["builder"], enabled=False)
        s.commit()
        for options in ({}, {"mode": "keyword"}, {"mode": "semantic"}):
            gone = search(s, "waterproofing wet areas", project_id=p1, **options)
            assert not [h for h in gone["hits"] if h["source_kind"] == "review_comment"]
        assert (
            search_company(s, p1, "waterproofing note wet areas")["result"]["past_comments"] == []
        )
        sibling = search(s, "waterproofing wet areas", project_id=practice["p2"])
        assert [h for h in sibling["hits"] if h["source_kind"] == "review_comment"]


# ---------------------------------------------------------------------------
# The Coordinator, offline
# ---------------------------------------------------------------------------


def test_the_router_knows_a_question_about_what_reviewers_flag():
    asks = {
        "What does the certifier usually flag?": ("past_reviews", ""),
        "What do reviewers keep raising about windows?": ("past_reviews", "windows"),
        "What do our past reviews say about lintels?": ("past_reviews", "lintels"),
        "What does our standard say about wet area set-downs?": ("guideline", "wet area set-downs"),
        "Check this set before I issue it": ("review", ""),
        "Have we seen a missing schedule row before?": ("seen_before", "a missing schedule row"),
    }
    for message, (name, topic) in asks.items():
        intent = detect_intent(message)
        assert (intent.name, intent.topic) == (name, topic), message


async def test_the_scripted_coordinator_answers_what_the_certifier_usually_flags(engine, practice):
    sink = EventSink(record=True)
    ctx = TurnContext(project_id=practice["p1"], sink=sink, agent=get_agent("coordinator"))
    await handle_offline(ctx, "What does the certifier usually flag?")
    events = [event_dict(e) for e in sink.history]
    calls = [e for e in events if e["type"] == "TOOL_CALL_START"]
    assert [c["toolCallName"] for c in calls] == ["past_review_patterns"]
    text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert text.startswith("In the past reviews this project uses, the certifier most often flags:")
    assert '"Window and door tags missing from the schedule", raised 2 times on 1 project' in text
    assert '"W9 not shown in window schedule. Provide schedule entry." (Certifier, ' in text
    assert "not findings on this set" in text and check_wording(text) == []
    assert _events(sink, "knowledge.cited")

    with Session(engine) as s:
        for key in ("certifier", "builder"):
            switch(s, practice["p1"], practice["w1"][key], enabled=False)
        s.commit()
    sink = EventSink(record=True)
    ctx = TurnContext(project_id=practice["p1"], sink=sink, agent=get_agent("coordinator"))
    await handle_offline(ctx, "What does the certifier usually flag?")
    text = "".join(
        event_dict(e)["delta"]
        for e in sink.history
        if event_dict(e)["type"] == "TEXT_MESSAGE_CONTENT"
    )
    assert text.startswith("I found no comments from the certifier in the past reviews")


# ---------------------------------------------------------------------------
# No "unconfirmed" anywhere the agents read or write
# ---------------------------------------------------------------------------


def test_no_agent_is_told_to_say_unconfirmed():
    for cfg in get_agent_configs().values():
        assert "unconfirmed" not in cfg.instructions.lower(), cfg.id
    for spec in TOOLS.values():
        assert "unconfirmed" not in spec.description.lower(), spec.name
    company = get_agent("company-assistant").instructions
    assert "same voice" in company and "never copy the old job" in company


def test_copied_details_names_an_old_jobs_project_tags_and_sheets(engine, practice):
    with Session(engine) as s:
        past = PastReviews(s, practice["p1"])
    current = {"W6", "A-101", "A-201", "A-501", "W5"}
    assert past.copied_details("W9 not shown in window schedule (3 Ridge Lane).", current) == [
        "3 Ridge Lane",
        "W9",
    ]
    assert past.copied_details("W6 not shown in window schedule. Provide entry.", current) == []
    assert past.copied_details("Detail 4/A-302 referenced but not provided.", current) == ["A-302"]
    # W5 is on this set too, so naming it copies nothing.
    assert past.copied_details("W5 is scheduled but not tagged.", current) == []


def test_offline_answers_quote_without_unconfirmed(engine, practice):
    # The guideline answer of part 1 named proposed entities "unconfirmed"; no longer.
    sink = EventSink(record=True)
    ctx = TurnContext(project_id=practice["p1"], sink=sink, agent=get_agent("coordinator"))
    asyncio.run(handle_offline(ctx, "What do reviewers keep raising about wet areas?"))
    text = "".join(
        event_dict(e)["delta"]
        for e in sink.history
        if event_dict(e)["type"] == "TEXT_MESSAGE_CONTENT"
    )
    assert "Waterproofing note missing for wet areas" in text and "unconfirmed" not in text
