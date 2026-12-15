"""Knowledge search over the company library: scope, opt-out, linked entities, graph view."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from index.models import CompanyEntity, CompanyRelation, Project
from knowledge.company_context import FindingCitations, company_context, search_company
from knowledge.graph import element_graph
from knowledge.search import knowledge_stats, search, workspace_documents
from tests import g_support
from tests.agent_company_support import (
    add_document,
    company_library,
    ensure_workspace,
    entity,
    set_status,
    switch,
)
from tests.g_support import Builder, mini_set

engine = g_support.engine  # the shared temp-database fixture

PRIVATE = b"""# Sibling notes

1. Every window in the sibling project shall be triple glazed.
"""


@pytest.fixture
def practices(engine) -> dict:
    # w1: the mini set (p1), a sibling (p2) with an upload of its own, and the
    # three-document library. w2: a stranger (p3) with the same library.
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
        out["w1"] = company_library(s, "w1")
        out["w2"] = company_library(s, "w2")
        out["private"] = add_document(s, "w1", "sibling.md", PRIVATE, "standard", project_id=p2.id)
        s.commit()
    return out


def _documents(answer: dict) -> set[str]:
    return {h["source_id"] for h in answer["hits"] if h["source_kind"] == "company_document"}


def test_a_project_search_reads_its_library_never_another_workspace_or_project(engine, practices):
    w1, w2 = practices["w1"], practices["w2"]
    with Session(engine) as s:
        for query in ("window schedule", "lintel not resized", "TD-14 lintel", "triple glazed"):
            for options in ({}, {"mode": "keyword"}, {"mode": "semantic"}, {"expand": False}):
                p1 = search(s, query, project_id=practices["p1"], limit=50, **options)
                assert _documents(p1) <= set(w1.values()), (query, options)
                p3 = search(s, query, project_id=practices["p3"], limit=50, **options)
                assert _documents(p3) <= set(w2.values()), (query, options)
        assert w1["qa"] in _documents(search(s, "window schedule", project_id=practices["p1"]))
        # The sibling's own upload is its own: p1 never sees it, p2 does.
        assert practices["private"] not in _documents(
            search(s, "triple glazed", project_id=practices["p1"], limit=50)
        )
        assert practices["private"] in _documents(
            search(s, "triple glazed", project_id=practices["p2"])
        )
        # The workspace's own search (the company library page) sees all of w1.
        wide = search(s, "window", workspace_id="w1", limit=50)
        assert _documents(wide) <= set(w1.values()) | {practices["private"]}
        assert not _documents(wide) & set(w2.values())
        # The entities linked to a hit are the hit's own workspace's.
        for hit in search(s, "window schedule", project_id=practices["p3"])["hits"]:
            for found in hit["entities"]:
                assert s.get(CompanyEntity, found["id"]).workspace_id == "w2"
        assert knowledge_stats(s, project_id=practices["p1"])["documents"] == 3
        assert knowledge_stats(s, project_id=practices["p2"])["documents"] == 4
        assert knowledge_stats(s, workspace_id="w1")["documents"] == 4
        listed = workspace_documents(s, "w1")
        assert {d["id"] for d in listed} == set(w1.values()) | {practices["private"]}
        assert {d["project_name"] for d in listed} == {None, "Sibling"}


def test_switched_off_sources_never_appear_to_that_project(engine, practices):
    p1, p2, qa = practices["p1"], practices["p2"], practices["w1"]["qa"]
    with Session(engine) as s:
        switch(s, p1, qa, enabled=False)
        s.commit()
        for options in ({}, {"mode": "keyword"}, {"mode": "semantic"}, {"kinds": None}):
            assert qa not in _documents(search(s, "window schedule", project_id=p1, **options))
        assert qa in _documents(search(s, "window schedule", project_id=p2))
        assert knowledge_stats(s, project_id=p1)["documents"] == 2

        answer = search_company(s, p1, "every window tag shall appear in the window schedule")
        assert all(p["document"] != "qa.md" for p in answer["result"]["passages"])
        assert all(h["meta"].get("file_name") != "qa.md" for h in answer["cited"] if "meta" in h)
        # An entity only qa.md backs is gone; one other documents back stays.
        names = _context_names(s, p1, "W1")
        assert "Office QA checklist QA-04, clause 1" not in names
        assert {"Window", "TD-21 Window head flashing"} <= names
        assert "Office QA checklist QA-04, clause 1" in _context_names(s, p2, "W1")
        cited = FindingCitations(s, p1).for_kinds({"window"})
        assert [c["entity_type"] for c in cited] == ["issue_pattern"]
        assert all(c["document_id"] != qa for c in cited)


def _context_names(s: Session, project_id: str, subject: str) -> set[str]:
    result = company_context(s, project_id, subject)["result"]
    groups = ("matched", "requirements", "standards", "details", "products", "past_issues")
    return {item["name"] for g in groups for item in result[g]} | {
        item["name"] for item in result["other"]
    }


def test_a_passage_links_the_entities_it_mentions_and_one_hop_of_relations(engine, practices):
    with Session(engine) as s:
        answer = search(s, "every window tag in the window schedule", project_id=practices["p1"])
        hit = next(h for h in answer["hits"] if h["title"] == "qa.md, line 3")
        names = {e["name"]: e for e in hit["entities"]}
        assert {"Office QA checklist QA-04, clause 1", "Window"} <= set(names)
        assert names["Window"]["type"] == "element_type"
        assert names["Window"]["status"] == "proposed" and names["Window"]["confirmed"] is False
        assert 1 <= len(hit["related"]) <= 6
        # The relations this very line backs come first.
        backed = {
            ("Office QA checklist QA-04, clause 1", "requires", "Window"),
            ("Office QA checklist QA-04, clause 1", "part_of", "Office QA checklist QA-04"),
            ("Office QA checklist QA-04", "applies_to", "Window"),
        }
        first = [(r["source"]["name"], r["type"], r["target"]["name"]) for r in hit["related"][:3]]
        assert set(first) == backed
        # Hits that are not company passages are left as they were.
        other = search(s, "W1", project_id=practices["p1"], kinds=["element"])
        assert all("entities" not in h for h in other["hits"])
        bare = search(s, "window schedule", project_id=practices["p1"], link_entities=False)
        assert all("entities" not in h for h in bare["hits"])


def test_rejected_entities_and_relations_never_appear_and_none_is_marked_unconfirmed(
    engine, practices
):
    p1 = practices["p1"]
    with Session(engine) as s:
        clause = entity(s, "w1", "clause", "Office QA checklist QA-04, clause 1")
        window = entity(s, "w1", "element_type", "Window")
        detail = entity(s, "w1", "detail", "TD-21")
        set_status(s, clause, "rejected")
        set_status(s, window, "confirmed")
        link = s.exec(
            select(CompanyRelation).where(
                CompanyRelation.source_id == detail.id, CompanyRelation.target_id == window.id
            )
        ).one()
        set_status(s, link, "rejected")
        s.commit()

        hit = next(
            h
            for h in search(s, "every window tag in the window schedule", project_id=p1)["hits"]
            if h["title"] == "qa.md, line 3"
        )
        assert clause.id not in {e["id"] for e in hit["entities"]}
        shown = {e["id"]: e for e in hit["entities"]}
        assert shown[window.id]["status"] == "confirmed" and shown[window.id]["confirmed"]
        assert link.id not in {r["id"] for r in hit["related"]}

        result = company_context(s, p1, "W1")["result"]
        everything = [
            item
            for group in ("matched", "requirements", "standards", "details", "past_issues")
            for item in result[group]
        ]
        assert clause.id not in {item["id"] for item in everything}
        assert result["matched"][0]["id"] == window.id
        # TD-21 is no longer linked to windows; it is found only by its words now.
        td21 = next(item for item in result["details"] if item["id"] == detail.id)
        assert "status" not in td21 and td21["how"].startswith("names ")
        assert "unconfirmed" not in str(result)
        found = search_company(s, p1, "every window tag shall appear in the window schedule")
        listed = [e for p in found["result"]["passages"] for e in p["entities"]]
        assert clause.id not in {e["id"] for e in listed}
        assert all("status" not in e for e in listed)
        assert "unconfirmed" not in str(found["result"])
        assert clause.id not in {
            c["entity_id"] for c in FindingCitations(s, p1).for_kinds({"window"})
        }

        # A merged entity is hidden too.
        set_status(s, detail, "proposed")
        detail.merged_into = window.id
        s.add(detail)
        s.commit()
        assert detail.id not in {i["id"] for i in company_context(s, p1, "W1")["result"]["details"]}


def test_the_element_graph_shows_company_knowledge_as_its_own_node_kind(engine, practices):
    p1, ids = practices["p1"], practices["ids"]
    with Session(engine) as s:
        graph = element_graph(s, p1, tag="W1")
        company = {n["id"]: n for n in graph["nodes"] if n["kind"] == "company_entity"}
        window = entity(s, "w1", "element_type", "Window")
        assert window.id in company
        node = company[window.id]
        assert (node["entity_type"], node["status"], node["label"]) == (
            "element_type",
            "proposed",
            "Window",
        )
        assert node["sub_label"] == "element type in your company knowledge"
        assert node["sheet_revision_id"] is None
        types = {n["entity_type"] for n in company.values()}
        assert {"detail", "issue_pattern"} <= types
        edges = graph["edges"]
        assert any(
            e["from"] == ids["row_w1"] and e["to"] == window.id and e["relation"] == "is_a"
            for e in edges
        )
        assert any(e["relation"] == "detail_for" and e["to"] == window.id for e in edges)
        assert all(e["from"] in {n["id"] for n in graph["nodes"]} for e in edges)
        assert len(company) <= 12
        # Other node kinds are unchanged; the company layer can be left out.
        assert all("entity_type" not in n for n in graph["nodes"] if n["kind"] != "company_entity")
        plain = element_graph(s, p1, tag="W1", company=False)
        assert not [n for n in plain["nodes"] if n["kind"] == "company_entity"]

    from main import app

    with TestClient(app) as api:
        shown = api.get(f"/projects/{p1}/graph", params={"tag": "W1"}).json()
        assert any(n["kind"] == "company_entity" for n in shown["nodes"])


def test_a_project_in_no_workspace_has_no_company_graph(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        s.commit()
        pid = ids["project_id"]
        assert company_context(s, pid, "W1")["result"]["count"] == 0
        assert search_company(s, pid, "window")["result"]["passages"] == []
        assert not FindingCitations(s, pid)
        graph = element_graph(s, pid, tag="W1")
        assert not [n for n in graph["nodes"] if n["kind"] == "company_entity"]
