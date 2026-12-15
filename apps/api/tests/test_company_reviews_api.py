"""Requirements and past reviews over HTTP: groups, learned, checks, patterns, comments, access."""

import time
from urllib.parse import urlsplit

import pytest

from tests import auth_support, company_support, g_support
from tests.auth_support import bearer, signup
from tests.company_support import demo_file

engine = g_support.engine  # the shared temp-database fixture
auth_on = auth_support.auth_on
client = auth_support.client
files_in_tmp = company_support.files_in_tmp

FILES = {  # file name -> kind given (None: guessed)
    "certifier-documentation-requirements.pdf": "requirements",
    "office-qa-checklist.md": "standard",  # an older kind still works
    "certifier-review-3-ridge-lane.pdf": "past_review",
    "rfi-register-past-jobs.xlsx": None,  # a register: guessed from its headers
}


def _add(client, headers, ws, name, kind):
    blob = client.post("/uploads", files={"file": (name, demo_file(name))}, headers=headers)
    body = {"blob_url": blob.json()["blob_url"], "file_name": name}
    if kind:
        body["kind"] = kind
    made = client.post(f"/workspaces/{ws}/company-documents", json=body, headers=headers)
    assert made.status_code == 200, made.text
    return made.json()


@pytest.fixture
def lib(files_in_tmp, client):
    owner = signup(client, "owner@example.com", "Olive Owner")
    other = signup(client, "other@example.com", "Oscar Other")
    headers, ws = bearer(owner["token"]), owner["workspace"]["id"]
    for name, kind in FILES.items():
        _add(client, headers, ws, name, kind)
    deadline = time.monotonic() + 60
    while True:
        docs = client.get(f"/workspaces/{ws}/company-documents", headers=headers).json()
        if all(d["status"] in ("ready", "failed") for d in docs) or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    return {"headers": headers, "ws": ws, "other": bearer(other["token"]),
            "docs": {d["file_name"]: d for d in docs}}  # fmt: skip


def test_documents_have_a_group_a_file_link_and_what_they_taught(client, lib):
    docs = lib["docs"]
    assert {n: (d["status"], d["kind"], d["group"]) for n, d in docs.items()} == {
        "certifier-documentation-requirements.pdf": ("ready", "requirements", "requirements"),
        "office-qa-checklist.md": ("ready", "standard", "requirements"),
        "certifier-review-3-ridge-lane.pdf": ("ready", "past_review", "past_reviews"),
        "rfi-register-past-jobs.xlsx": ("ready", "past_review", "past_reviews"),
    }
    assert docs["certifier-documentation-requirements.pdf"]["learned"] == {
        "checks_found": 25, "checks_on": 0,
    }  # fmt: skip
    review = docs["certifier-review-3-ridge-lane.pdf"]["learned"]
    assert review == {"comments_read": 15, "reviewers": ["Sample Building Surveying (made-up)"],
                      "sheets": 4, "patterns": 12}  # fmt: skip
    assert docs["rfi-register-past-jobs.xlsx"]["learned"]["comments_read"] == 20
    url = f"/workspaces/{lib['ws']}/company-documents"
    past = client.get(url + "?group=past_reviews", headers=lib["headers"]).json()
    required = client.get(url + "?group=requirements", headers=lib["headers"]).json()
    assert {d["group"] for d in past} == {"past_reviews"} and len(past) == 2
    assert {d["group"] for d in required} == {"requirements"} and len(required) == 2
    assert client.get(url + "?group=nonsense", headers=lib["headers"]).status_code == 422
    link = urlsplit(docs["certifier-review-3-ridge-lane.pdf"]["file_url"])
    fetched = client.get(f"{link.path}?{link.query}")  # signed: no session needed
    assert fetched.status_code == 200 and fetched.content.startswith(b"%PDF")


def test_a_requirements_checks_and_switching_them_all_on(client, lib):
    headers = lib["headers"]
    doc = lib["docs"]["certifier-documentation-requirements.pdf"]["id"]
    learned = client.get(f"/company-documents/{doc}/learned", headers=headers).json()
    checks = learned["checks"]
    assert learned["group"] == "requirements" and len(checks) == 25
    first = checks[0]
    assert first["quote"].startswith("1. Every sheet shall show the drawing number")
    assert (first["page"], first["enabled"]) == (1, False) and first["line"] > 1
    assert {c["kind"] for c in checks} == {"lookup", "judged"}
    on = client.post(f"/company-documents/{doc}/checks", json={"enabled": True}, headers=headers)
    assert on.json() == {"changed": 25}
    again = client.post(f"/company-documents/{doc}/checks", json={"enabled": True}, headers=headers)
    assert again.json() == {"changed": 0}
    listed = client.get(f"/workspaces/{lib['ws']}/company-documents", headers=headers).json()
    mine = next(d for d in listed if d["id"] == doc)
    assert mine["learned"] == {"checks_found": 25, "checks_on": 25}
    off = client.post(f"/company-documents/{doc}/checks", json={"enabled": False}, headers=headers)
    assert off.json() == {"changed": 25}


