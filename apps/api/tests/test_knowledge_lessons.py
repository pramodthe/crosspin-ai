"""Lessons learned: drawn from issues offline, never repeated, honest, searchable, usable."""

from sqlmodel import Session, select

from agents.wording import check_wording
from index.models import KnowledgeChunk, Lesson, Rule
from knowledge.lessons import IssueGroup, honest_template, wording_problems
from tests.test_knowledge_helpers import (  # noqa: F401  (api is a fixture)
    add_checklist,
    api_fixture,
    chat,
    load_set_a,
    new_project,
    new_workspace,
    search_hits,
    stored_chunks,
)

TAG_RULE = "arch-core.tag-has-schedule-row"
WIDTH_RULE = "arch-core.width-matches-schedule"


def _reviewed_project(api, workspace: str | None = None) -> tuple[str, dict[str, dict]]:
    # Set A, reviewed offline; returns the project and its issues by title.
    project_id = load_set_a(api, workspace)
    chat(api, project_id, "Check this set before I issue it")
    findings = api.get(f"/projects/{project_id}/findings").json()
    return project_id, {f["title"]: f for f in findings}


def _close(api, finding: dict, status: str, comment: str) -> None:
    done = api.patch(f"/findings/{finding['id']}", json={"status": status, "status_by": "Sam"})
    assert done.status_code == 200, done.text
    said = api.post(
        f"/findings/{finding['id']}/comments", json={"author_name": "Sam", "body": comment}
    )
    assert said.status_code == 200, said.text


def _wording(lesson: dict) -> str:
    return ". ".join([lesson["title"], lesson["body"], *lesson["takeaways"]])


def test_lessons_are_drawn_offline_from_issues_that_ended_or_recur(api):
    workspace = new_workspace(api)
    project_id, issues = _reviewed_project(api, workspace)
    # Nothing has ended yet, but one rule raised issues on two sheets: it recurs.
    first = api.post(f"/projects/{project_id}/lessons/generate").json()
    assert [x["rule_key"] for x in first] == [TAG_RULE]

    _close(api, issues["W6 has no schedule row"], "dismissed", "Intended by the architect.")
    _close(api, issues["W2: schedule says 900 mm, dimension says 1500 mm"], "resolved", "Fixed.")
    proposals = api.post(f"/projects/{project_id}/lessons/generate").json()
    assert [x["rule_key"] for x in proposals] == [TAG_RULE, WIDTH_RULE]
    tags, widths = proposals

    assert tags["id"] == first[0]["id"]  # brought up to date, not written twice
    assert tags["title"] == "Tags without schedule rows"
    assert tags["body"].startswith(
        "2 issues on 2 sheets (A-101 and A-201): 0 resolved, 1 dismissed, 1 still open."
    )
    assert '"D4 has no schedule row" (open)' in tags["body"]
    assert 'was dismissed by Sam, with the comment "Intended by the architect."' in tags["body"]
    assert 2 <= len(tags["takeaways"]) <= 4 and "A-101 and A-201" in tags["takeaways"][1]
    assert sorted(tags["finding_ids"]) == sorted(
        [issues["D4 has no schedule row"]["id"], issues["W6 has no schedule row"]["id"]]
    )
    assert sorted(tags["issue_numbers"]) == sorted(
        [issues["D4 has no schedule row"]["number"], issues["W6 has no schedule row"]["number"]]
    )
    assert widths["title"] == "Scheduled widths that differ from the dimensions"
    assert "1 resolved" in widths["body"] and "1 of 2 were fixed" in " ".join(widths["takeaways"])
    for lesson in proposals:
        assert (lesson["status"], lesson["created_by"]) == ("new", "agent")
        assert (lesson["workspace_id"], lesson["project_id"]) == (workspace, project_id)
        assert lesson["project_name"] == "Set A" and lesson["source_documents"] == []
        assert check_wording(_wording(lesson)) == []
        assert set(lesson) == {
            "id",
            "workspace_id",
            "project_id",
            "project_name",
            "title",
            "body",
            "takeaways",
            "finding_ids",
            "issue_numbers",
            "rule_key",
            "source_documents",
            "status",
            "created_by",
            "created_at",
            "updated_at",
        }

    # Generating again repeats nothing: one lesson per rule key and workspace.
    again = api.post(f"/projects/{project_id}/lessons/generate").json()
    assert [x["id"] for x in again] == [tags["id"], widths["id"]]
    with Session(api.engine) as s:
        stored = list(s.exec(select(Lesson)))
    assert sorted(x.rule_key for x in stored) == [TAG_RULE, WIDTH_RULE]
    listed = api.get(f"/projects/{project_id}/lessons").json()
    assert {x["id"] for x in listed} == {tags["id"], widths["id"]}
    assert {x["id"] for x in api.get(f"/workspaces/{workspace}/lessons").json()} == {
        tags["id"],
        widths["id"],
    }
    assert api.get(f"/projects/{project_id}/knowledge/stats").json()["lessons"] == 2

    # A project with nothing to learn from yet, and unknown ids.
    empty = new_project(api, "Empty")
    assert api.post(f"/projects/{empty}/lessons/generate").json() == []
    assert api.get(f"/projects/{empty}/lessons").json() == []
    assert api.post("/projects/missing/lessons/generate").status_code == 404
    assert api.get("/projects/missing/lessons").status_code == 404
    assert api.get("/workspaces/missing/lessons").status_code == 404


