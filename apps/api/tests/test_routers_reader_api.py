"""Reader endpoints end to end with TestClient and a temporary SQLite database."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import alignments, documents, files, measurements, projects, sheets
from tests.test_reader_helpers import SET_A, db_session_fixture  # noqa: F401

calls: dict[str, list] = {}


@pytest.fixture
def client(db_session, monkeypatch):
    calls.clear()

    def fake_seed(session, project_id):
        calls.setdefault("seed", []).append(project_id)

    def fake_check(session, project_id, new_revision_ids, visitor_id=None):
        calls.setdefault("check", []).append((project_id, sorted(new_revision_ids), visitor_id))
        return {"run_id": None, "changes": [], "findings": [], "notices": [], "message": "checked"}

    monkeypatch.setattr("rules.seed.seed_project_rules", fake_seed)
    monkeypatch.setattr("checks.cross_discipline.run_cross_discipline_check", fake_check)
    app = FastAPI()
    for module in (projects, files, documents, sheets, alignments, measurements):
        app.include_router(module.router)
    return TestClient(app)


def _upload(client, name, data=None):
    data = data if data is not None else (SET_A / name).read_bytes()
    r = client.post("/uploads", files={"file": (name, data, "application/pdf")})
    return r


def _add_document(client, project_id, name, discipline):
    up = _upload(client, name)
    assert up.status_code == 200, up.text
    r = client.post(
        f"/projects/{project_id}/documents",
        json={"blob_url": up.json()["blob_url"], "file_name": name, "discipline": discipline},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert all(rev["status"] == "waiting" for rev in body["sheet_revisions"])
    for rev in body["sheet_revisions"]:
        ing = client.post(f"/sheet-revisions/{rev['id']}/ingest")
        assert ing.status_code == 200
        assert ing.json()["status"] == "ready", ing.json()
    fin = client.post(f"/documents/{body['document']['id']}/finalize", json={"visitor_id": "v1"})
    assert fin.status_code == 200, fin.text
    return body, fin.json()


def _sheet(detail, number):
    return next(s for s in detail["sheets"] if s["sheet_number"] == number)


def test_project_upload_ingest_finalize_and_read_back(client):
    r = client.post("/projects", json={"name": "  Demo   house "})
    assert r.status_code == 200
    project = r.json()
    assert (
        project["name"] == "Demo house" and len(project["id"]) == 32 and project["is_demo"] is False
    )
    assert calls["seed"] == [project["id"]]
    pid = project["id"]

    s = client.post(
        f"/projects/{pid}/suggest-discipline", json={"file_name": "set-a-rev-a-structural.pdf"}
    )
    assert s.json()["discipline"] == "structural"
    s = client.post(f"/projects/{pid}/suggest-discipline", json={"file_name": "A-101 plan.pdf"})
    assert s.json()["discipline"] == "architectural"
    s = client.post(f"/projects/{pid}/suggest-discipline", json={"file_name": "drawings.pdf"})
    assert s.json()["discipline"] is None

    arch, fin = _add_document(client, pid, "set-a-rev-a-architectural.pdf", "architectural")
    assert fin["cross_discipline"]["message"] == "checked"
    ids = sorted(rev["id"] for rev in arch["sheet_revisions"])
    assert calls["check"][-1] == (pid, ids, "v1")
    _, fin = _add_document(client, pid, "set-a-rev-a-structural.pdf", "structural")
    assert fin["links"] > 0

    detail = client.get(f"/projects/{pid}").json()
    assert [s["sheet_number"] for s in detail["sheets"]] == [
        "A-101",
        "A-201",
        "A-501",
        "S-101",
        "S-501",
    ]
    assert detail["unassigned_revisions"] == []
    a101 = _sheet(detail, "A-101")["revisions"][0]
    assert a101["title"] == "GROUND FLOOR PLAN" and a101["revision"] == "A" and a101["is_current"]
    assert a101["scale_status"] == "set" and a101["views"][0]["scale_denominator"] == 100
    assert a101["element_counts"]["tag"] == 11
    assert {layer["name"] for layer in a101["layers"]} >= {"A-WALL", "A-GRID", "A-DIMS"}
    assert "/files/" in a101["file_url"]
    a201 = _sheet(detail, "A-201")["revisions"][0]
    assert a201["needs_confirmation"] and a201["revision"] is None

    key = a101["file_url"].split("/files/", 1)[1]
    f = client.get(f"/files/{key}")
    assert f.status_code == 200 and f.content[:4] == b"%PDF"
    assert f.headers["content-type"] == "application/pdf"

    tags = client.get(f"/sheet-revisions/{a101['id']}/elements", params={"type": "tag"}).json()
    assert sorted(t["tag"] for t in tags).count("W1") == 3
    w2 = next(t for t in tags if t["tag"] == "W2")
    assert (
        w2["bbox_mm"] is not None and w2["position_mm"] is not None and w2["tag_kind"] == "window"
    )
    assert client.get(f"/elements/{w2['id']}").json()["tag"] == "W2"
    everything = client.get(f"/sheet-revisions/{a101['id']}/elements").json()
    assert {e["type"] for e in everything} >= {
        "tag",
        "dimension",
        "gridline",
        "grid_intersection",
        "note",
    }

    snap = client.get(f"/sheet-revisions/{a101['id']}/snap").json()
    assert len(snap["segments"]) > 100 and len(snap["segments"][0]) == 4

    m = client.post(
        f"/sheet-revisions/{a101['id']}/measurements",
        json={"kind": "length", "points_pt": [[560, 450], [660, 450]], "author_name": "Pat"},
    )
    assert m.status_code == 200
    assert m.json()["value"] == pytest.approx(3527.8, abs=0.1)
    assert m.json()["dx_mm"] == pytest.approx(3527.8, abs=0.1) and m.json()["dy_mm"] == 0
    area = client.post(
        f"/sheet-revisions/{a101['id']}/measurements",
        json={
            "kind": "area",
            "points_pt": [[0, 0], [100, 0], [100, 100], [0, 100]],
            "author_name": "Pat",
        },
    )
    assert area.json()["value"] == pytest.approx(12.445, abs=0.01)  # 3.5278 m squared
    listed = client.get(f"/projects/{pid}/measurements").json()
    assert [x["id"] for x in listed] == [m.json()["id"], area.json()["id"]]
    assert client.delete(f"/measurements/{m.json()['id']}").status_code == 204
    assert len(client.get(f"/projects/{pid}/measurements").json()) == 1
    a501 = _sheet(detail, "A-501")["revisions"][0]
    no_scale = client.post(
        f"/sheet-revisions/{a501['id']}/measurements",
        json={"kind": "length", "points_pt": [[0, 0], [10, 0]], "author_name": "Pat"},
    )
    assert no_scale.status_code == 400 and "scale" in no_scale.json()["detail"]

    s101 = _sheet(detail, "S-101")["revisions"][0]
    al = client.post("/alignments", json={"base_id": a101["id"], "other_id": s101["id"]}).json()
    assert al["method"] == "grid" and al["max_mismatch_mm"] < 20 and not al["needs_manual_points"]
    al = client.post("/alignments", json={"base_id": a101["id"], "other_id": a201["id"]}).json()
    assert al["needs_manual_points"]
    al = client.post(
        "/alignments",
        json={
            "base_id": a101["id"],
            "other_id": a201["id"],
            "manual_points": {"base": [[0, 0], [10, 0]], "other": [[0, 0], [10, 0]]},
        },
    ).json()
    assert al["method"] == "manual" and al["transform"] == pytest.approx([1, 0, 0, 1, 0, 0])

    patched = client.patch(
        f"/sheet-revisions/{a201['id']}", json={"title_fields": {"revision": "A"}}
    )
    assert patched.status_code == 200
    assert patched.json()["revision"] == "A" and not patched.json()["needs_confirmation"]
    bad = client.patch(f"/sheet-revisions/{a501['id']}", json={"title_fields": {"scale": "big"}})
    assert bad.status_code == 400

    cal = client.post(
        f"/sheet-revisions/{a501['id']}/calibrate",
        json={"p1_pt": [0, 0], "p2_pt": [100, 0], "distance_mm": 1763.89},
    ).json()
    assert cal["scale_status"] == "user" and cal["views"][0]["scale_denominator"] == pytest.approx(
        50, rel=1e-3
    )
    view = client.post(
        f"/sheet-revisions/{a501['id']}/views",
        json={"bbox_pt": [250, 250, 700, 600], "scale_denominator": 20, "name": "Schedule"},
    ).json()
    assert len(view["views"]) == 2 and view["views"][1]["name"] == "Schedule"
    rows = client.get(
        f"/sheet-revisions/{a501['id']}/elements", params={"type": "schedule_row"}
    ).json()
    in_view = [r for r in rows if r["view_id"] == view["views"][1]["id"]]
    assert in_view and in_view[0]["bbox_mm"][0] == pytest.approx(
        (in_view[0]["bbox_pt"][0] - 250) * 7.0556, rel=1e-3
    )


def test_revision_b_upload_and_changes(client):
    pid = client.post("/projects", json={"name": "Rev B"}).json()["id"]
    _add_document(client, pid, "set-a-rev-a-architectural.pdf", "architectural")
    _add_document(client, pid, "set-a-rev-a-structural.pdf", "structural")
    rev_b, _ = _add_document(client, pid, "set-a-rev-b-architectural.pdf", "architectural")
    detail = client.get(f"/projects/{pid}").json()
    a501 = _sheet(detail, "A-501")
    assert [r["revision"] for r in a501["revisions"]] == ["A", "B"]
    assert a501["current_revision_id"] == a501["revisions"][1]["id"]
    changes = client.get(f"/sheets/{a501['id']}/changes").json()
    assert changes["old_revision"] == "A" and changes["new_revision"] == "B"
    w3 = [c for c in changes["element_changes"] if c["tag"] == "W3"]
    assert w3 and w3[0]["changed_attributes"] == {"width_mm": [1200, 1800]}
    a101 = _sheet(detail, "A-101")
    changes = client.get(
        f"/sheets/{a101['id']}/changes",
        params={"from": a101["revisions"][0]["id"], "to": a101["revisions"][1]["id"]},
    ).json()
    dim = next(c for c in changes["element_changes"] if c["element_type"] == "dimension")
    assert dim["related_tag"] == "W3" and dim["changed_attributes"]["value_mm"] == [1200, 1800]
    s501 = _sheet(detail, "S-501")
    assert client.get(f"/sheets/{s501['id']}/changes").status_code == 400  # one revision only

    # the same revision uploaded again conflicts until confirmed (R10.6)
    again, _ = _add_document(client, pid, "set-a-rev-b-architectural.pdf", "architectural")
    dup = again["sheet_revisions"][0]["id"]
    detail = client.get(f"/projects/{pid}").json()
    revs = {r["id"]: r for r in _sheet(detail, "A-101")["revisions"]}
    assert revs[dup]["revision_conflict"] and not revs[dup]["is_current"]
    ok = client.patch(f"/sheet-revisions/{dup}", json={"confirm_revision": True}).json()
    assert ok["is_current"] and not ok["revision_conflict"]


def test_bad_input_and_unknown_ids(client):
    assert client.post("/projects", json={"name": "  "}).status_code == 400
    assert client.get("/projects/" + "0" * 32).status_code == 404
    not_pdf = _upload(client, "fake.pdf", b"not a pdf at all")
    assert not_pdf.status_code == 400 and "not a PDF" in not_pdf.json()["detail"]
    assert _upload(client, "image.png", b"\x89PNG....").status_code == 400
    text = client.post(
        "/uploads",
        files={"file": ("checklist.md", b"# list\n1. Every sheet shall...", "text/markdown")},
    )
    assert text.status_code == 200
    pid = client.post("/projects", json={"name": "p"}).json()["id"]
    reg = client.post(
        f"/projects/{pid}/documents",
        json={
            "blob_url": text.json()["blob_url"],
            "file_name": "checklist.md",
            "discipline": "architectural",
        },
    )
    assert reg.status_code == 400 and "PDF" in reg.json()["detail"]
    assert client.post("/sheet-revisions/" + "0" * 32 + "/ingest").status_code == 404
    assert client.post("/documents/" + "0" * 32 + "/finalize", json={}).status_code == 404
    assert client.get("/elements/" + "0" * 32).status_code == 404
    assert client.get("/files/../../etc/passwd").status_code == 404
    assert client.post("/alignments", json={"base_id": "x", "other_id": "y"}).status_code == 404
    assert client.delete("/measurements/" + "0" * 32).status_code == 404
