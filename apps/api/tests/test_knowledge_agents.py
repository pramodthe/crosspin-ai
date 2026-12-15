"""Agents use the knowledge base: the two tools, the offline intents, and the judge's context."""

import json

import pytest
from sqlmodel import Session, select

import rules.judge as judge
from agents.config import get_agent
from agents.events import EventSink, event_dict
from agents.offline import HELP_TEXT, detect_intent
from agents.tools import TOOLS, TurnContext, execute_tool
from agents.wording import check_wording
from index.models import Comment, CompanyDocument, Finding, Workspace
from knowledge.indexing import index_finding, rebuild_project
from llm.client import set_llm_client
from rules.dsl import ProjectIndex
from rules.executor import RuleSpec
from rules.judge import (
    JudgeVerdict,
    build_prompt,
    judge_rule_on_sheet,
    retrieved_context,
)
from tests import g_support
from tests.g_support import mini_set
from tests.test_knowledge_helpers import (  # noqa: F401  (api is a fixture)
    REV_B,
    add_checklist,
    add_document,
    api_fixture,
    chat,
    custom,
    load_set_a,
    new_project,
    new_workspace,
    reply,
    tool_calls,
)
from tests.test_routers_agents_stream import assert_valid_order

engine = g_support.engine  # the shared temp-database fixture

CHECKLIST_PAGES = [
    {
        "page": 1,
        "lines": [
            "# Practice QA checklist",
            "1. Every sheet shall show the drawing date in the title block.",
            "2. General notes shall include a waterproofing note for all wet areas.",
        ],
    }
]


def _indexed_mini_set(engine, workspace: bool = False) -> dict:
    # The hand-built set with a checklist, all of it in the knowledge base.
    with Session(engine) as s:
        ids = mini_set(s)
        if workspace:
            s.add(Workspace(id="w1", name="Practice"))
            s.flush()
            ids["builder"].project.workspace_id = "w1"
            s.add(ids["builder"].project)
        s.add(
            CompanyDocument(
                id="doc1",
                project_id=ids["project_id"],
                blob_url="local://x/qa.md",
                file_name="qa.md",
                text_pages=CHECKLIST_PAGES,
            )
        )
        s.commit()
        rebuild_project(s, ids["project_id"])
        s.commit()
        return {k: v for k, v in ids.items() if k != "builder"}


def _ctx(project_id: str, agent: str = "coordinator") -> TurnContext:
    return TurnContext(project_id=project_id, sink=EventSink(record=True), agent=get_agent(agent))


def _events(ctx: TurnContext) -> list[dict]:
    return [event_dict(e) for e in ctx.sink.history]


# --- the tools ----------------------------------------------------------------


def test_the_knowledge_tools_are_registered_read_only_and_say_when_to_use_them():
    coordinator = get_agent("coordinator")
    for name in ("search_knowledge", "explain_links"):
        spec = TOOLS[name]
        assert spec.kind == "server" and spec.writes == frozenset()
        assert name in coordinator.actions.server
    search, links = TOOLS["search_knowledge"], TOOLS["explain_links"]
    assert "Use it for questions about what the practice's documents say" in search.description
    assert "Use query_elements instead for exact lookups" in search.description
    assert search.parameters["required"] == ["query"]
    assert search.parameters["properties"]["scope"]["enum"] == ["project", "workspace"]
    assert "what is linked to W3" in links.description and "find_linked" in links.description
    # Only agents whose definition lists a tool may call it.
    assert "search_knowledge" not in get_agent("cross-discipline").actions.server


