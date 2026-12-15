"""Accounts and sessions: sign up, log in, log out, me, guest, limits and expiry."""

from datetime import timedelta

import pytest
from sqlmodel import Session, select

from auth import ratelimit
from auth.passwords import hash_password, password_problem, verify_password
from auth.sessions import GUEST_TTL, SESSION_TTL, aware, token_hash, user_for_token
from index.models import AuthAttempt, AuthSession, Project, User, WorkspaceMember, utcnow
from tests import auth_support, g_support
from tests.auth_support import PASSWORD, bearer, signup

engine = g_support.engine  # the shared temp-database fixture
auth_on = auth_support.auth_on
client = auth_support.client


# --- passwords -----------------------------------------------------------------


def test_passwords_are_salted_scrypt_hashes_checked_in_constant_time():
    stored = hash_password(PASSWORD)
    scheme, n, r, p, salt, key = stored.split("$")
    assert (scheme, n, r, p) == ("scrypt", "16384", "8", "1")
    assert PASSWORD not in stored and len(key) == 88  # 64 bytes in base64
    assert hash_password(PASSWORD) != stored  # a fresh salt each time
    assert verify_password(PASSWORD, stored)
    assert not verify_password(PASSWORD + "!", stored)
    assert not verify_password(PASSWORD, None)
    assert not verify_password(PASSWORD, "not a hash")
    assert not verify_password(PASSWORD, "bcrypt$1$2$3$AAAA$AAAA")
    assert password_problem("short") == "Use at least 10 characters for the password."
    assert password_problem("x" * 10) is None


# --- sign up, me, log out, log in ----------------------------------------------


def test_signup_makes_an_account_its_first_workspace_and_a_session(client, engine):
    body = signup(client, "  Sam@Example.COM ", "  Sam   Drafter ")
    assert set(body) == {"token", "user", "workspace"}
    assert len(body["token"]) >= 40
    user, workspace = body["user"], body["workspace"]
    assert user["email"] == "sam@example.com" and user["name"] == "Sam Drafter"
    assert user["is_guest"] is False and user["expires_at"] is None
    assert "password_hash" not in user
    assert workspace["name"] == "Sam Drafter's workspace"

    me = client.get("/auth/me", headers=bearer(body["token"]))
    assert me.status_code == 200
    assert me.json() == {"user": user, "workspaces": [{**workspace, "role": "owner"}]}

    with Session(engine) as s:
        row = s.exec(select(User)).one()
        assert row.password_hash.startswith("scrypt$") and PASSWORD not in row.password_hash
        session_row = s.exec(select(AuthSession)).one()
        # Only the token's hash is stored, never the token.
        assert session_row.token_hash == token_hash(body["token"])
        assert body["token"] not in session_row.token_hash
        member = s.exec(select(WorkspaceMember)).one()
        assert (member.user_id, member.role) == (row.id, "owner")


def test_signup_refuses_bad_input_and_a_used_email(client):
    def attempt(**changes):
        payload = {"email": "sam@example.com", "password": PASSWORD, "name": "Sam"} | changes
        return client.post("/auth/signup", json=payload)

    assert attempt(email="not-an-email").status_code == 400
    short = attempt(password="123456789")
    assert short.status_code == 400 and "10 characters" in short.json()["detail"]
    assert attempt(name="   ").status_code == 400
    assert attempt().status_code == 200
    taken = attempt(email="SAM@example.com", name="Someone else")
    assert taken.status_code == 409
    assert taken.json()["detail"] == "An account with this email already exists. Log in instead."


def test_login_logout_and_a_wrong_password(client):
    signup(client, "sam@example.com")

    wrong = client.post(
        "/auth/login", json={"email": "sam@example.com", "password": "wrong!wrong!"}
    )
    unknown = client.post("/auth/login", json={"email": "nobody@example.com", "password": PASSWORD})
    malformed = client.post("/auth/login", json={"email": "nobody", "password": PASSWORD})
    # The same answer whatever was wrong, so nobody learns which emails exist.
    for response in (wrong, unknown, malformed):
        assert response.status_code == 401
        assert response.json() == {"detail": "Email or password is wrong."}

    good = client.post("/auth/login", json={"email": "Sam@Example.com", "password": PASSWORD})
    assert good.status_code == 200
    token = good.json()["token"]
    assert good.json()["user"]["email"] == "sam@example.com"
    assert client.get("/auth/me", headers=bearer(token)).status_code == 200

    assert client.post("/auth/logout", headers=bearer(token)).status_code == 204
    gone = client.get("/auth/me", headers=bearer(token))
    assert gone.status_code == 401 and gone.json() == {"detail": "Log in to continue."}
    assert gone.headers["WWW-Authenticate"] == "Bearer"
    # Logging out twice, or with no session, is not an error.
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 204
    assert client.post("/auth/logout").status_code == 204


def test_me_needs_a_valid_session(client):
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers=bearer("made-up-token")).status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_a_workspace_created_later_lists_its_creator_as_owner(client):
    token = signup(client, "sam@example.com")["token"]
    made = client.post("/workspaces", json={"name": "Second practice"}, headers=bearer(token))
    assert made.status_code == 200
    names = [w["name"] for w in client.get("/auth/me", headers=bearer(token)).json()["workspaces"]]
    assert names == ["Sam Drafter's workspace", "Second practice"]


