"""The company knowledge base over HTTP: library, graph, review, switches, delete, membership."""

import time

import pytest
from sqlmodel import Session, select

from company.demo_pack import DEMO_FILES
from index.models import (
    CompanyDocument,
    CompanyEntity,
    KnowledgeChunk,
    ProjectSourceSetting,
    Rule,
    RuleList,
)
from tests import auth_support, company_support, g_support
from tests.auth_support import bearer, signup
from tests.company_support import demo_file, xlsx_bytes

engine = g_support.engine  # the shared temp-database fixture
auth_on = auth_support.auth_on
client = auth_support.client
files_in_tmp = company_support.files_in_tmp

# A checklist from the demo pack and a workbook made here (a spreadsheet of requirements).
LIBRARY = {"office-qa-checklist.md": None, "windows.xlsx": xlsx_bytes()}
DEMO = sorted(name for name, _kind in DEMO_FILES)


def _add(client, headers, workspace_id, name, data=None, kind=None):
    upload = client.post(
        "/uploads", files={"file": (name, data if data is not None else demo_file(name))},
        headers=headers,
    )  # fmt: skip
    assert upload.status_code == 200, upload.text
    body = {"blob_url": upload.json()["blob_url"], "file_name": name}
    if kind:
        body["kind"] = kind
    made = client.post(f"/workspaces/{workspace_id}/company-documents", json=body, headers=headers)
    assert made.status_code == 200, made.text
    return made.json()


def _wait(client, headers, workspace_id, seconds=30.0):
    deadline = time.monotonic() + seconds
    while True:
        docs = client.get(f"/workspaces/{workspace_id}/company-documents", headers=headers).json()
        if all(d["status"] in ("ready", "failed") for d in docs) or time.monotonic() > deadline:
            return docs
        time.sleep(0.05)


@pytest.fixture
def library(files_in_tmp, client):
    """An owner whose workspace has a checklist and a workbook processed, and another person."""
    owner = signup(client, "owner@example.com", "Olive Owner")
    other = signup(client, "other@example.com", "Oscar Other")
    headers, workspace_id = bearer(owner["token"]), owner["workspace"]["id"]
    added = {name: _add(client, headers, workspace_id, name, data) for name, data in LIBRARY.items()}
    assert {d["status"] for d in added.values()} == {"queued"}
    docs = {d["file_name"]: d for d in _wait(client, headers, workspace_id)}
    return {
        "headers": headers,
        "workspace_id": workspace_id,
        "docs": docs,
        "other": bearer(other["token"]),
        "other_workspace_id": other["workspace"]["id"],
    }


def _graph(client, lib, query=""):
    url = f"/workspaces/{lib['workspace_id']}/company-graph{query}"
    response = client.get(url, headers=lib["headers"])
    assert response.status_code == 200, response.text
    return response.json()


def _node(client, lib, name, type_=None):
    query = f"?q={name}" + (f"&types={type_}" if type_ else "")
    return next(n for n in _graph(client, lib, query)["nodes"] if n["name"] == name)


def test_the_library_lists_processed_documents_with_their_counts(client, library):
    docs = library["docs"]
    assert [d["status"] for d in docs.values()] == ["ready"] * 2
    assert {name: d["kind"] for name, d in docs.items()} == {
        "office-qa-checklist.md": "standard",
        "windows.xlsx": "spreadsheet",
    }
    qa = docs["office-qa-checklist.md"]
    assert qa["rule_count"] == 10 and qa["entity_count"] > 15 and qa["relation_count"] > 15
    assert qa["uploaded_by_name"] == "Olive Owner" and qa["project_id"] is None
    assert qa["extraction"]["mode"] == "structural" and qa["processed_at"]
    assert docs["windows.xlsx"]["row_count"] >= 2
    assert docs["windows.xlsx"]["page_count"] == 2
    assert all(d["used_by_projects"] == 0 for d in docs.values())  # no project yet
    headers = library["headers"]
    client.post("/projects", json={"name": "House"}, headers=headers)
    listed = client.get(f"/workspaces/{library['workspace_id']}/company-documents", headers=headers)
    assert [d["used_by_projects"] for d in listed.json()] == [1, 1]

    detail = client.get(
        f"/company-documents/{docs['windows.xlsx']['id']}", headers=headers
    )
    body = detail.json()
    assert [p["title"] for p in body["pages"]] == ["Windows", "Suppliers"]
    assert body["tables"][0]["headers"][:2] == ["Type", "Maker"]
    assert body["pages"][0]["lines"][0].startswith("Type: WT-01; Maker: Northgate (made-up)")

    bad = client.post(
        f"/workspaces/{library['workspace_id']}/company-documents",
        json={"blob_url": "local://x/a.exe", "file_name": "a.exe"},
        headers=headers,
    )
    assert bad.status_code == 400 and "Excel (.xlsx)" in bad.json()["detail"]
    assert (
        client.post("/uploads", files={"file": ("a.exe", b"x")}, headers=headers).status_code == 400
    )


