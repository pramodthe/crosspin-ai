"""Signed file links, the server secret, and the start-up checks for production."""

import os
import stat
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import config
import storage
from auth import signing
from tests import auth_support, g_support
from tests.auth_support import bearer, signup

engine = g_support.engine  # the shared temp-database fixture
auth_on = auth_support.auth_on
client = auth_support.client


@pytest.fixture
def files(monkeypatch, tmp_path):
    """Store files in the test's own folder."""
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "files"))
    config.get_settings.cache_clear()
    yield
    monkeypatch.delenv("STORAGE_DIR")
    config.get_settings.cache_clear()


def _split(link: str) -> tuple[str, dict[str, str]]:
    parts = urlsplit(link)
    return parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}


def test_file_links_are_signed_and_work_until_they_expire(client, files):
    blob = storage.save_bytes(b"%PDF-1.7 signed", "set a.pdf")
    link = storage.browser_url(blob)
    path, query = _split(link)
    assert set(query) == {"exp", "sig"} and len(query["sig"]) == 43
    expires = int(query["exp"])
    ttl = config.get_settings().file_url_expires_s
    assert time.time() + ttl <= expires <= time.time() + ttl * 1.25 + 1

    ok = client.get(path, params=query)  # no session header: PDF.js cannot send one
    assert ok.status_code == 200 and ok.content == b"%PDF-1.7 signed"
    assert ok.headers["content-type"] == "application/pdf"

    def refused(params: dict, file_path: str = path) -> str:
        response = client.get(file_path, params=params)
        assert response.status_code == 403
        return response.json()["detail"]

    # Unsigned, a changed signature, a later time, or another file: all refused.
    assert "not valid" in refused({})
    assert "not valid" in refused({**query, "sig": query["sig"][:-1] + "A"})
    assert "not valid" in refused({**query, "exp": str(expires + 3600)})
    other = storage.save_bytes(b"%PDF-1.7 other", "other.pdf")
    assert "not valid" in refused(query, _split(storage.browser_url(other))[0])

    # A link signed for a time that has passed says so.
    past = int(time.time()) - 1
    expired = {"exp": str(past), "sig": signing.sign_file_link(storage.key_of(blob), past)}
    assert "expired" in refused(expired)
    # A link to nothing, correctly signed, is a plain 404.
    nothing = "nothing/here.pdf"
    exp = signing.file_link_expiry()
    gone = client.get(
        f"/files/{nothing}", params={"exp": exp, "sig": signing.sign_file_link(nothing, exp)}
    )
    assert gone.status_code == 404


def test_a_link_stops_working_once_its_time_has_passed(client, files, monkeypatch):
    blob = storage.save_bytes(b"%PDF-1.7 soon gone", "a.pdf")
    path, query = _split(storage.browser_url(blob))
    assert client.get(path, params=query).status_code == 200
    later = int(query["exp"]) + 1
    monkeypatch.setattr(signing, "time", SimpleNamespace(time=lambda: later))
    late = client.get(path, params=query)
    assert late.status_code == 403
    assert late.json() == {
        "detail": "This file link has expired. Reload the page to get a new one."
    }


def test_links_stay_the_same_for_a_while_so_the_browser_can_cache_them():
    start = 1_765_843_200
    ttl = config.get_settings().file_url_expires_s
    times = [signing.file_link_expiry(start + s) for s in range(0, ttl // 4, 60)]
    assert len(set(times)) <= 2
    assert all(start + ttl <= t <= start + ttl * 1.25 + 1 for t in times)


def test_the_project_gives_signed_links_to_its_sheets(client, engine, files):
    from sqlmodel import Session

    from index.models import Project
    from tests.g_support import mini_set

    body = signup(client, "sam@example.com")
    with Session(engine) as s:
        ids = mini_set(s)
        project = s.get(Project, ids["project_id"])
        project.workspace_id = body["workspace"]["id"]
        s.add(project)
        s.commit()
    detail = client.get(f"/projects/{ids['project_id']}", headers=bearer(body["token"])).json()
    links = [r["file_url"] for sheet in detail["sheets"] for r in sheet["revisions"]]
    assert links and all("?exp=" in link and "&sig=" in link for link in links)


def test_uploading_needs_a_session(client, files):
    pdf = {"file": ("a.pdf", b"%PDF-1.7 x", "application/pdf")}
    assert client.post("/uploads", files=pdf).status_code == 401
    token = signup(client, "sam@example.com")["token"]
    assert client.post("/uploads", files=pdf, headers=bearer(token)).status_code == 200


def test_with_accounts_off_plain_links_still_work(engine, files):
    from fastapi.testclient import TestClient

    from main import app

    blob = storage.save_bytes(b"%PDF-1.7 open", "a.pdf")
    link = storage.browser_url(blob)
    assert "?" not in link  # AUTH_REQUIRED=0: as before accounts
    with TestClient(app) as c:
        assert c.get(urlsplit(link).path).status_code == 200
        assert c.get(urlsplit(link).path, params={"exp": "1", "sig": "x"}).status_code == 403


# --- the server secret ----------------------------------------------------------------


def test_the_development_secret_is_made_once_and_kept_private(tmp_path):
    path = tmp_path / "data" / "secret_key"
    first = signing.development_secret(path)
    assert path.is_file() and len(first) >= 64
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    signing._dev_secret.clear()  # as after a restart
    assert signing.development_secret(path) == first


@pytest.fixture
def settings_env(monkeypatch):
    def apply(**values: str) -> None:
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        config.get_settings.cache_clear()

    yield apply
    monkeypatch.undo()
    config.get_settings.cache_clear()


def test_production_refuses_to_start_without_a_proper_secret(settings_env):
    settings_env(APP_ENV="production", SECRET_KEY="")
    with pytest.raises(ValueError, match="SECRET_KEY"):
        signing.check_configuration()
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        signing.server_secret()
    settings_env(SECRET_KEY="too-short")
    with pytest.raises(ValueError, match="at least 32"):
        signing.check_configuration()
    settings_env(SECRET_KEY="x" * 48, AUTH_REQUIRED="0")
    with pytest.raises(ValueError, match="AUTH_REQUIRED"):
        signing.check_configuration()
    settings_env(AUTH_REQUIRED="1")
    assert signing.check_configuration() == "accounts on"
    settings_env(APP_ENV="prod")
    with pytest.raises(ValueError, match="APP_ENV"):
        signing.check_configuration()


def test_a_different_secret_makes_old_links_invalid(settings_env):
    key, exp = "abc/a.pdf", int(time.time()) + 600
    signature = signing.sign_file_link(key, exp)
    assert signing.check_file_link(key, str(exp), signature) == "ok"
    settings_env(SECRET_KEY="another-secret-that-is-long-enough-0123456789")
    assert signing.check_file_link(key, str(exp), signature) == "invalid"
    assert signing.check_file_link(key, "12x", signature) == "invalid"
    assert signing.check_file_link(key, None, None) == "invalid"


def test_signatures_never_reach_the_access_log():
    import logging

    import main  # noqa: F401  (importing the app installs the filter)

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "GET", "/files/a/b.pdf?exp=1797286122&sig=SECRETsig_-1", "1.1", 200),
        None,
    )
    for handler_filter in logging.getLogger("uvicorn.access").filters:
        handler_filter.filter(record)
    line = record.getMessage()
    assert "SECRETsig" not in line and "sig=<hidden>" in line and "exp=1797286122" in line
    assert signing.redact_signatures("x?sig=abc&y=1") == "x?sig=<hidden>&y=1"