# --- guest -----------------------------------------------------------------------


def test_guest_gets_a_private_demo_copy_that_expires(client, engine):
    response = client.post("/auth/guest")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"token", "user", "workspace", "project"}
    user, project = body["user"], body["project"]
    assert user["is_guest"] is True and user["email"] is None and user["name"] == "Guest"
    assert project["is_demo"] is True and project["workspace_id"] == body["workspace"]["id"]

    opened = client.get(f"/projects/{project['id']}", headers=bearer(body["token"]))
    assert opened.status_code == 200
    assert opened.json()["sheets"], "the demo copy is already read"
    assert client.get(f"/projects/{project['id']}").status_code == 401

    with Session(engine) as s:
        row = s.get(User, user["id"])
        lifetime = aware(row.expires_at) - aware(row.created_at)
        assert abs(lifetime - GUEST_TTL) < timedelta(seconds=5)
        session_row = s.exec(select(AuthSession)).one()
        assert aware(session_row.expires_at) <= aware(row.expires_at)
        # After 7 days the guest's session stops working.
        later = utcnow() + GUEST_TTL + timedelta(minutes=1)
        assert user_for_token(s, body["token"], now=later) is None
        assert s.exec(select(AuthSession)).first() is None
        # The template it was copied from is in no workspace and nobody's.
        template = s.exec(select(Project).where(Project.is_demo_template == True)).one()  # noqa: E712
        assert template.workspace_id is None

    # A guest cannot log in with a password: there is none.
    assert client.post("/auth/login", json={"email": "", "password": PASSWORD}).status_code == 401


# --- session expiry ---------------------------------------------------------------


def test_sessions_slide_forward_and_expire_after_30_days_unused(client, engine):
    token = signup(client, "sam@example.com")["token"]
    with Session(engine) as s:
        first = aware(s.exec(select(AuthSession)).one().expires_at)
        now = utcnow()
        assert abs(first - (now + SESSION_TTL)) < timedelta(seconds=5)

        # Used an hour later: nothing is written (it slides at most once a day).
        assert user_for_token(s, token, now=now + timedelta(hours=1)) is not None
        s.expire_all()
        assert aware(s.exec(select(AuthSession)).one().expires_at) == first

        # Used 10 days later: it now lasts 30 days from then.
        ten_days = now + timedelta(days=10)
        assert user_for_token(s, token, now=ten_days) is not None
        s.expire_all()
        slid = aware(s.exec(select(AuthSession)).one().expires_at)
        assert abs(slid - (ten_days + SESSION_TTL)) < timedelta(seconds=1)

        # Not used for more than 30 days after that: gone.
        assert user_for_token(s, token, now=slid + timedelta(seconds=1)) is None
        assert s.exec(select(AuthSession)).first() is None
    assert client.get("/auth/me", headers=bearer(token)).status_code == 401


# --- rate limits ------------------------------------------------------------------


def test_login_is_limited_to_10_attempts_per_address_in_10_minutes(client):
    signup(client, "sam@example.com")
    wrong = {"email": "sam@example.com", "password": "not the password"}
    for _ in range(ratelimit.LIMIT):
        assert client.post("/auth/login", json=wrong).status_code == 401
    refused = client.post("/auth/login", json={"email": "sam@example.com", "password": PASSWORD})
    assert refused.status_code == 429
    assert "Too many attempts" in refused.json()["detail"]
    assert 0 < int(refused.headers["Retry-After"]) <= 600
    # Sign-up is counted separately, and was used once.
    assert (
        client.post(
            "/auth/signup", json={"email": "kim@example.com", "password": PASSWORD, "name": "Kim"}
        ).status_code
        == 200
    )


def test_signup_is_limited_too(client):
    for i in range(ratelimit.LIMIT):
        client.post("/auth/signup", json={"email": f"x{i}", "password": "short", "name": "X"})
    refused = client.post(
        "/auth/signup", json={"email": "sam@example.com", "password": PASSWORD, "name": "Sam"}
    )
    assert refused.status_code == 429


def test_attempts_older_than_the_window_stop_counting(engine):
    now = utcnow()
    with Session(engine) as s:
        for _ in range(ratelimit.LIMIT):
            ratelimit.record_attempt(s, "login", "addr", now=now)
        with pytest.raises(ratelimit.RateLimited) as refused:
            ratelimit.record_attempt(s, "login", "addr", now=now + timedelta(minutes=1))
        assert refused.value.retry_after_s == 9 * 60
        ratelimit.record_attempt(s, "login", "other address", now=now)  # another address is fine
        ratelimit.record_attempt(s, "signup", "addr", now=now)  # another kind is fine

        later = now + ratelimit.WINDOW + timedelta(seconds=1)
        ratelimit.record_attempt(s, "login", "addr", now=later)
        # The old rows were cleaned up as the new attempt arrived.
        assert len(s.exec(select(AuthAttempt)).all()) == 1