def test_the_graph_view_filters_focuses_and_cuts(client, library):
    graph = _graph(client, library)
    counts = [n["mention_count"] for n in graph["nodes"]]
    assert counts == sorted(counts, reverse=True) and len(graph["nodes"]) > 10
    shown = {n["id"] for n in graph["nodes"]}
    assert all(e["source"] in shown and e["target"] in shown for e in graph["edges"])
    assert not graph["truncated"]

    clauses = _graph(client, library, "?types=clause")
    assert clauses["nodes"] and {n["type"] for n in clauses["nodes"]} == {"clause"}
    cut = _graph(client, library, "?limit=5")
    assert len(cut["nodes"]) == 5 and cut["truncated"]

    window = _node(client, library, "Window", "element_type")
    near = _graph(client, library, f"?focus={window['id']}")
    far = _graph(client, library, f"?focus={window['id']}&hops=2")
    assert near["nodes"][0]["id"] == window["id"]
    assert len(far["nodes"]) >= len(near["nodes"]) > 1

    url = f"/workspaces/{library['workspace_id']}/company-graph"
    headers = library["headers"]
    assert client.get(url + "?types=gizmo", headers=headers).status_code == 422
    assert client.get(url + "?hops=3", headers=headers).status_code == 422
    assert client.get(url + "?focus=" + "0" * 32, headers=headers).status_code == 404


def test_the_entity_panel_shows_quotes_relations_and_projects(client, library, engine):
    headers = library["headers"]
    project = client.post("/projects", json={"name": "12 Example St"}, headers=headers).json()
    with Session(engine) as s:  # a drawing chunk that names windows
        s.add(KnowledgeChunk(workspace_id=library["workspace_id"], project_id=project["id"],
                             source_kind="element", source_id="e1",
                             text="A-501 window schedule, row W3: window 1200 wide"))  # fmt: skip
        s.commit()
    window = _node(client, library, "Window", "element_type")
    panel = client.get(f"/company-entities/{window['id']}", headers=headers).json()
    assert panel["type"] == "element_type" and panel["key"] == "window"
    assert {m["file_name"] for m in panel["mentions"]} == {"office-qa-checklist.md"}
    assert all(m["quote"] and m["page"] >= 1 and m["line"] >= 1 for m in panel["mentions"])
    assert panel["relations"] and all(r["other"]["name"] for r in panel["relations"])
    assert panel["projects"] == [{"id": project["id"], "name": "12 Example St"}]


