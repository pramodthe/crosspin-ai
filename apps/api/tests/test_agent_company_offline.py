"""Without a model: a review cites the demo company pack, and the chat quotes it.

The pack (`apps/api/demo/company/`) is processed offline, as a guest's is:
its requirements give clauses and checks, its past reviews give comments
grouped into recurring problems. On the mini set, whose planted problems the
past reviews overlap, most issues show "raised before" comments.
"""

import pytest
from sqlmodel import Session, select

from agents.config import get_agent
from agents.events import EventSink, event_dict
from agents.offline import handle_offline
from agents.review import run_review
from agents.tools import TurnContext
from agents.wording import check_wording
from index.models import CompanyEntity, EntityMention, Finding, Project, ReviewPattern
from tests import g_support
from tests.agent_company_support import demo_pack, ensure_workspace, entity, set_status, switch
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture

PAST_REVIEWS = (
    "certifier-review-3-ridge-lane.pdf",
    "engineer-markup-3-ridge-lane.pdf",
    "certifier-rfi-letter-14-banksia-ct.pdf",
    "rfi-register-past-jobs.xlsx",
)
REQUIREMENTS = ("certifier-documentation-requirements.pdf", "office-qa-checklist.md")


@pytest.fixture
def demo(engine) -> dict:
    # The mini set in a workspace whose library is the demo company pack,
    # processed without a model, as the guest gets it.
    with Session(engine) as s:
        ids = mini_set(s)
        ensure_workspace(s, "w1")
        project = s.get(Project, ids["project_id"])
        project.workspace_id = "w1"
        s.add(project)
        docs = demo_pack(s, "w1")
        s.commit()
    return {"project_id": ids["project_id"], "docs": docs, "ids": ids}


def _events(sink: EventSink, name: str) -> list[dict]:
    out = []
    for event in sink.history:
        data = event_dict(event)
        if data.get("name") == name:
            out.append(data["value"])
    return out


def _by_title(findings: list[dict], start: str) -> dict:
    return next(f for f in findings if f["title"].startswith(start))


def _comments(finding: dict) -> list[dict]:
    return [c for c in finding["company_citations"] if c.get("source_kind") == "review_comment"]


def _entities(finding: dict) -> list[dict]:
    return [c for c in finding["company_citations"] if c.get("source_kind") != "review_comment"]


def _text(sink: EventSink) -> str:
    return "".join(
        event_dict(e)["delta"]
        for e in sink.history
        if event_dict(e)["type"] == "TEXT_MESSAGE_CONTENT"
    )


async def test_an_offline_review_cites_requirements_and_past_comments(engine, demo):
    sink = EventSink(record=True)
    outcome = await run_review(demo["project_id"], ["architecture"], None, sink)
    past_docs = {demo["docs"][name] for name in PAST_REVIEWS}

    # Most issues show what past reviewers raised; the demo's are all planted to.
    raised = [f for f in outcome.findings if _comments(f)]
    assert len(raised) >= len(outcome.findings) - 1 and len(raised) >= 6
    for f in outcome.findings:
        assert len(_comments(f)) <= 2 and len(f["company_citations"]) <= 5
        assert all(c["document_id"] in past_docs for c in _comments(f))
        assert "unconfirmed" not in f["body"] and check_wording(f["body"]) == []

    w6 = _by_title(outcome.findings, "W6 has no schedule row")
    clause = _entities(w6)[0]
    assert clause["quote"] == "1. Every window tag shall appear in the window schedule."
    assert (clause["document"], clause["page"]) == ("office-qa-checklist.md", 1)
    assert clause["document_id"] == demo["docs"]["office-qa-checklist.md"]
    comments = _comments(w6)
    assert len(comments) == 2
    assert {c["pattern_title"] for c in comments} == {
        "Window and door tags missing from the schedule"
    }
    # Two different reviewers, the window comment first, as the reviewers wrote them.
    assert comments[0]["text"].startswith("W5 not shown in window schedule.")
    assert "Reply from" not in comments[0]["text"]
    assert len({c["reviewer"] for c in comments}) == 2
    assert all(c["file_name"] in PAST_REVIEWS and c["sheet_number"] for c in comments)
    # Cited on the issue, shown in their own sections; the body stays the finding.
    assert any(c.get("document") == "office-qa-checklist.md" for c in _entities(w6))
    assert "Company knowledge" not in w6["body"] and "Raised before" not in w6["body"]

    # The same checks as the past reviews' problems: revision, scale, references.
    revision = _by_title(outcome.findings, "A-201 title block has no revision")
    assert all("revision" in c["text"].lower() for c in _comments(revision))
    scale = _by_title(outcome.findings, "S-101 title block has no scale")
    assert _comments(scale) and all("scale" in c["text"].lower() for c in _comments(scale))
    reference = _by_title(outcome.findings, "Reference 5/A-301 points to a missing sheet")
    assert _comments(reference)[0]["text"].startswith("Detail 4/A-302 referenced")

    # FindingOut carries them apart from the evidence; the stored evidence keeps them.
    assert all("citations" not in e for e in w6["evidence"])
    with Session(engine) as s:
        stored = s.get(Finding, w6["id"])
        assert stored.evidence[0]["citations"] == w6["company_citations"]
    # Announced in the chat with the issue's id.
    events = [c for c in _events(sink, "knowledge.cited") if c["finding_id"] == w6["id"]]
    assert len(events) == 1 and events[0]["agent_id"] == "architecture"
    assert {h["source_kind"] for h in events[0]["hits"]} == {"company_entity", "review_comment"}
    created = [f for f in _events(sink, "finding.created") if f["id"] == w6["id"]]
    assert created and created[0]["company_citations"] == w6["company_citations"]