async def test_search_knowledge_returns_quoted_hits_and_emits_the_citations(engine):
    ids = _indexed_mini_set(engine)
    ctx = _ctx(ids["project_id"])
    result = await execute_tool(ctx, "search_knowledge", {"query": "waterproofing in wet areas"})
    assert result["scope"] == "project" and result["count"] == len(result["hits"]) >= 1
    first = result["hits"][0]
    assert first == {
        "source": "qa.md, line 3",
        "kind": "company_document",
        "found_by": "hybrid",
        "quoted_text": "qa.md, line 3: 2. General notes shall include a waterproofing note "
        "for all wet areas.",
    }
    assert "Name the sources you use" in result["note"]

    events = _events(ctx)
    assert [e["type"] for e in events if e["type"].startswith("TOOL_CALL")] == [
        "TOOL_CALL_START",
        "TOOL_CALL_ARGS",
        "TOOL_CALL_END",
        "TOOL_CALL_RESULT",
    ]
    cited = [e["value"] for e in events if e["type"] == "CUSTOM" and e["name"] == "knowledge.cited"]
    assert len(cited) == 1 and cited[0]["query"] == "waterproofing in wet areas"
    hit = cited[0]["hits"][0]
    # The chat's citation chips get whole `KnowledgeHit`s, at most five of them.
    assert 1 <= len(cited[0]["hits"]) <= 5
    assert (hit["source_kind"], hit["title"], hit["meta"]["line"]) == (
        "company_document",
        "qa.md, line 3",
        3,
    )
    assert {"chunk_id", "source_id", "text", "score", "via", "path", "project_id"} <= set(hit)

    # An element hit can be shown on the canvas; kinds narrows the search.
    result = await execute_tool(ctx, "search_knowledge", {"query": "W2", "kinds": ["element"]})
    assert {h["kind"] for h in result["hits"]} == {"element"}
    top = result["hits"][0]
    assert top["sheet_number"] in ("A-101", "A-501") and top["element_id"]
    assert "W2" in top["source"] and "project" not in top
    none = await execute_tool(ctx, "search_knowledge", {"query": "zebra crossing"})
    assert (none["count"], none["hits"]) == (0, [])
    bad = await execute_tool(ctx, "search_knowledge", {"query": "W2", "kinds": ["drawings"]})
    assert "kinds must be among" in bad["error"]
    # Six citations at most reach the model, five the chat.
    many = await execute_tool(ctx, "search_knowledge", {"query": "window schedule"})
    assert many["count"] == 6
    assert len(custom(_events(ctx), "knowledge.cited")[-1]["hits"]) == 5

    # An agent whose definition does not list the tool is refused, and nothing is cited.
    reviewer = _ctx(ids["project_id"], "cross-discipline")
    refused = await execute_tool(reviewer, "search_knowledge", {"query": "W2"})
    assert "error" in refused and _events(reviewer) == []


async def test_search_knowledge_can_look_across_the_practice(engine):
    ids = _indexed_mini_set(engine, workspace=True)
    with Session(engine) as s:
        other = mini_set(s)  # a second project of the same practice, with one closed issue
        other["builder"].project.workspace_id = "w1"
        other["builder"].project.name = "Earlier job"
        finding = Finding(
            project_id=other["project_id"],
            author_kind="agent",
            author_id="architecture",
            kind="rule",
            title="Lintel galvanising not noted",
            body="No note says the lintels are galvanised.",
            evidence=[{"sheet_revision_id": other["s501"], "bbox_pt": [0, 0, 9, 9]}],
            fingerprint="x",
            number=4,
            status="dismissed",
            status_by="Sam",
        )
        s.add(finding)
        s.flush()
        s.add(Comment(finding_id=finding.id, author_name="Sam", body="Covered by the spec."))
        s.flush()
        index_finding(s, finding.id)
        s.commit()
    ctx = _ctx(ids["project_id"])
    here = await execute_tool(ctx, "search_knowledge", {"query": "lintel galvanising note"})
    assert all(h["kind"] != "issue" for h in here["hits"])  # another project's issue stays out
    wide = await execute_tool(
        ctx, "search_knowledge", {"query": "lintel galvanising note", "scope": "workspace"}
    )
    assert wide["scope"] == "workspace"
    issue = next(h for h in wide["hits"] if h["kind"] == "issue")
    assert issue["issue_number"] == 4 and issue["status"] == "dismissed"
    assert issue["project"] == "Earlier job" and issue["sheet_number"] == "S-501"
    assert issue["outcome"] == 'Dismissed by Sam. Last comment, by Sam: "Covered by the spec."'
    assert issue["finding_id"] and issue["source"] == "Issue 4: Lintel galvanising not noted"
    # Hits of the project asked from are not labelled with a project name.
    assert all("project" not in h for h in wide["hits"] if h["kind"] == "company_document")