def test_people_confirm_reject_rename_merge_and_relate(client, library):
    headers, ws = library["headers"], library["workspace_id"]
    review = client.get(f"/workspaces/{ws}/company-review?limit=5", headers=headers).json()
    assert len(review["entities"]) == 5 and review["total"] > 10
    counts = [e["mention_count"] for e in review["entities"]]
    assert counts == sorted(counts, reverse=True)
    assert review["entities"][0]["mentions"][0]["quote"]
    relation = review["relations"][0]
    assert relation["source_entity"]["name"] and relation["mention_count"] >= 1

    window = _node(client, library, "Window", "element_type")
    stair = _node(client, library, "Door", "element_type")
    decided = client.post(
        f"/workspaces/{ws}/company-review",
        json={"confirm": [window["id"], relation["id"]], "reject": [stair["id"], "0" * 32]},
        headers=headers,
    ).json()
    assert decided == {"confirmed": 2, "rejected": 1, "not_found": 1}
    after = client.get(f"/workspaces/{ws}/company-review", headers=headers).json()
    assert after["total"] < review["total"]
    assert stair["id"] not in {n["id"] for n in _graph(client, library)["nodes"]}  # hidden
    assert stair["id"] in {n["id"] for n in _graph(client, library, "?status=rejected")["nodes"]}
    both = {"confirm": [window["id"]], "reject": [window["id"]]}
    assert (
        client.post(f"/workspaces/{ws}/company-review", json=both, headers=headers).status_code
        == 400
    )

    made = client.post(f"/workspaces/{ws}/company-entities",
                       json={"type": "term", "name": "Set-down", "description": "A step down."},
                       headers=headers)  # fmt: skip
    assert made.status_code == 200
    term = made.json()
    assert (term["status"], term["origin"], term["confidence"]) == ("confirmed", "person", 1.0)
    again = client.post(f"/workspaces/{ws}/company-entities",
                        json={"type": "term", "name": "set-down"}, headers=headers)  # fmt: skip
    assert again.status_code == 409

    renamed = client.patch(f"/company-entities/{term['id']}", json={"name": "Wet area set-down"},
                           headers=headers).json()  # fmt: skip
    assert renamed["name"] == "Wet area set-down" and renamed["aliases"] == ["Set-down"]
    clash = client.patch(
        f"/company-entities/{term['id']}",
        json={"name": "Wet area", "type": "element_type"},
        headers=headers,
    )
    assert clash.status_code == 409 and "Merge" in clash.json()["detail"]

    linked = client.post(f"/workspaces/{ws}/company-relations",
                         json={"source_id": term["id"], "type": "related_to",
                               "target_id": window["id"]}, headers=headers)  # fmt: skip
    assert linked.status_code == 200
    rel = linked.json()
    assert (rel["status"], rel["origin"], rel["target_entity"]["name"]) == (
        "confirmed", "person", "Window",
    )  # fmt: skip
    rejected = client.patch(f"/company-relations/{rel['id']}", json={"status": "rejected"},
                            headers=headers).json()  # fmt: skip
    assert rejected["status"] == "rejected"
    assert client.delete(f"/company-relations/{rel['id']}", headers=headers).json() == {
        "deleted": rel["id"]
    }
    assert client.get(f"/company-relations/{rel['id']}", headers=headers).status_code in (404, 405)
    self_link = {"source_id": term["id"], "type": "related_to", "target_id": term["id"]}
    assert client.post(f"/workspaces/{ws}/company-relations", json=self_link,
                       headers=headers).status_code == 400  # fmt: skip

    wet = _node(client, library, "Wet area", "element_type")
    merged = client.patch(f"/company-entities/{term['id']}", json={"merge_into": wet["id"]},
                          headers=headers).json()  # fmt: skip
    assert merged["id"] == wet["id"] and "Wet area set-down" in merged["aliases"]
    old = client.get(f"/company-entities/{term['id']}", headers=headers).json()
    assert old["merged_into"] == wet["id"]
    assert client.patch(f"/company-entities/{term['id']}", json={"status": "confirmed"},
                        headers=headers).status_code == 409  # fmt: skip
    assert client.patch(f"/company-entities/{wet['id']}", json={"merge_into": wet["id"]},
                        headers=headers).status_code == 400  # fmt: skip


