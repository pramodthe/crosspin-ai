"""Knowledge search: scope, ranking, graph expansion, and the endpoints around it."""

import pytest
from sqlmodel import Session

from index.models import KnowledgeChunk, Project, Workspace, new_id
from knowledge.embeddings import HASH_MODEL, embed
from knowledge.graph import path_text
from knowledge.indexing import rebuild_project
from knowledge.search import (
    _Candidates,
    _expand,
    _fuse,
    _Hit,
    knowledge_stats,
    resolve_scope,
    search,
)
from knowledge.text import identifiers, mentions, snippet, words
from tests import g_support
from tests.g_support import Builder, mini_set
from tests.test_knowledge_helpers import (  # noqa: F401  (api is a fixture)
    add_checklist,
    api_fixture,
    chat,
    load_set_a,
    new_project,
    new_workspace,
    search_hits,
)

engine = g_support.engine  # the shared temp-database fixture

KINDS = ("element", "company_document", "issue", "lesson")


def _chunk(s: Session, project: str | None, kind: str, text: str, workspace: str | None = None):
    s.add(
        KnowledgeChunk(
            project_id=project,
            workspace_id=workspace,
            source_kind=kind,
            source_id=new_id(),
            title=text[:60],
            text=text,
            meta={},
            embedding=embed([text])[0],
            embedding_model=HASH_MODEL,
        )
    )


def _practices(s: Session) -> None:
    # Workspace w1 holds p1 and p2; w2 holds p3; p4 is in no workspace. Every
    # project has one chunk of each kind, all about galvanised lintels.
    s.add(Workspace(id="w1", name="One"))
    s.add(Workspace(id="w2", name="Two"))
    s.flush()
    for project, workspace in (("p1", "w1"), ("p2", "w1"), ("p3", "w2"), ("p4", None)):
        s.add(Project(id=project, name=f"Project {project}", workspace_id=workspace))
        s.flush()
        for kind in KINDS:
            _chunk(s, project, kind, f"{project} {kind}: all lintels hot-dip galvanised", workspace)
    _chunk(s, None, "lesson", "w1 practice lesson: galvanised lintels", "w1")
    _chunk(s, None, "lesson", "w2 practice lesson: galvanised lintels", "w2")
    s.commit()


def _found(answer: dict) -> set[str]:
    return {" ".join(h["text"].split(":")[0].split()[:3]) for h in answer["hits"]}


# --- scope ------------------------------------------------------------------


def test_a_project_search_sees_its_project_and_its_workspaces_lessons(engine):
    with Session(engine) as s:
        _practices(s)
        own = {f"p1 {kind}" for kind in KINDS}
        shared = {"p2 lesson", "w1 practice lesson"}
        answer = search(s, "galvanised lintels", project_id="p1", limit=50)
        assert _found(answer) == own | shared
        # The other project of the workspace keeps its sheets, issues and its
        # own company uploads to itself (the company library is shared instead).
        assert {h["project_id"] for h in answer["hits"]} == {"p1", "p2", None}
        names = {h["project_id"]: h["project_name"] for h in answer["hits"]}
        assert names == {"p1": "Project p1", "p2": "Project p2", None: None}

        # A project in no workspace sees only itself.
        assert _found(search(s, "galvanised lintels", project_id="p4", limit=50)) == {
            f"p4 {kind}" for kind in KINDS
        }


def test_a_workspace_search_covers_its_projects_and_never_another_workspace(engine):
    with Session(engine) as s:
        _practices(s)
        w1 = search(s, "galvanised lintels", workspace_id="w1", limit=50)
        assert _found(w1) == {f"{p} {kind}" for p in ("p1", "p2") for kind in KINDS} | {
            "w1 practice lesson"
        }
        w2 = search(s, "galvanised lintels", workspace_id="w2", limit=50)
        assert _found(w2) == {f"p3 {kind}" for kind in KINDS} | {"w2 practice lesson"}
        # Whatever the mode, the kinds or the graph step, nothing crosses over.
        for options in (
            {"mode": "semantic"},
            {"mode": "keyword"},
            {"expand": False},
            {"kinds": ["lesson", "issue"]},
        ):
            hits = search(s, "galvanised lintels p3 w2", workspace_id="w1", limit=50, **options)
            assert hits["hits"] and all(h["project_id"] in ("p1", "p2", None) for h in hits["hits"])
            assert not any("p3" in h["text"] or "w2" in h["text"] for h in hits["hits"])

        stats = knowledge_stats(s, workspace_id="w1")
        assert stats["chunks"] == 9 and stats["chunks_by_kind"]["lesson"] == 3
        assert knowledge_stats(s, project_id="p1")["chunks"] == 6  # its own 4 and 2 lessons
        assert knowledge_stats(s, project_id="p4")["chunks_by_kind"] == dict.fromkeys(KINDS, 1)