async def test_explain_links_walks_two_steps_from_a_tag(engine):
    ids = _indexed_mini_set(engine)
    ctx = _ctx(ids["project_id"])
    result = await execute_tool(ctx, "explain_links", {"tag": "w1"})
    assert result["center"] == "W1 on A-101" and result["count"] == len(result["links"]) > 0
    links = {(x["from"], x["relation"], x["to"]) for x in result["links"]}
    assert ("W1 on A-101", "scheduled_by", "W1 row on A-501") in links
    assert ("W1 on A-201", "scheduled_by", "W1 row on A-501") in links
    assert ("L1 row on S-501", "supports", "W1 row on A-501") in links
    assert ("1200 dimension on A-101", "dimension_of", "W1 on A-101") in links
    assert not any(relation == "on_sheet" for _f, relation, _t in links)
    reached = {x["label"]: x for x in result["reached"]}
    assert reached["W1 on A-101"]["steps_away"] == 0 and reached["W1 on A-101"]["how"] == ""
    assert reached["W1 on A-101"]["linked_by"] is None
    lintel = reached["L1 row on S-501"]
    assert lintel["steps_away"] == 1 and lintel["kind"] == "element"
    assert lintel["how"] == "L1 row on S-501 → supports → W1 row on A-501"
    assert lintel["linked_by"] == {
        "from_label": "L1 row on S-501",
        "relation": "supports",
        "to_label": "W1 row on A-501",
    }
    assert reached["L1 on S-101"]["steps_away"] == 2
    assert not any(x["kind"] == "sheet" for x in result["reached"])
    assert set(result["element_ids"]) == {x["id"] for x in result["reached"]}

    missing = await execute_tool(ctx, "explain_links", {"tag": "W99"})
    assert missing == {"error": "no element tagged W99 on a current sheet"}
    unknown = await execute_tool(ctx, "explain_links", {"element_id": "nope"})
    assert unknown == {"error": "element not found in this project"}
    by_id = await execute_tool(ctx, "explain_links", {"element_id": ids["d4"], "hops": 1})
    assert by_id["center"] == "D4 on A-101" and by_id["links"] == []


# --- the offline Coordinator ----------------------------------------------------


@pytest.mark.parametrize(
    ("message", "intent", "topic"),
    [
        ("What does our checklist say about the drawing date?", "guideline", "the drawing date"),
        ("what do our standards say about waterproofing", "guideline", "waterproofing"),
        ("Does the QA guideline mention revision clouds?", "guideline", "revision clouds"),
        ("According to our checklist, what about scales?", "guideline", "scales"),
        ("Have we seen a missing schedule row before?", "seen_before", "a missing schedule row"),
        ("have we had lintel mismatches before", "seen_before", "lintel mismatches"),
        ("Has this come up before?", "seen_before", ""),
        ("Any similar issues in past projects?", "seen_before", ""),
        ("What is linked to W3?", "links", ""),
        ("what depends on W3", "links", ""),
        ("what does W3 affect", "links", ""),
        ("What is this linked to?", "links", ""),
        # What was there before still means what it meant.
        ("What does revision B affect?", "changes", ""),
        ("what does revision B affect on W3", "changes", ""),
        ("what changed", "changes", ""),
        ("Check against our checklist", "company", ""),
        ("Check this set before I issue it", "review", ""),
        ("Is W3 in the schedule?", "in_schedule", ""),
        ("Show me D4", "go_to", ""),
        ("How wide is W3?", "measure", ""),
        ("Overlay A-101 on S-101", "overlay", ""),
        ("Email the engineer what our checklist says about lintels", "refuse", ""),
        ("[event] Revision uploaded: A-101 rev B", "revision_event", ""),
        ("hello", "help", ""),
    ],
)
def test_intents(message, intent, topic):
    found = detect_intent(message)
    assert (found.name, found.topic) == (intent, topic)