def test_a_project_switches_company_sources_off(client, library, engine):
    headers, ws = library["headers"], library["workspace_id"]
    project = client.post("/projects", json={"name": "House"}, headers=headers).json()
    sources = client.get(f"/projects/{project['id']}/company-sources", headers=headers).json()
    assert len(sources) == 2 and all(s["enabled"] for s in sources)
    qa = library["docs"]["office-qa-checklist.md"]["id"]
    switched = client.put(f"/projects/{project['id']}/company-sources/{qa}",
                          json={"enabled": False}, headers=headers)  # fmt: skip
    assert switched.status_code == 200
    assert {s["id"]: s["enabled"] for s in switched.json()}[qa] is False
    listed = client.get(f"/workspaces/{ws}/company-documents", headers=headers).json()
    assert {d["id"]: d["used_by_projects"] for d in listed}[qa] == 0
    with Session(engine) as s:
        setting = s.get(ProjectSourceSetting, (project["id"], qa))
        assert setting is not None and setting.enabled is False
    on = client.put(f"/projects/{project['id']}/company-sources/{qa}", json={"enabled": True},
                    headers=headers)  # fmt: skip
    assert {s["id"]: s["enabled"] for s in on.json()}[qa] is True

    # A project's own upload is not a company source; another person's document is not found.
    own = client.post(f"/projects/{project['id']}/company-documents",
                      json={"blob_url": _blob(client, headers), "file_name": "own.md"},
                      headers=headers)  # fmt: skip
    assert own.status_code == 200 and own.json()["rule_list"] is not None
    own_id = own.json()["company_document"]["id"]
    assert own.json()["company_document"]["project_id"] == project["id"]
    assert client.put(f"/projects/{project['id']}/company-sources/{own_id}",
                      json={"enabled": False}, headers=headers).status_code == 404  # fmt: skip
    listed = client.get(f"/workspaces/{ws}/company-documents", headers=headers).json()
    assert {d["id"]: d["project_name"] for d in listed}[own_id] == "House"


def _blob(client, headers, name="own.md", data=b"1. Every door shall be numbered.\n"):
    return client.post("/uploads", files={"file": (name, data)}, headers=headers).json()["blob_url"]


def test_retry_change_of_kind_and_delete(client, library, engine):
    headers, ws = library["headers"], library["workspace_id"]
    qa = library["docs"]["office-qa-checklist.md"]["id"]
    with Session(engine) as s:
        doc = s.get(CompanyDocument, qa)
        doc.status = "extracting"
        s.add(doc)
        s.commit()
    for method, url, body in (
        ("POST", f"/company-documents/{qa}/retry", None),
        ("PATCH", f"/company-documents/{qa}", {"kind": "other"}),
        ("DELETE", f"/company-documents/{qa}", None),
    ):
        assert client.request(method, url, json=body, headers=headers).status_code == 409
    with Session(engine) as s:
        doc = s.get(CompanyDocument, qa)
        doc.status = "failed"
        s.add(doc)
        s.commit()
    retried = client.post(f"/company-documents/{qa}/retry", headers=headers).json()
    assert retried["status"] in ("queued", "reading", "extracting", "ready")
    assert {d["id"]: d["status"] for d in _wait(client, headers, ws)}[qa] == "ready"

    notes = library["docs"]["windows.xlsx"]["id"]
    same = client.patch(f"/company-documents/{notes}", json={"kind": "spreadsheet"},
                        headers=headers).json()  # fmt: skip
    assert same["status"] == "ready"  # nothing changed, nothing re-run
    changed = client.patch(f"/company-documents/{notes}", json={"kind": "other"},
                           headers=headers).json()  # fmt: skip
    assert changed["kind"] == "other" and changed["extraction"]["kind_given"] is True
    final = {d["id"]: d for d in _wait(client, headers, ws)}[notes]
    assert (final["status"], final["kind"]) == ("ready", "other")

    # Delete: confirm one rule and one entity only this checklist backs, and switch it off.
    project = client.post("/projects", json={"name": "House"}, headers=headers).json()
    client.put(f"/projects/{project['id']}/company-sources/{qa}", json={"enabled": False},
               headers=headers)  # fmt: skip
    title = _node(client, library, "Office QA checklist QA-04 (made-up)", "standard")
    client.post(f"/workspaces/{ws}/company-review", json={"confirm": [title["id"]]},
                headers=headers)  # fmt: skip
    with Session(engine) as s:
        rule = s.exec(select(Rule).where(Rule.source_document_id == qa)).first()
        rule.confirmed = True
        s.add(rule)
        s.commit()
        kept_rule = rule.id
    gone = client.delete(f"/company-documents/{qa}", headers=headers).json()
    assert gone["deleted"] == qa and gone["chunks"] > 0
    assert (gone["rules_deleted"], gone["rules_kept"]) == (9, 1)
    assert gone["entities"] > 0 and gone["relations"] > 0
    assert client.get(f"/company-documents/{qa}", headers=headers).status_code == 404
    with Session(engine) as s:
        assert s.exec(select(KnowledgeChunk).where(KnowledgeChunk.source_id == qa)).all() == []
        assert s.get(Rule, kept_rule).source_quote  # the confirmed rule keeps its quote
        assert s.exec(select(RuleList).where(RuleList.key == f"company-{qa}")).one()
        assert s.exec(select(ProjectSourceSetting)).all() == []
        kept = s.get(CompanyEntity, title["id"])
        assert kept is not None and kept.status == "confirmed" and kept.mention_count == 0
        clauses = s.exec(select(CompanyEntity).where(CompanyEntity.type == "clause")).all()
        assert clauses == []  # only the checklist backed them
        assert s.exec(select(CompanyEntity).where(CompanyEntity.key == "window")).first() is None