async def test_switching_the_past_reviews_off_drops_the_raised_before_comments(engine, demo):
    pid = demo["project_id"]
    with Session(engine) as s:
        for name in PAST_REVIEWS:
            switch(s, pid, demo["docs"][name], enabled=False)
        s.commit()
    outcome = await run_review(pid, ["architecture"])
    assert all(_comments(f) == [] for f in outcome.findings)
    assert all("Raised before" not in f["body"] for f in outcome.findings)
    w6 = _by_title(outcome.findings, "W6 has no schedule row")
    assert _entities(w6) and "Company knowledge" not in w6["body"]

    with Session(engine) as s:
        for doc in demo["docs"].values():
            switch(s, pid, doc, enabled=False)
        s.commit()
    again = await run_review(pid, ["architecture"])
    assert all(f["company_citations"] == [] for f in again.findings)
    assert all("Company knowledge" not in f["body"] for f in again.findings)


async def test_the_company_assistant_runs_the_checks_past_reviews_suggest(engine, demo):
    pid = demo["project_id"]
    outcome = await run_review(pid, ["company-assistant"])
    pattern_rules = [r for r in outcome.report["rules"] if r.get("pattern_id")]
    assert {r["rule_key"] for r in pattern_rules} >= {
        "review-patterns.tag-has-schedule-row",
        "review-patterns.title-revision",
    }
    w6 = next(
        f
        for f in outcome.findings
        if f["rule_key"] == "review-patterns.tag-has-schedule-row" and "W6" in f["title"]
    )
    assert "Past reviews flag this" not in w6["body"] and len(_comments(w6)) == 2
    with Session(engine) as s:
        mine = s.exec(select(ReviewPattern.id).where(ReviewPattern.rule_id == w6["rule_id"])).all()
    # Its own problem's comments: the same rule.
    assert {c["pattern_id"] for c in _comments(w6)} <= set(mine)
    # Judged problem checks stay off until a person switches them on.
    off = {n["rule_key"] for n in outcome.report["not_run"] if n["reason"] == "disabled"}
    assert any(k.startswith("review-patterns.p-") for k in off)

    with Session(engine) as s:
        for name in PAST_REVIEWS:
            switch(s, pid, demo["docs"][name], enabled=False)
        s.commit()
    again = await run_review(pid, ["company-assistant"])
    assert not [r for r in again.report["rules"] if r.get("pattern_id")]


async def test_proposals_are_cited_like_the_rest_and_rejected_ones_never(engine, demo):
    from knowledge.company_context import FindingCitations

    pid = demo["project_id"]
    with Session(engine) as s:
        # A model's proposal (origin "ai") is cited without anyone confirming it.
        doc = demo["docs"]["office-qa-checklist.md"]
        guess = CompanyEntity(
            workspace_id="w1",
            type="requirement",
            name="Skylight flashings are detailed",
            key="skylight flashings are detailed",
            status="proposed",
            origin="ai",
            mention_count=1,
        )
        s.add(guess)
        s.flush()
        s.add(
            EntityMention(
                entity_id=guess.id,
                document_id=doc,
                page=1,
                line=9,
                quote="2. Every door tag must have a matching row in the door schedule.",
            )
        )
        clause = entity(s, "w1", "clause", "Office QA checklist QA-04 (made-up), clause 2")
        set_status(s, clause, "rejected")
        s.commit()
        cited = FindingCitations(s, pid)
        assert [c["entity_id"] for c in cited.for_kinds({"skylight"})] == [guess.id]
        assert clause.id not in {c["entity_id"] for c in cited.for_kinds({"door"})}
        clause_id = clause.id
    outcome = await run_review(pid, ["architecture"])
    d4 = _by_title(outcome.findings, "D4 has no schedule row")
    assert clause_id not in {c.get("entity_id") for c in _entities(d4)}
    assert all("unconfirmed" not in f["body"] for f in outcome.findings)