def test_help_names_the_knowledge_questions_and_stays_honest():
    for example in (
        "What does our checklist say about waterproofing?",
        "Have we seen a missing schedule row before?",
        "What is linked to W3?",
    ):
        assert example in HELP_TEXT
    assert check_wording(HELP_TEXT) == []


def test_what_does_our_checklist_say_quotes_the_document_and_line(api):
    project_id = load_set_a(api)
    # Before any document is added, it says so and how to change that.
    events = chat(api, project_id, "What does our checklist say about the drawing date?")
    assert tool_calls(events) == ["search_company_knowledge"]
    assert custom(events, "knowledge.cited") == [{"query": "the drawing date", "hits": []}]
    assert reply(events).startswith(
        'I found nothing about "the drawing date" in your company knowledge.'
    )

    add_checklist(api, project_id, confirm=False)
    events = chat(api, project_id, "What does our checklist say about the drawing date?")
    assert_valid_order(events)
    assert tool_calls(events) == ["search_company_knowledge"]
    call = next(e for e in events if e["type"] == "TOOL_CALL_ARGS")
    assert json.loads(call["delta"]) == {"query": "the drawing date"}
    cited = custom(events, "knowledge.cited")
    assert len(cited) == 1 and cited[0]["query"] == "the drawing date"
    assert 1 <= len(cited[0]["hits"]) <= 8
    passages = [h for h in cited[0]["hits"] if h["source_kind"] == "company_document"]
    assert {h["source_kind"] for h in cited[0]["hits"]} <= {"company_document", "company_entity"}
    assert passages[0]["title"] == "practice-qa-checklist.md, line 5"
    assert passages[0]["meta"]["line"] == 5 and passages[0]["meta"]["document_id"]
    text = reply(events)
    assert text.startswith(
        '"practice-qa-checklist.md, line 5" says: "2. Every sheet shall show the drawing date '
        'in the title block."'
    )
    assert "not a check of the drawings" in text
    assert check_wording(text) == [] and text.count(". ") <= 5

    for question, line in (
        ("What do our standards say about waterproofing in wet areas?", 8),
        ("Does our checklist mention revision clouds?", 12),
    ):
        text = reply(chat(api, project_id, question))
        assert text.startswith(f'"practice-qa-checklist.md, line {line}" says: "'), text
        assert check_wording(text) == []
    # The older request to run the checklist still starts a review.
    events = chat(api, project_id, "Check against our checklist")
    assert not {"search_knowledge", "search_company_knowledge"} & set(tool_calls(events))
    assert "switched off" in reply(events)