def test_another_persons_company_knowledge_is_not_found(client, library):
    other, mine = library["other"], library["headers"]
    qa = library["docs"]["office-qa-checklist.md"]["id"]
    lintel = _node(client, library, "Window", "element_type")
    ws = library["workspace_id"]
    for method, url, body in (
        ("GET", f"/workspaces/{ws}/company-documents", None),
        ("GET", f"/workspaces/{ws}/company-graph", None),
        ("GET", f"/workspaces/{ws}/company-review", None),
        ("GET", f"/company-documents/{qa}", None),
        ("DELETE", f"/company-documents/{qa}", None),
        ("GET", f"/company-entities/{lintel['id']}", None),
        ("PATCH", f"/company-entities/{lintel['id']}", {"status": "rejected"}),
    ):
        response = client.request(method, url, json=body, headers=other)
        assert response.status_code == 404, f"{method} {url}"
    # Their own project cannot switch my document, nor relate my entities.
    project = client.post("/projects", json={"name": "Theirs"}, headers=other).json()
    url = f"/projects/{project['id']}/company-sources/{qa}"
    assert client.put(url, json={"enabled": False}, headers=other).status_code == 404
    theirs = library["other_workspace_id"]
    relate = {"source_id": lintel["id"], "type": "related_to", "target_id": lintel["id"]}
    response = client.post(f"/workspaces/{theirs}/company-relations", json=relate, headers=other)
    assert response.status_code == 404
    # My library is untouched.
    assert client.get(f"/company-documents/{qa}", headers=mine).status_code == 200


def test_a_guest_starts_with_the_demo_company_pack(files_in_tmp, client):
    guest = client.post("/auth/guest")
    assert guest.status_code == 200, guest.text
    headers, ws = bearer(guest.json()["token"]), guest.json()["workspace"]["id"]
    docs = client.get(f"/workspaces/{ws}/company-documents", headers=headers).json()
    assert sorted(d["file_name"] for d in docs) == DEMO
    assert all(d["status"] == "ready" and d["extraction"]["demo"] is True for d in docs)
    requirements = [d for d in docs if d["group"] == "requirements"]
    past = [d for d in docs if d["group"] == "past_reviews"]
    assert len(requirements) == 2 and len(past) == 4
    assert all(d["entity_count"] > 0 and d["learned"]["checks_found"] > 0 for d in requirements)
    assert all(d["learned"]["comments_read"] > 0 and d["entity_count"] == 0 for d in past)
    graph = client.get(f"/workspaces/{ws}/company-graph", headers=headers).json()
    assert len(graph["nodes"]) > 40 and len(graph["edges"]) > 40  # the graph is internal now
    patterns = client.get(f"/workspaces/{ws}/review-patterns", headers=headers).json()
    assert len(patterns) >= 10 and patterns[0]["comment_count"] >= patterns[-1]["comment_count"]
    project = guest.json()["project"]["id"]
    sources = client.get(f"/projects/{project}/company-sources", headers=headers).json()
    assert len(sources) == 6 and all(s["enabled"] and s["used_by_projects"] == 1 for s in sources)