def test_patterns_comments_and_the_markup_viewer(client, lib):
    headers = lib["headers"]
    patterns = client.get(f"/workspaces/{lib['ws']}/review-patterns", headers=headers).json()
    tags = patterns[0]
    assert tags["title"] == "Window and door tags missing from the schedule"
    assert (tags["comment_count"], tags["project_count"]) == (5, 3)
    assert tags["check"]["kind"] == "lookup" and tags["check"]["enabled"] is True
    assert {d["file_name"] for d in tags["documents"]} == {
        "certifier-review-3-ridge-lane.pdf", "rfi-register-past-jobs.xlsx",
    }  # fmt: skip
    example = next(e for e in tags["examples"] if e["markup_kind"] != "register_row")
    assert set(example) >= {"id", "document_id", "file_name", "number", "page", "sheet_number",
                            "sheet_title", "project_name", "rect", "markup_kind", "reviewer",
                            "reviewer_role", "text", "target_text", "status_in_source",
                            "commented_at", "pattern_id", "response", "position"}  # fmt: skip

    comment = client.get(f"/review-comments/{example['id']}", headers=headers).json()
    assert comment["page_size"] == [2384.0, 1684.0]
    assert comment["pattern_title"] == tags["title"] and comment["pattern_id"] == tags["id"]
    assert len(comment["siblings"]) == 15 and example["id"] in comment["siblings"]
    link = urlsplit(comment["file_url"])
    assert client.get(f"{link.path}?{link.query}").content.startswith(b"%PDF")
    row = next(e for e in tags["examples"] if e["markup_kind"] == "register_row")
    sheetless = client.get(f"/review-comments/{row['id']}", headers=headers).json()
    assert sheetless["page_size"] is None and sheetless["rect"] is None

    review = lib["docs"]["certifier-review-3-ridge-lane.pdf"]["id"]
    learned = client.get(f"/company-documents/{review}/learned", headers=headers).json()
    assert learned["group"] == "past_reviews" and len(learned["comments"]) == 15
    assert [c["position"] for c in learned["comments"]] == list(range(15))
    assert len(learned["patterns"]) == 12

    # Rename a pattern and switch its check off; a judged one on.
    patched = client.patch(f"/review-patterns/{tags['id']}",
                           json={"title": "Tags not in the schedule", "check_enabled": False},
                           headers=headers).json()  # fmt: skip
    assert patched["title"] == "Tags not in the schedule" and patched["check"]["enabled"] is False
    judged = next(p for p in patterns if p["check"]["kind"] == "judged")
    on = client.patch(f"/review-patterns/{judged['id']}", json={"check_enabled": True},
                      headers=headers).json()  # fmt: skip
    assert on["check"]["enabled"] is True
    assert client.patch(f"/review-patterns/{judged['id']}", json={"title": " "},
                        headers=headers).status_code == 400  # fmt: skip
    # Switch all of a past review's checks.
    switched = client.post(f"/company-documents/{review}/checks", json={"enabled": True},
                           headers=headers).json()  # fmt: skip
    assert switched["changed"] > 0
    listed = client.get(f"/workspaces/{lib['ws']}/review-patterns", headers=headers).json()
    assert {p["id"]: p["check"]["enabled"] for p in listed}[tags["id"]] is True


def test_deleting_a_past_review_removes_what_only_it_taught(client, lib):
    headers, ws = lib["headers"], lib["ws"]
    register = lib["docs"]["rfi-register-past-jobs.xlsx"]["id"]
    before = client.get(f"/workspaces/{ws}/review-patterns", headers=headers).json()
    gone = client.delete(f"/company-documents/{register}", headers=headers).json()
    assert gone["comments"] == 20 and gone["patterns"] > 0
    after = client.get(f"/workspaces/{ws}/review-patterns", headers=headers).json()
    assert len(after) == len(before) - gone["patterns"]
    assert all(d["file_name"] != "rfi-register-past-jobs.xlsx" for p in after
               for d in p["documents"])  # fmt: skip
    first = before[0]["examples"][0]["id"]
    if before[0]["examples"][0]["document_id"] == register:
        assert client.get(f"/review-comments/{first}", headers=headers).status_code == 404


def test_another_persons_past_reviews_are_not_found(client, lib):
    headers, other, ws = lib["headers"], lib["other"], lib["ws"]
    pattern = client.get(f"/workspaces/{ws}/review-patterns", headers=headers).json()[0]
    comment = pattern["examples"][0]["id"]
    doc = lib["docs"]["certifier-review-3-ridge-lane.pdf"]["id"]
    for method, url, body in (
        ("GET", f"/workspaces/{ws}/review-patterns", None),
        ("PATCH", f"/review-patterns/{pattern['id']}", {"check_enabled": False}),
        ("GET", f"/review-comments/{comment}", None),
        ("GET", f"/company-documents/{doc}/learned", None),
        ("POST", f"/company-documents/{doc}/checks", {"enabled": False}),
    ):
        response = client.request(method, url, json=body, headers=other)
        assert response.status_code == 404, f"{method} {url}"
    assert client.get(f"/review-comments/{comment}", headers=headers).status_code == 200
    unchanged = client.get(f"/workspaces/{ws}/review-patterns", headers=headers).json()[0]
    assert unchanged["check"] == pattern["check"]