def test_have_we_seen_this_before_names_issue_numbers_and_how_they_ended(api):
    workspace = new_workspace(api)
    project_id = load_set_a(api, workspace)
    question = "Have we seen a missing schedule row before?"
    events = chat(api, project_id, question)
    assert tool_calls(events) == ["search_knowledge"]
    assert reply(events).startswith(
        'I found no earlier issue or lesson like "a missing schedule row"'
    )

    chat(api, project_id, "Check this set before I issue it")
    findings = {f["title"]: f for f in api.get(f"/projects/{project_id}/findings").json()}
    d4, w6 = findings["D4 has no schedule row"], findings["W6 has no schedule row"]
    api.patch(f"/findings/{w6['id']}", json={"status": "dismissed", "status_by": "Sam"})
    api.post(
        f"/findings/{w6['id']}/comments",
        json={"author_name": "Sam", "body": "Intended by the architect."},
    )
    events = chat(api, project_id, question)
    assert_valid_order(events)
    call = next(e for e in events if e["type"] == "TOOL_CALL_ARGS")
    assert json.loads(call["delta"]) == {
        "query": "a missing schedule row",
        "scope": "workspace",
        "kinds": ["issue", "lesson"],
    }
    cited = custom(events, "knowledge.cited")[0]
    assert {h["source_kind"] for h in cited["hits"]} == {"issue"} and len(cited["hits"]) <= 5
    text = reply(events)
    assert text.startswith("The closest earlier issues: ")
    assert f'Issue {d4["number"]} on A-101 (open), "D4 has no schedule row"' in text
    assert f'Issue {w6["number"]} on A-201 (dismissed), "W6 has no schedule row"' in text
    assert f"How issue {w6['number']} ended: Dismissed by Sam" in text
    assert 'Last comment, by Sam: "Intended by the architect."' in text
    assert check_wording(text) == []

    # With an issue selected, "this" is that issue, and it is not its own precedent.
    canvas = {"selection": {"elementIds": [], "elements": [], "findingId": d4["id"]}}
    events = chat(api, project_id, "Have we seen this before?", canvas=canvas)
    call = next(e for e in events if e["type"] == "TOOL_CALL_ARGS")
    assert json.loads(call["delta"])["query"] == "D4 has no schedule row"
    text = reply(events)
    assert f"Issue {w6['number']} on A-201 (dismissed)" in text
    assert f"Issue {d4['number']} on A-101" not in text and check_wording(text) == []
    # With nothing selected and nothing named, it asks what to look for.
    events = chat(api, project_id, "Have we seen this before?")
    assert tool_calls(events) == [] and reply(events).startswith("What should I look for?")

    # Lessons drawn from the issues are named too, and other projects of the
    # practice are named as such.
    lessons = api.post(f"/projects/{project_id}/lessons/generate").json()
    assert lessons
    sibling = new_project(api, "Next job", workspace)
    text = reply(chat(api, sibling, "Have we seen tags without schedule rows before?"))
    assert f'Issue {w6["number"]} in "Set A" on A-201 (dismissed)' in text
    assert 'Lesson learned: "Tags without schedule rows"' in text or "Lessons learned: " in text
    assert check_wording(text) == []


def test_what_is_linked_to_w3_names_the_sheets_and_the_issue(api):
    project_id = load_set_a(api, rev_b=True)  # revision B raises the W3 / L3 issue
    issue = next(
        f for f in api.get(f"/projects/{project_id}/findings").json() if "W3 is now" in f["title"]
    )
    replies = []
    for question in ("What is linked to W3?", "what depends on W3", "What does W3 affect?"):
        events = chat(api, project_id, question)
        assert_valid_order(events)
        assert tool_calls(events) == ["explain_links"], question
        call = next(e for e in events if e["type"] == "TOOL_CALL_ARGS")
        assert json.loads(call["delta"]) == {"tag": "W3"}
        assert custom(events, "knowledge.cited") == []
        replies.append(reply(events))
    assert len(set(replies)) == 1
    text = replies[0]
    assert text.startswith("I started from W3 on A-101, W3 on A-201 and W3 row on A-501.")
    assert "Linked directly: " in text
    assert "L3 row on S-501 (supports W3 " in text
    assert f"Issue {issue['number']} (pinned on W3 " in text
    assert "S-101" in text and check_wording(text) == []
    assert 2 <= text.count(". ") + 1 <= 4

    # A question about a revision is still the cross-discipline check.
    events = chat(api, project_id, "What does revision B affect?")
    assert tool_calls(events)[0] == "run_cross_discipline"
    # A selected element stands in for "this"; an unknown tag is said plainly.
    with Session(api.engine) as s:
        finding = s.get(Finding, issue["id"])
        element_id = next(e["element_id"] for e in finding.evidence if e.get("element_id"))
    canvas = {"selection": {"elementIds": [element_id], "elements": [], "findingId": None}}
    events = chat(api, project_id, "What is this linked to?", canvas=canvas)
    call = next(e for e in events if e["type"] == "TOOL_CALL_ARGS")
    assert json.loads(call["delta"]) == {"element_id": element_id}
    assert reply(events).startswith("I started from ")
    text = reply(chat(api, project_id, "What is linked to W99?"))
    assert text == "I found no recorded links for W99: no element tagged W99 on a current sheet."
    text = reply(chat(api, project_id, "What is this linked to?"))
    assert text.startswith("Which element?")
    # An element with no recorded link says only that none is recorded.
    text = reply(chat(api, project_id, "What is linked to C1?"))
    assert "No link from there is recorded." in text or "Linked directly" in text
    assert check_wording(text) == []