def test_a_search_is_never_unscoped(engine):
    with Session(engine) as s:
        _practices(s)
        with pytest.raises(ValueError, match="project or a workspace"):
            search(s, "galvanised lintels")
        with pytest.raises(LookupError):
            search(s, "galvanised lintels", project_id="missing")
        with pytest.raises(LookupError):
            search(s, "galvanised lintels", workspace_id="missing")
        with pytest.raises(LookupError, match="not found in this workspace"):
            resolve_scope(s, workspace_id="w2", project_id="p1")
        with pytest.raises(ValueError, match="kinds"):
            search(s, "x", project_id="p1", kinds=["drawing"])
        with pytest.raises(ValueError, match="mode"):
            search(s, "x", project_id="p1", mode="fuzzy")
        empty = search(s, "   ", project_id="p1")
        assert empty["hits"] == [] and empty["graph"] == {"center": None, "nodes": [], "edges": []}
        assert search(s, "zebra crossing", project_id="p1")["hits"] == []


# --- ranking ----------------------------------------------------------------


def test_text_helpers_find_exact_tags_and_sheet_numbers():
    assert identifiers("Is w3 scheduled on A-501, like W3?") == ["A-501", "W3"]
    assert identifiers("the kitchen window") == []
    assert mentions("row W3: width 1200", "W3") and not mentions("row W30: width", "W3")
    assert mentions("see A-501", "a-501") and not mentions("see A-5011", "A-501")
    assert words("ALL LINTELS HOT-DIP GALVANISED") == [
        "all",
        "lintel",
        "hot-dip",
        "hot",
        "dip",
        "galvanis",
    ]
    long_text = "start " + "filler " * 200 + "the waterproofing note " + "tail " * 200
    cut = snippet(long_text, "waterproofing")
    assert len(cut) <= 420 and "waterproofing" in cut and cut.startswith("... ")