def test_a_lesson_is_searchable_across_the_workspace_until_it_is_archived(api):
    workspace = new_workspace(api)
    project_id, issues = _reviewed_project(api, workspace)
    _close(api, issues["W6 has no schedule row"], "dismissed", "Intended by the architect.")
    lesson = api.post(f"/projects/{project_id}/lessons/generate").json()[0]

    chunks = stored_chunks(api.engine, kind="lesson")
    assert [(c.source_id, c.workspace_id, c.project_id) for c in chunks] == [
        (lesson["id"], workspace, project_id)
    ]
    assert chunks[0].text.startswith("Lesson learned: Tags without schedule rows.")
    assert "Takeaways: (1)" in chunks[0].text
    # Another project of the practice finds it; so does the workspace search.
    sibling = new_project(api, "Sibling", workspace)
    hit = search_hits(api, sibling, "lessons about tags without schedule rows")[0]
    assert (hit["source_kind"], hit["source_id"]) == ("lesson", lesson["id"])
    assert hit["project_name"] == "Set A" and hit["meta"]["rule_key"] == TAG_RULE
    # In its own project it comes back with the issues it was drawn from.
    found = search_hits(
        api, project_id, "lessons about tags without schedule rows", kinds=["lesson", "issue"]
    )
    assert {lesson["id"], issues["W6 has no schedule row"]["id"]} <= {
        h["source_id"] for h in found[:5]
    }
    # The graph around W6 shows the whole chain: tag, issue, rule and lesson.
    graph = api.get(f"/projects/{project_id}/graph", params={"tag": "W6", "hops": 2}).json()
    kinds = {n["kind"] for n in graph["nodes"]}
    assert {"element", "issue", "lesson", "rule"} <= kinds
    assert "drawn_from" in {e["relation"] for e in graph["edges"]}

    # Accepting keeps it searchable; a new round of generating leaves it alone.
    accepted = api.patch(f"/lessons/{lesson['id']}", json={"status": "accepted"}).json()
    assert accepted["status"] == "accepted" and accepted["title"] == lesson["title"]
    assert api.post(f"/projects/{project_id}/lessons/generate").json() == []
    assert stored_chunks(api.engine, kind="lesson")[0].meta["status"] == "accepted"

    # Archiving takes it out of the search and out of the lists.
    archived = api.patch(f"/lessons/{lesson['id']}", json={"status": "archived"}).json()
    assert archived["status"] == "archived"
    assert stored_chunks(api.engine, kind="lesson") == []
    assert search_hits(api, sibling, "lessons about tags without schedule rows") == []
    assert api.get(f"/projects/{project_id}/lessons").json() == []
    kept = api.get(f"/projects/{project_id}/lessons", params={"include_archived": True}).json()
    assert [x["id"] for x in kept] == [lesson["id"]]
    # It is not proposed again, and no second lesson is made for the rule.
    assert api.post(f"/projects/{project_id}/lessons/generate").json() == []
    with Session(api.engine) as s:
        assert len(list(s.exec(select(Lesson)))) == 1
        assert (
            list(s.exec(select(KnowledgeChunk).where(KnowledgeChunk.source_kind == "lesson"))) == []
        )