async def test_the_scripted_coordinator_answers_from_the_company_knowledge(engine, demo):
    sink = EventSink(record=True)
    ctx = TurnContext(project_id=demo["project_id"], sink=sink, agent=get_agent("coordinator"))
    await handle_offline(ctx, "What does our standard say about wet area set-downs?")
    events = [event_dict(e) for e in sink.history]
    calls = [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]
    assert calls == ["search_company_knowledge"]
    text = _text(sink)
    # A requirement quoted with its document and line: the checklist or the certifier's.
    assert text.startswith(('"office-qa-checklist.md, line', '"certifier-documentation')), text
    assert "set-downs" in text and "office-qa-checklist.md, line" in text
    assert "It names " in text and "unconfirmed" not in text
    assert "not a check of the drawings" in text and check_wording(text) == []
    cited = _events(sink, "knowledge.cited")
    assert len(cited) == 1 and cited[0]["hits"]
    assert "office-qa-checklist.md" in {h["meta"].get("file_name") for h in cited[0]["hits"]}

    # What the certifier usually flags, from the past reviews.
    sink = EventSink(record=True)
    ctx = TurnContext(project_id=demo["project_id"], sink=sink, agent=get_agent("coordinator"))
    await handle_offline(ctx, "What does the certifier usually flag?")
    text = _text(sink)
    assert text.startswith("In the past reviews this project uses, the certifier most often flags:")
    assert "raised " in text and "(Certifier, " in text and check_wording(text) == []

    with Session(engine) as s:
        for doc in demo["docs"].values():
            switch(s, demo["project_id"], doc, enabled=False)
        s.commit()
    sink = EventSink(record=True)
    ctx = TurnContext(project_id=demo["project_id"], sink=sink, agent=get_agent("coordinator"))
    await handle_offline(ctx, "What does our standard say about wet area set-downs?")
    assert _text(sink).startswith(
        'I found nothing about "wet area set-downs" in your company knowledge.'
    )


def test_the_pack_gives_the_knowledge_the_review_cites(engine, demo):
    # The requirements gave clauses about windows and doors; the past reviews
    # gave recurring problems, the lookup ones with a check switched on.
    with Session(engine) as s:
        rows = s.exec(select(CompanyEntity).where(CompanyEntity.workspace_id == "w1")).all()
        assert {"standard", "clause", "element_type"} <= {e.type for e in rows}
        patterns = s.exec(select(ReviewPattern).where(ReviewPattern.workspace_id == "w1")).all()
        titles = {p.title for p in patterns}
        assert "Window and door tags missing from the schedule" in titles
        assert any(p.check_kind == "lookup" and p.rule_id for p in patterns)


def test_a_lintel_left_after_a_window_grew_cites_the_engineers_comments(engine, demo):
    from knowledge.past_reviews import PastReviews, finding_categories

    # What the cross-discipline check raises after revision B: a structural problem.
    title = "W3 is now 1800 wide; lintel L3 on S-501 is for 1200"
    with Session(engine) as s:
        past = PastReviews(s, demo["project_id"])
    cited = past.raised_before(
        categories=finding_categories(
            rule_key="cross-discipline.mismatch", kind="mismatch", text=title
        ),
        kinds={"tag"},
        text=title,
    )
    assert cited and all("intel" in c["pattern_title"] for c in cited)
    assert any(c["reviewer_role"] == "engineer" for c in cited)


async def test_a_past_review_check_that_repeats_a_built_in_check_is_raised_once(engine, demo):
    # The Architecture agent already runs "every tag has a schedule row"; the
    # Company assistant's copy of that check from past reviews is skipped, so
    # W6 is raised once, by the Architecture agent, with the past comments.
    pid = demo["project_id"]
    outcome = await run_review(pid, ["architecture", "company-assistant"])
    titles = [f["title"] for f in outcome.findings]
    assert len(titles) == len(set(titles))
    skipped = {
        n["rule_key"]
        for n in outcome.report["not_run"]
        if n["reason"] == "already checked by Architecture agent"
    }
    assert "review-patterns.tag-has-schedule-row" in skipped
    w6 = _by_title(outcome.findings, "W6 has no schedule row")
    assert w6["rule_key"] != "review-patterns.tag-has-schedule-row"
    assert _comments(w6)
    # A requirement that is a narrower copy ("every window tag ...") is not
    # raised again either.
    assert [f["title"] for f in outcome.findings if "W6 has no schedule row" in f["title"]] == [
        "W6 has no schedule row"
    ]
    # Run alone, the Company assistant still runs the check itself.
    alone = await run_review(pid, ["company-assistant"])
    assert any(f["rule_key"] == "review-patterns.tag-has-schedule-row" for f in alone.findings)
