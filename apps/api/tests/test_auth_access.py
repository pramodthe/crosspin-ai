"""Who may call what: the route-table guard, 401 without a session, 404 across workspaces."""

import json
import re

import pytest
from sqlmodel import Session, select

from auth.access import NOT_RESOURCES, PUBLIC_ENDPOINTS, RESOLVERS, require_user
from index.models import (
    CompanyDocument,
    CompanyEntity,
    CompanyRelation,
    Element,
    Finding,
    Lesson,
    Measurement,
    Notice,
    Project,
    ReviewComment,
    ReviewPattern,
    Rule,
    RuleList,
    Run,
    Sheet,
)
from tests import auth_support, g_support
from tests.auth_support import api_routes, bearer, dependency_calls, signup
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture
auth_on = auth_support.auth_on
client = auth_support.client

MADE_UP = "0" * 32


def _routes():
    from main import app

    for route in api_routes(app.routes):
        for method in sorted(route.methods):
            yield method, route


def _path_params(route) -> list[str]:
    return re.findall(r"\{(\w+)(?::\w+)?\}", route.path)


# --- the guard: no endpoint can be left unprotected by mistake ----------------------


def test_every_endpoint_needs_a_session_and_checks_every_id_in_its_path():
    problems = []
    for method, route in _routes():
        where = f"{method} {route.path}"
        if (method, route.path) in PUBLIC_ENDPOINTS:
            continue
        calls = dependency_calls(route)
        if require_user not in calls:
            problems.append(f"{where}: no session check (depend on auth.access.require_user)")
        for param in _path_params(route):
            if param in NOT_RESOURCES:
                continue
            resolver = RESOLVERS.get(param)
            if resolver is None:
                problems.append(f"{where}: `{param}` has no resolver in auth.access.RESOLVERS")
            elif resolver not in calls:
                problems.append(f"{where}: add dependencies=[Depends({resolver.__name__})]")
    assert not problems, "\n".join(problems)


def test_the_public_endpoints_are_exactly_the_allowed_ones():
    known = {(method, route.path) for method, route in _routes()}
    assert PUBLIC_ENDPOINTS <= known, PUBLIC_ENDPOINTS - known
    paths = {path for _, path in PUBLIC_ENDPOINTS}
    assert paths == {
        "/health",
        "/meta/tools",
        "/agents",
        "/files/{key:path}",
        "/auth/signup",
        "/auth/login",
        "/auth/logout",
        "/auth/me",
        "/auth/guest",
    }


def test_without_a_session_every_protected_endpoint_answers_401(client):
    for method, route in _routes():
        if (method, route.path) in PUBLIC_ENDPOINTS:
            continue
        url = re.sub(r"\{(\w+)(?::\w+)?\}", MADE_UP, route.path)
        response = client.request(method, url, json={})
        assert response.status_code == 401, f"{method} {route.path}: {response.status_code}"
        assert response.json() == {"detail": "Log in to continue."}
    # The public ones still answer.
    assert client.get("/health").status_code == 200
    assert client.get("/meta/tools").status_code == 200
    assert client.get("/agents").status_code == 200


# --- membership: someone else's things answer 404, as if they did not exist ---------


@pytest.fixture
def world(client, engine):
    """Two people; the first owns a workspace holding a project with one of everything."""
    owner = signup(client, "owner@example.com", "Olive Owner")
    other = signup(client, "other@example.com", "Oscar Other")
    workspace_id = owner["workspace"]["id"]
    with Session(engine) as s:
        ids = mini_set(s)
        pid = ids["project_id"]
        project = s.get(Project, pid)
        project.workspace_id = workspace_id
        s.add(project)
        rule = s.exec(select(Rule).where(Rule.project_id == pid)).first()
        run = Run(project_id=pid, status="finished")
        finding = Finding(project_id=pid, author_id="Sam", title="Check W2", rule_id=rule.id)
        notice = Notice(project_id=pid, to_discipline="structural", subject="W2", body="Please")
        measurement = Measurement(project_id=pid, sheet_revision_id=ids["a101"], value=1.0)
        lesson = Lesson(workspace_id=workspace_id, project_id=pid, title="L", body="B")
        # The company library: a company-wide document and two linked entities.
        document = CompanyDocument(
            workspace_id=workspace_id, blob_url="local://x/qa.md", file_name="qa.md"
        )
        window = CompanyEntity(workspace_id=workspace_id, type="element_type", name="Window",
                               key="window")  # fmt: skip
        standard = CompanyEntity(workspace_id=workspace_id, type="standard", name="AS 1288",
                                 key="as 1288")  # fmt: skip
        s.add_all([run, finding, notice, measurement, lesson, document, window, standard])
        s.flush()
        relation = CompanyRelation(workspace_id=workspace_id, source_id=standard.id,
                                   target_id=window.id, type="applies_to")  # fmt: skip
        s.add(relation)
        # What the Company agent learned from a past review: a pattern and a comment.
        pattern = ReviewPattern(workspace_id=workspace_id, title="Tags missing from the schedule")
        s.add(pattern)
        s.flush()
        comment = ReviewComment(workspace_id=workspace_id, document_id=document.id,
                                text="W5 not in schedule.", reviewer="Certifier",
                                pattern_id=pattern.id)  # fmt: skip
        s.add(comment)
        s.commit()
        element = s.get(Element, ids["d4"])
        found = {
            "workspace_id": workspace_id,
            "project_id": pid,
            "revision_id": ids["a101"],
            "document_id": next(iter(ids["builder"].docs.values())).id,
            "element_id": element.id,
            "sheet_id": s.exec(select(Sheet.id).where(Sheet.project_id == pid)).first(),
            "finding_id": finding.id,
            "rule_id": rule.id,
            "rule_list_id": s.exec(select(RuleList.id).where(RuleList.project_id == pid)).first(),
            "notice_id": notice.id,
            "run_id": run.id,
            "measurement_id": measurement.id,
            "lesson_id": lesson.id,
            "company_document_id": document.id,
            "entity_id": window.id,
            "relation_id": relation.id,
            "review_pattern_id": pattern.id,
            "review_comment_id": comment.id,
            "agent_id": "architecture",
        }
    return {"owner": bearer(owner["token"]), "other": bearer(other["token"]), "ids": found}