# --- context for judged rules ---------------------------------------------------


def _wet_rule() -> RuleSpec:
    return RuleSpec(
        rule_id=None,
        key="arch-core.wet",
        text="Wet areas carry a waterproofing note.",
        kind="judged",
    )


class _FakeClient:
    """A model client that records what it was asked and answers "pass"."""

    offline = False

    def __init__(self):
        self.requests: list[dict] = []

    async def complete_json(self, *, purpose, system, user, schema, run_id=None, **_more):
        self.requests.append({"purpose": purpose, "system": system, "user": user})
        return schema(verdict="pass", explanation="A note is there."), "fake-model"


def test_the_verdict_schema_is_unchanged():
    assert set(JudgeVerdict.model_fields) == {
        "verdict",
        "explanation",
        "evidence_element_ids",
        "evidence_quote",
        "confidence",
    }


def test_retrieved_context_is_empty_for_an_empty_knowledge_base_and_on_failure(engine, monkeypatch):
    with Session(engine) as s:
        ids = mini_set(s)  # nothing indexed
        index = ProjectIndex.load(s, ids["project_id"])
    assert retrieved_context(ids["project_id"], _wet_rule().text) == {}
    # No background: the request is word for word what it was before.
    plain = build_prompt(_wet_rule(), index, ids["a101"], "Be brief.")
    assert build_prompt(_wet_rule(), index, ids["a101"], "Be brief.", {}) == plain
    assert build_prompt(_wet_rule(), index, ids["a101"], "Be brief.", None) == plain
    assert "knowledge_data" not in plain[0] + plain[1]

    def broken(*_args, **_kwargs):
        raise RuntimeError("search is down")

    monkeypatch.setattr(judge, "judge_context", broken)
    assert retrieved_context(ids["project_id"], _wet_rule().text) == {}
    assert retrieved_context("missing", _wet_rule().text) == {}