def test_editing_a_lesson_keeps_it_honest_and_keeps_the_edit(api):
    project_id, issues = _reviewed_project(api)
    _close(api, issues["W6 has no schedule row"], "dismissed", "Intended by the architect.")
    lesson = api.post(f"/projects/{project_id}/lessons/generate").json()[0]

    claim = api.patch(f"/lessons/{lesson['id']}", json={"body": "After this the set complies."})
    assert claim.status_code == 400 and "complies" in claim.json()["detail"]
    blank = api.patch(f"/lessons/{lesson['id']}", json={"title": "   "})
    assert blank.status_code == 400
    assert api.patch("/lessons/missing", json={"status": "accepted"}).status_code == 404
    assert api.patch(f"/lessons/{lesson['id']}", json={"status": "done"}).status_code == 422
    unchanged = api.get(f"/projects/{project_id}/lessons").json()[0]
    assert (unchanged["title"], unchanged["body"]) == (lesson["title"], lesson["body"])

    edited = api.patch(
        f"/lessons/{lesson['id']}",
        json={
            "title": "Every tag needs its schedule row",
            "takeaways": ["Check every tag against the schedules before issue.", "  ", "Ask Sam."],
        },
    ).json()
    assert edited["title"] == "Every tag needs its schedule row"
    assert edited["takeaways"] == [
        "Check every tag against the schedules before issue.",
        "Ask Sam.",
    ]
    assert (edited["status"], edited["created_by"]) == ("new", "agent, edited")
    assert check_wording(_wording(edited)) == []
    chunk = stored_chunks(api.engine, kind="lesson")[0]
    assert chunk.title == "Every tag needs its schedule row" and "Ask Sam." in chunk.text
    # A person's wording survives the next round; only the issue list is refreshed.
    assert api.post(f"/projects/{project_id}/lessons/generate").json() == []
    kept = api.get(f"/projects/{project_id}/lessons").json()[0]
    assert kept["title"] == "Every tag needs its schedule row" and kept["id"] == lesson["id"]


def test_a_lesson_becomes_an_unconfirmed_rule_once(api):
    project_id, issues = _reviewed_project(api)
    _close(api, issues["W6 has no schedule row"], "dismissed", "Intended by the architect.")
    lesson = api.post(f"/projects/{project_id}/lessons/generate").json()[0]

    made = api.post(f"/lessons/{lesson['id']}/rule")
    assert made.status_code == 200, made.text
    rule = made.json()
    assert rule["text"] == lesson["takeaways"][0]
    assert rule["confirmed"] is False and rule["enabled"] is True and rule["source"] == "user"
    assert rule["kind"] in ("lookup", "judged") and rule["key"] == "user.lesson-1"
    # Doing it again returns the same rule; it runs in no review until confirmed.
    assert api.post(f"/lessons/{lesson['id']}/rule").json()["id"] == rule["id"]
    with Session(api.engine) as s:
        rules = list(s.exec(select(Rule).where(Rule.project_id == project_id)))
    assert [r.id for r in rules if r.key.startswith("user.")] == [rule["id"]]
    before = len(api.get(f"/projects/{project_id}/findings").json())
    chat(api, project_id, "review")
    assert len(api.get(f"/projects/{project_id}/findings").json()) == before
    assert api.post("/lessons/missing/rule").status_code == 404


def test_a_lesson_from_a_company_rule_names_the_guideline_and_stays_honest(api):
    project_id = load_set_a(api)
    add_checklist(api, project_id)
    chat(api, project_id, "Check against our checklist")
    findings = api.get(f"/projects/{project_id}/findings").json()
    dated = next(f for f in findings if "title block has no date" in f["title"])
    _close(api, dated, "resolved", "Date added.")
    lessons = api.post(f"/projects/{project_id}/lessons/generate").json()
    lesson = next(x for x in lessons if dated["id"] in x["finding_ids"])
    assert [d["file_name"] for d in lesson["source_documents"]] == ["practice-qa-checklist.md"]
    assert "Your guideline practice-qa-checklist.md" in lesson["body"]
    assert '"Every sheet shall show the drawing date in the title block."' in lesson["body"]
    assert all(check_wording(_wording(x)) == [] for x in lessons)

    # A rule whose own wording claims compliance is quoted, never repeated as our claim.
    group = IssueGroup(
        rule_key="company-x.1",
        rule_text="Every sheet complies with the practice standard and is safe to issue.",
        issues=[
            {
                "id": "f1",
                "number": 1,
                "title": "A-101 is not compliant",
                "status": "resolved",
                "sheet": "A-101",
                "project_id": "p1",
                "project": "P",
                "status_by": "Sam",
                "comment": "Now it complies.",
                "feedback": None,
            }
        ],
    )
    draft = honest_template(group)
    assert wording_problems(draft.title, draft.body, draft.takeaways) == []
    assert 2 <= len(draft.takeaways) <= 4