def test_another_persons_things_answer_404_on_every_endpoint(client, world):
    checked = set()
    for method, route in _routes():
        params = [p for p in _path_params(route) if p not in NOT_RESOURCES]
        if (method, route.path) in PUBLIC_ENDPOINTS or not params:
            continue
        theirs = route.path.format(**world["ids"])
        made_up = route.path.format(**{**world["ids"], **{p: MADE_UP for p in params}})
        answer = client.request(method, theirs, json={}, headers=world["other"])
        missing = client.request(method, made_up, json={}, headers=world["other"])
        where = f"{method} {route.path}"
        assert answer.status_code == 404, f"{where}: {answer.status_code} {answer.text}"
        # Exactly what an id that does not exist gets: nothing is given away.
        assert answer.json() == missing.json(), where
        checked.update(params)
    assert checked == set(RESOLVERS), "every kind of id was tried"


def test_the_owner_can_read_everything_the_other_person_cannot(client, world):
    for method, route in _routes():
        params = _path_params(route)
        if method != "GET" or not params or (method, route.path) in PUBLIC_ENDPOINTS:
            continue
        url = route.path.format(**world["ids"])
        response = client.get(url, headers=world["owner"])
        assert response.status_code not in (401, 403, 404), f"GET {route.path}: {response.text}"


def test_ids_in_bodies_and_queries_are_checked_too(client, world):
    ids, other = world["ids"], world["other"]
    # A project or demo copy in someone else's workspace.
    into = {"name": "Mine now", "workspace_id": ids["workspace_id"]}
    assert client.post("/projects", json=into, headers=other).status_code == 404
    assert client.post("/projects/demo", json=into, headers=other).status_code == 404
    # Aligning someone else's sheets.
    align = {"base_id": ids["revision_id"], "other_id": ids["revision_id"]}
    assert client.post("/alignments", json=align, headers=other).status_code == 404
    # Counting someone else's rules.
    assert client.get(f"/agents?project_id={ids['project_id']}", headers=other).status_code == 404
    assert client.get(f"/agents?project_id={ids['project_id']}").status_code == 401
    assert (
        client.get(
            f"/agents/architecture?project_id={ids['project_id']}", headers=other
        ).status_code
        == 404
    )
    owner_view = client.get(f"/agents?project_id={ids['project_id']}", headers=world["owner"])
    assert owner_view.status_code == 200
    assert any(agent["rule_count"] for agent in owner_view.json())


def test_a_new_project_joins_the_persons_first_workspace(client, world):
    made = client.post("/projects", json={"name": "House"}, headers=world["other"])
    assert made.status_code == 200
    me = client.get("/auth/me", headers=world["other"]).json()
    assert made.json()["workspace_id"] == me["workspaces"][0]["id"]
    # The owner cannot open it; its creator can.
    url = f"/projects/{made.json()['id']}"
    assert client.get(url, headers=world["owner"]).status_code == 404
    assert client.get(url, headers=world["other"]).status_code == 200


def test_a_workspace_lists_only_for_its_members(client, world):
    url = f"/workspaces/{world['ids']['workspace_id']}"
    assert client.get(url, headers=world["owner"]).status_code == 200
    assert client.get(url, headers=world["other"]).status_code == 404
    assert client.get(url + "/dashboard", headers=world["other"]).status_code == 404


# --- the chat stream ----------------------------------------------------------------


def _stream_body(project_id: str) -> dict:
    return {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "m1", "role": "user", "content": "what is on A-101?"}],
        "tools": [],
        "context": [{"description": "canvas_state", "value": json.dumps({})}],
        "forwardedProps": {"projectId": project_id, "visitorId": "v1", "displayName": ""},
    }


def test_the_chat_stream_needs_a_session_and_a_project_of_ones_own(client, world):
    body = _stream_body(world["ids"]["project_id"])
    url = "/agents/coordinator/run"
    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json=body, headers=world["other"]).status_code == 404
    with client.stream("POST", url, json=body, headers=world["owner"]) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        text = "".join(response.iter_text())
    events = [json.loads(line[6:]) for line in text.split("\n\n") if line.startswith("data: ")]
    assert events[0]["type"] == "RUN_STARTED" and events[-1]["type"] == "RUN_FINISHED"