async def test_the_judge_sees_guideline_passages_and_how_similar_issues_ended(engine, monkeypatch):
    ids = _indexed_mini_set(engine)
    with Session(engine) as s:
        for number, status in ((1, "dismissed"), (2, "open")):
            finding = Finding(
                project_id=ids["project_id"],
                author_kind="agent",
                author_id="architecture",
                kind="rule",
                title="A-101: wet areas carry no waterproofing note",
                body="The notes on A-101 do not mention waterproofing.",
                evidence=[{"sheet_revision_id": ids["a101"], "bbox_pt": [0, 0, 9, 9]}],
                fingerprint=f"wet-{number}",
                number=number,
                status=status,
                status_by="Sam" if status != "open" else None,
            )
            s.add(finding)
            s.flush()
            if status == "dismissed":
                s.add(
                    Comment(
                        finding_id=finding.id,
                        author_name="Sam",
                        body="Intended by the architect: the note is on A-001.",
                    )
                )
                s.flush()
            index_finding(s, finding.id)
        s.commit()
        index = ProjectIndex.load(s, ids["project_id"])

    context = retrieved_context(ids["project_id"], _wet_rule().text)
    assert set(context) == {"guideline_passages", "past_issues"}
    passages = context["guideline_passages"]
    assert 1 <= len(passages) <= 3 and passages[0]["source"] == "qa.md, line 3"
    assert "waterproofing note for all wet areas" in passages[0]["quoted_text"]
    # Only issues that ended are precedents; the open one is left out.
    assert [(i["issue"], i["title"]) for i in context["past_issues"]] == [
        (1, "Issue 1: A-101: wet areas carry no waterproofing note")
    ]
    past = context["past_issues"][0]
    assert past["outcome"].startswith("Dismissed by Sam.")
    assert "Intended by the architect: the note is on A-001." in past["outcome"]
    assert "(dismissed, Architecture agent)" in past["quoted_text"]

    system, user = build_prompt(_wet_rule(), index, ids["a101"], "Be brief.", context)
    plain_system, plain_user = build_prompt(_wet_rule(), index, ids["a101"], "Be brief.")
    assert system.startswith(plain_system) and user.startswith(plain_user)
    assert "never use it as evidence" in system
    block = user.split("<knowledge_data>\n", 1)[1].split("\n</knowledge_data>", 1)[0]
    assert json.loads(block) == context  # quoted data, not prose
    assert "do not flag the same thing again" in user
    assert "Evidence must still come from the sheet data." in user

    # Through the judge: the model request carries the background, once per
    # rule however many sheets are judged, and the verdict is handled as before.
    calls = []
    real = judge.retrieved_context

    def counting(project_id, rule_text):
        calls.append(rule_text)
        return real(project_id, rule_text)

    monkeypatch.setattr(judge, "retrieved_context", counting)
    client = _FakeClient()
    set_llm_client(client)
    first = await judge_rule_on_sheet(_wet_rule(), index, ids["a101"], "run-1", "Be brief.")
    second = await judge_rule_on_sheet(_wet_rule(), index, ids["a201"], "run-1", "Be brief.")
    assert (first.status, second.status) == ("passed", "passed")
    assert first.model_served == "fake-model" and first.draft is None
    assert calls == [_wet_rule().text]
    assert len(client.requests) == 2
    for request in client.requests:
        assert request["purpose"] == "judge" and "<knowledge_data>" in request["user"]
        assert "Intended by the architect: the note is on A-001." in request["user"]
    assert '"sheet_number": "A-201"' in client.requests[1]["user"]


async def test_the_judge_asks_for_no_background_offline_or_when_there_is_none(engine, monkeypatch):
    with Session(engine) as s:
        ids = mini_set(s)  # nothing indexed
        index = ProjectIndex.load(s, ids["project_id"])

    def unexpected(*_args, **_kwargs):
        raise AssertionError("no search is needed when no request is made")

    # Offline (the fixture's client): not completed, and nothing is searched.
    monkeypatch.setattr(judge, "retrieved_context", unexpected)
    outcome = await judge_rule_on_sheet(_wet_rule(), index, ids["a101"], None)
    assert outcome.status == "not_completed" and "offline" in outcome.detail
    monkeypatch.undo()

    # Online with an empty knowledge base: the request is the plain one.
    client = _FakeClient()
    set_llm_client(client)
    with Session(engine) as s:
        fresh = ProjectIndex.load(s, ids["project_id"])
    outcome = await judge_rule_on_sheet(_wet_rule(), fresh, ids["a101"], None, "Be brief.")
    assert outcome.status == "passed"
    assert (client.requests[0]["system"], client.requests[0]["user"]) == build_prompt(
        _wet_rule(), fresh, ids["a101"], "Be brief."
    )
    with Session(engine) as s:
        assert list(s.exec(select(Finding))) == []