def test_an_exact_tag_in_the_question_ranks_its_own_element_first(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        rebuild_project(s, ids["project_id"])
        s.commit()
        for question in ("W2", "How wide is W2?", "is w2 the same size as the others"):
            hits = search(s, question, project_id=ids["project_id"])["hits"]
            assert [h["meta"].get("tag") for h in hits[:2]] == ["W2", "W2"], question
            assert {h["meta"]["type"] for h in hits[:2]} == {"schedule_row", "tag"}
            assert all(0.0 <= h["score"] <= 1.0 for h in hits)
            assert [h["score"] for h in hits] == sorted((h["score"] for h in hits), reverse=True)
        # W1 is named on three sheets, and twice in the lintel row that supports
        # it: W1's own tags and row still come before the row that mentions it.
        hits = search(s, "W1", project_id=ids["project_id"], expand=False)["hits"]
        assert [h["meta"].get("tag") for h in hits[:5]] == ["W1", "W1", "W1", "L1", "L1"]
        # Following the links keeps W1 itself on top and lets nothing unrelated in.
        hits = search(s, "W1", project_id=ids["project_id"])["hits"]
        assert [h["meta"].get("tag") for h in hits[:2]] == ["W1", "W1"]
        assert {h["meta"].get("tag") for h in hits[:5]} == {"W1", "L1"}
        # A sheet number works the same way.
        hits = search(s, "What is on A-501?", project_id=ids["project_id"], limit=3)["hits"]
        assert {h["sheet_number"] for h in hits} == {"A-501"}
        first = hits[0]
        assert set(first) == {
            "chunk_id",
            "source_kind",
            "source_id",
            "title",
            "text",
            "score",
            "via",
            "path",
            "project_id",
            "project_name",
            "sheet_revision_id",
            "sheet_number",
            "bbox_pt",
            "meta",
        }
        assert first["source_kind"] == "element" and len(first["bbox_pt"]) == 4
        assert first["meta"]["node_id"] == first["source_id"] and "bbox_pt" not in first["meta"]


def test_modes_kinds_limit_and_the_graph_step_can_be_chosen(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        rebuild_project(s, ids["project_id"])
        s.commit()
        pid = ids["project_id"]
        for mode in ("semantic", "keyword"):
            found = search(s, "window schedule", project_id=pid, mode=mode, expand=False)
            assert found["hits"] and {h["via"] for h in found["hits"]} == {mode}
        both = search(s, "window schedule", project_id=pid, expand=False)
        assert "hybrid" in {h["via"] for h in both["hits"]}
        assert "graph" not in {h["via"] for h in both["hits"]}
        assert both["embedding_provider"] == "hash" and both["query"] == "window schedule"
        assert len(search(s, "window schedule", project_id=pid, limit=3)["hits"]) == 3
        assert search(s, "window schedule", project_id=pid, kinds=["issue"])["hits"] == []


# --- graph expansion ----------------------------------------------------------


def _pantry_set(s: Session) -> str:
    # One window, W9, drawn in the pantry, scheduled on A-501 and supported by
    # lintel L9 on S-501. Only its tag's chunk has the word "pantry".
    b = Builder(s, name="Pantry", seed=False)
    plan = b.sheet("A-101", "architectural")
    schedules = b.sheet("A-501", "architectural")
    lintels = b.sheet("S-501", "structural")
    tag = b.el(plan, "tag", [400, 300, 430, 320], tag="W9", tag_kind="window", text="W9")
    b.el(plan, "note", [420, 340, 500, 360], text="PANTRY", kind="label")
    row = b.el(
        schedules,
        "schedule_row",
        [100, 150, 1100, 170],
        tag="W9",
        tag_kind="window",
        mark="W9",
        width_mm=777,
        schedule_kind="window",
    )
    lintel = b.el(
        lintels,
        "schedule_row",
        [100, 150, 1100, 170],
        tag="L9",
        tag_kind="lintel",
        mark="L9",
        span_mm=1100,
        schedule_kind="lintel",
    )
    b.link(tag, row, "scheduled_by")
    b.link(lintel, row, "supports", "named_in_row", cross=True)
    s.commit()
    rebuild_project(s, b.pid)
    s.commit()
    return b.pid


def test_links_of_the_best_hit_come_back_with_the_path_that_led_to_them(engine):
    with Session(engine) as s:
        pid = _pantry_set(s)
        # By text, the question finds the tag and nothing else.
        plain = search(s, "pantry", project_id=pid, expand=False)["hits"]
        assert [h["title"] for h in plain] == ["A-101 window tag W9"]
        answer = search(s, "pantry", project_id=pid)
        assert [h["title"] for h in answer["hits"]] == [
            "A-101 window tag W9",
            "A-501 window schedule, row W9",
            "S-501 lintel schedule, row L9",
        ]
        tag, row, lintel = answer["hits"]
        # The hit found by its text says so and stays ahead of what it led to.
        assert tag["via"] in ("hybrid", "keyword") and tag["path"] == []
        assert tag["score"] > row["score"] > lintel["score"] > 0
        # One link away: its schedule row.
        assert row["via"] == "graph" and row["path"] == [
            {"from_label": "W9 on A-101", "relation": "scheduled_by", "to_label": "W9 row on A-501"}
        ]
        # Two links away: the lintel that supports that row. Each step keeps
        # the relation's true direction (the lintel supports the row).
        assert lintel["via"] == "graph" and lintel["path"] == [
            {
                "from_label": "W9 on A-101",
                "relation": "scheduled_by",
                "to_label": "W9 row on A-501",
            },
            {
                "from_label": "L9 row on S-501",
                "relation": "supports",
                "to_label": "W9 row on A-501",
            },
        ]
        assert path_text(lintel["path"]) == (
            "W9 on A-101 → scheduled by → W9 row on A-501 ← supports ← L9 row on S-501"
        )
        # The answer's graph holds the hits, their sheets and the relations between them.
        graph = answer["graph"]
        nodes = {n["id"]: n for n in graph["nodes"]}
        assert {(n["kind"], n["label"]) for n in nodes.values()} == {
            ("element", "W9"),
            ("element", "L9"),
            ("sheet", "A-101"),
            ("sheet", "A-501"),
            ("sheet", "S-501"),
        }
        relations = {(e["from"], e["relation"], e["to"]) for e in graph["edges"]}
        assert (tag["source_id"], "scheduled_by", row["source_id"]) in relations
        assert (lintel["source_id"], "supports", row["source_id"]) in relations
        assert sum(1 for _f, rel, _t in relations if rel == "on_sheet") == 3
        assert all(e["from"] in nodes and e["to"] in nodes for e in graph["edges"])

        # Starting from the lintel: what it supports, then where that is drawn.
        hits = search(s, "lintel L9", project_id=pid)["hits"]
        assert hits[0]["title"] == "S-501 lintel schedule, row L9" and hits[0]["path"] == []
        reached = next(h for h in hits if h["title"] == "A-101 window tag W9")
        assert reached["via"] == "graph" and path_text(reached["path"]) == (
            "L9 row on S-501 → supports → W9 row on A-501 ← scheduled by ← W9 on A-101"
        )


def test_only_hits_the_search_is_sure_of_pass_their_score_along_links():
    def chunk(name: str, **meta) -> KnowledgeChunk:
        return KnowledgeChunk(
            id=name, source_kind="element", source_id=name, title=name, text=name, meta=meta
        )

    names = ["both", "meaning", "words", "named", "m2", "m3", "k2", "k3"]
    chunks = {n: chunk(n) for n in names}
    chunks["named"] = chunk("named", tag="W3")
    found = _Candidates(
        semantic=[("meaning", 0.9), ("both", 0.8), ("m2", 0.7), ("m3", 0.6), ("words", 0.5)],
        keyword=[("words", 9.0), ("k2", 8.0), ("both", 7.0), ("k3", 6.0), ("meaning", 5.0)],
        exact=[("named", 1, True), ("k3", 1, False)],
        chunks=chunks,
    )
    hits = {h.chunk.id: h for h in _fuse(found, HASH_MODEL, "hybrid", "W3 words")}
    # Near the top by meaning and by words alike, or named in the question: sure.
    assert hits["both"].sure and hits["named"].sure
    # First in one ranking but fifth in the other, or only mentioning W3: not sure.
    assert not hits["meaning"].sure and not hits["words"].sure and not hits["k3"].sure
    # With one ranking only, that ranking's leaders are the sure ones.
    alone = {h.chunk.id: h.sure for h in _fuse(found, HASH_MODEL, "semantic", "W3 words")}
    assert alone == {"meaning": True, "both": True, "m2": True, "m3": False, "words": False}

    # When none of the three best hits is sure, the graph is left alone and
    # the fused ranking comes back exactly as it was.
    unsure = [_Hit(chunks[n], score, "hybrid") for n, score in (("meaning", 0.9), ("words", 0.8))]
    out = _expand(None, None, unsure, None, None, limit=5)
    assert out == unsure and [h.score for h in out] == [0.9, 0.8]
    assert all(h.via == "hybrid" and h.path == [] for h in out)


def test_a_w3_question_reaches_lintel_l3s_schedule_row_on_the_sample_set(api):
    project_id = load_set_a(api)

    def l3_row(hits):
        return next(
            (
                h
                for h in hits
                if h["meta"].get("tag") == "L3" and h["meta"].get("type") == "schedule_row"
            ),
            None,
        )

    # Naming the window: its own tags and row lead, and the lintel row that
    # supports it comes before every element that is neither W3's nor L3's.
    hits = search_hits(api, project_id, "Which lintel is over window W3?")
    assert hits[0]["meta"].get("tag") == "W3"
    assert [h["meta"].get("tag") for h in hits[:5]].count("W3") == 3
    row = l3_row(hits)
    assert row is not None and hits.index(row) < 5 and row["sheet_number"] == "S-501"
    assert "opening width 1200 mm" in row["text"] and "location W3" in row["text"]
    plain = search_hits(api, project_id, "Which lintel is over window W3?", expand=False)
    assert hits.index(row) <= plain.index(l3_row(plain))  # the links never push it down

    # A question that names no tag: only the kitchen's window tag matches by
    # text; its schedule row and its lintel arrive along the links.
    answer = api.post(f"/projects/{project_id}/knowledge/search", json={"query": "kitchen"}).json()
    assert answer["hits"][0]["title"] == "A-101 window tag W3"
    by_title = {h["title"]: h for h in answer["hits"]}
    assert path_text(by_title["A-501 window schedule, row W3"]["path"]) == (
        "W3 on A-101 → scheduled by → W3 row on A-501"
    )
    lintel = l3_row(answer["hits"])
    assert lintel["via"] == "graph" and lintel["title"] == "S-501 lintel schedule, row L3"
    assert lintel["path"] == [
        {"from_label": "L3 row on S-501", "relation": "supports", "to_label": "W3 on A-101"}
    ]
    assert path_text(lintel["path"]) == "L3 row on S-501 → supports → W3 on A-101"
    assert by_title["A-501 window schedule, row W3"]["via"] == "graph"
    # Without the graph step the question finds the tag and nothing else.
    assert [h["title"] for h in search_hits(api, project_id, "kitchen", expand=False)] == [
        "A-101 window tag W3"
    ]
    labels = {n["label"] for n in answer["graph"]["nodes"]}
    assert {"W3", "L3", "A-101", "A-501", "S-501"} <= labels
    assert {e["relation"] for e in answer["graph"]["edges"]} >= {
        "scheduled_by",
        "supports",
        "on_sheet",
    }


# --- endpoints ----------------------------------------------------------------


def test_graph_endpoint_shows_what_a_tag_is_linked_to(api):
    project_id = load_set_a(api, rev_b=True)  # revision B raises the W3 / L3 issue
    graph = api.get(f"/projects/{project_id}/graph", params={"tag": "w3"}).json()
    nodes = {n["id"]: n for n in graph["nodes"]}
    center = nodes[graph["center"]]
    assert (center["kind"], center["label"], center["sub_label"]) == (
        "element",
        "W3",
        "window tag on A-101",
    )
    assert center["sheet_revision_id"] and len(center["bbox_pt"]) == 4
    assert set(center) == {
        "id",
        "kind",
        "label",
        "sub_label",
        "project_id",
        "sheet_revision_id",
        "bbox_pt",
        "colour",
    }
    described = {(n["kind"], n["label"], n["sub_label"]) for n in nodes.values()}
    assert ("element", "W3", "window schedule row on A-501") in described
    assert ("element", "L3", "lintel schedule row on S-501") in described
    assert ("element", "L3", "lintel tag on S-101") in described
    assert {"A-101", "A-201", "A-501", "S-501"} <= {
        n["label"] for n in nodes.values() if n["kind"] == "sheet"
    }
    issue = next(n for n in nodes.values() if n["kind"] == "issue")
    assert issue["label"].startswith("Issue ") and issue["colour"].startswith("#")
    assert "W3 is now 1800 wide" in issue["sub_label"]

    # Edges keep their true direction and only join nodes that are in the graph.
    assert all(e["from"] in nodes and e["to"] in nodes for e in graph["edges"])
    named = {
        (nodes[e["from"]]["sub_label"], e["relation"], nodes[e["to"]]["sub_label"])
        for e in graph["edges"]
    }
    assert ("window tag on A-101", "scheduled_by", "window schedule row on A-501") in named
    assert ("lintel schedule row on S-501", "supports", "window schedule row on A-501") in named
    assert any(rel == "evidence" and src == issue["sub_label"] for src, rel, _dst in named)
    supports = next(e for e in graph["edges"] if e["relation"] == "supports")
    assert supports["basis"] == "named_in_row" and 0 < supports["confidence"] <= 1

    # One hop is a smaller picture; an element id works as the centre too.
    near = api.get(f"/projects/{project_id}/graph", params={"tag": "W3", "hops": 1}).json()
    assert 0 < len(near["nodes"]) < len(graph["nodes"])
    row_id = next(
        n["id"] for n in nodes.values() if n["sub_label"] == "lintel schedule row on S-501"
    )
    around = api.get(f"/projects/{project_id}/graph", params={"element_id": row_id}).json()
    assert around["center"] == row_id and graph["center"] in {n["id"] for n in around["nodes"]}

    # Nothing found, and requests that cannot be answered.
    assert api.get(f"/projects/{project_id}/graph", params={"tag": "W99"}).json() == {
        "center": None,
        "nodes": [],
        "edges": [],
    }
    assert api.get(f"/projects/{project_id}/graph").status_code == 400
    assert (
        api.get(f"/projects/{project_id}/graph", params={"tag": "W3", "hops": 9}).status_code == 422
    )
    assert api.get("/projects/missing/graph", params={"tag": "W3"}).status_code == 404
    other = new_project(api, "Another project")
    assert api.get(f"/projects/{other}/graph", params={"element_id": row_id}).status_code == 404


def test_search_stats_and_documents_endpoints_respect_the_workspace(api):
    one, two = new_workspace(api, "One"), new_workspace(api, "Two")
    first = load_set_a(api, one)
    add_checklist(api, first, confirm=False)
    sibling = new_project(api, "Sibling", one)
    stranger = new_project(api, "Stranger", two)

    # A checklist uploaded to one project stays that project's own: the
    # sibling project cannot read it (the company library is for sharing).
    hits = search_hits(api, first, "waterproofing note for wet areas")
    assert [h["title"] for h in hits][:1] == ["practice-qa-checklist.md, line 8"]
    assert search_hits(api, sibling, "waterproofing note for wet areas") == []
    # The other practice sees nothing of it.
    assert search_hits(api, stranger, "waterproofing note for wet areas") == []
    assert search_hits(api, stranger, "W3") == []
    wide = api.post(f"/workspaces/{two}/knowledge/search", json={"query": "W3"})
    assert wide.status_code == 200 and wide.json()["hits"] == []
    wide = api.post(f"/workspaces/{one}/knowledge/search", json={"query": "W3", "limit": 3}).json()
    assert len(wide["hits"]) == 3 and wide["hits"][0]["meta"]["tag"] == "W3"
    assert {h["project_name"] for h in wide["hits"]} == {"Set A"}

    stats = api.get(f"/workspaces/{one}/knowledge/stats").json()
    assert stats["chunks_by_kind"] == {
        "element": 59,
        "company_document": 10,
        "issue": 0,
        "lesson": 0,
    }
    assert (stats["chunks"], stats["documents"], stats["lessons"]) == (69, 1, 0)
    assert (stats["embedding_provider"], stats["embedding_model"]) == ("hash", HASH_MODEL)
    assert stats["fallback"] is False and stats["last_indexed_at"]
    assert api.get(f"/projects/{sibling}/knowledge/stats").json()["chunks"] == 0
    empty = api.get(f"/workspaces/{two}/knowledge/stats").json()
    assert empty["chunks"] == 0 and empty["last_indexed_at"] is None

    documents = api.get(f"/workspaces/{one}/company-documents").json()
    assert [(d["file_name"], d["project_id"], d["project_name"]) for d in documents] == [
        ("practice-qa-checklist.md", first, "Set A")
    ]
    assert api.get(f"/workspaces/{two}/company-documents").json() == []

    for path in (
        "/projects/missing/knowledge/stats",
        "/workspaces/missing/knowledge/stats",
        "/workspaces/missing/company-documents",
    ):
        assert api.get(path).status_code == 404
    assert api.post("/projects/missing/knowledge/search", json={"query": "W3"}).status_code == 404
    assert api.post("/workspaces/missing/knowledge/search", json={"query": "W3"}).status_code == 404
    assert api.post("/projects/missing/knowledge/reindex").status_code == 404
    bad = api.post(f"/projects/{first}/knowledge/search", json={"query": "W3", "kinds": ["x"]})
    assert bad.status_code == 422
    assert api.post(f"/projects/{first}/knowledge/search", json={"query": ""}).status_code == 422
