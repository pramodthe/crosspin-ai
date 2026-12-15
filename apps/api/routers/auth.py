"""Accounts and sessions: sign up, log in, log out, who am I, try as a guest.

Each of sign-up, log-in and guest returns a session `token`. The web app
keeps it and sends it with every request as `Authorization: Bearer <token>`.
Sessions last 30 days from their last use; a guest's lasts at most the 7
days its account lives.

No email is sent in this version: addresses are not verified and there is
no password reset. Sign-up, log-in and guest starts are limited to 10 per
IP address in 10 minutes (`auth/ratelimit.py`).

The logic lives in the `auth` package; this module only turns it into HTTP.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from auth import ratelimit
from auth.access import SessionUser, bearer, session_user, workspaces_of
from auth.accounts import (
    EmailTaken,
    check_login,
    create_account,
    create_guest,
    user_out,
)
from auth.passwords import MAX_LENGTH, MIN_LENGTH
from auth.sessions import end_session, start_session
from db import session_scope
from index.models import User, Workspace
from routers.demo import copy_demo_into, ensure_demo_template, project_out
from routers.workspaces import WorkspaceOut, workspace_out

router = APIRouter(prefix="/auth", tags=["auth"])

WRONG_LOGIN = "Email or password is wrong."


class SignupIn(BaseModel):
    """Body of POST /auth/signup."""

    email: str = Field(max_length=254, description='e.g. "sam@example.com"; any case.')
    password: str = Field(max_length=MAX_LENGTH, description=f"At least {MIN_LENGTH} characters.")
    name: str = Field(max_length=200, description='The person\'s name, e.g. "Sam Drafter".')


class LoginIn(BaseModel):
    """Body of POST /auth/login."""

    email: str = Field(max_length=254, description="The email the account was made with.")
    password: str = Field(max_length=MAX_LENGTH)


class UserOut(BaseModel):
    """An account (`UserOut` in types.ts). The password hash is never sent."""

    id: str
    email: str | None = Field(description="Lower case; null for a guest.")
    name: str
    is_guest: bool = Field(description="True for a guest trying the demo.")
    created_at: str
    expires_at: str | None = Field(
        description="When a guest account stops working; null for a normal account."
    )


class MembershipOut(WorkspaceOut):
    """A workspace the person belongs to, and as what (`WorkspaceMembership` in types.ts)."""

    role: Literal["owner", "member"]


class LoginOut(BaseModel):
    """A new session (`LoginResult` in types.ts)."""

    token: str = Field(
        description="Send it as `Authorization: Bearer <token>`. It is shown only once."
    )
    user: UserOut


class SignupOut(LoginOut):
    """A new account, its first workspace and a session (`SignupResult` in types.ts)."""

    workspace: WorkspaceOut


class ProjectOut(BaseModel):
    """A project (`Project` in types.ts)."""

    id: str
    workspace_id: str | None
    name: str
    created_at: str
    is_demo: bool


class GuestOut(SignupOut):
    """A guest account with its workspace, a demo copy and a session (`GuestResult`)."""

    project: ProjectOut = Field(description="The demo copy, ready to open.")


class MeOut(BaseModel):
    """The signed-in person and their workspaces (`Me` in types.ts)."""

    user: UserOut
    workspaces: list[MembershipOut] = Field(description="In the order they joined them.")


def _limit(request: Request, kind: str) -> None:
    # Count this attempt, or answer 429 with how long to wait.
    with session_scope() as session:
        try:
            ratelimit.record_attempt(session, kind, ratelimit.client_key(request))
        except ratelimit.RateLimited as exc:
            minutes = max(1, round(exc.retry_after_s / 60))
            raise HTTPException(
                429,
                detail=f"Too many attempts from this address. Try again in {minutes} "
                f"minute{'s' if minutes != 1 else ''}.",
                headers={"Retry-After": str(exc.retry_after_s)},
            ) from exc


def _memberships(session: Session, user_id: str) -> list[dict]:
    pairs = workspaces_of(session, user_id)
    rows = {
        w.id: w
        for w in session.exec(select(Workspace).where(col(Workspace.id).in_([w for w, _ in pairs])))
    }
    return [{**workspace_out(rows[w]), "role": role} for w, role in pairs if w in rows]


@router.post("/signup", response_model=SignupOut)
def signup(body: SignupIn, request: Request) -> dict:
    """Create an account with its first workspace, and sign in.

    The workspace is called "<name>'s workspace" and the person is its owner.

    Args:
        body: Email, password (at least 10 characters) and name.
        request: The HTTP request, for the caller's address.

    Returns:
        The session `token`, the `user` and the new `workspace`.

    Raises:
        HTTPException: 400 if the email does not look like one, the password
            is too short or the name is empty; 409 if an account already
            has this email; 429 after 10 attempts from one address in 10
            minutes.
    """
    _limit(request, "signup")
    try:
        with session_scope() as session:
            user, workspace = create_account(session, body.email, body.password, body.name)
            token = start_session(session, user)
            session.flush()
            return {"token": token, "user": user_out(user), "workspace": workspace_out(workspace)}
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    except (EmailTaken, IntegrityError) as exc:
        # IntegrityError: the same email signed up twice at the same moment.
        raise HTTPException(
            409, detail="An account with this email already exists. Log in instead."
        ) from exc


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, request: Request) -> dict:
    """Sign in with an email and password.

    A wrong password and an unknown email get the same answer.

    Args:
        body: Email (any case) and password.
        request: The HTTP request, for the caller's address.

    Returns:
        The session `token` and the `user`.

    Raises:
        HTTPException: 401 "Email or password is wrong."; 429 after 10
            attempts from one address in 10 minutes.
    """
    _limit(request, "login")
    with session_scope() as session:
        user = check_login(session, body.email, body.password)
        if user is None:
            raise HTTPException(401, detail=WRONG_LOGIN)
        token = start_session(session, user)
        return {"token": token, "user": user_out(user)}


@router.post("/logout", status_code=204)
def logout(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Response:
    """End the session whose token came with the request, so it stops working.

    Logging out without a session, or twice, is not an error.

    Returns:
        204 with no content.
    """
    if credentials is not None and credentials.credentials:
        with session_scope() as session:
            end_session(session, credentials.credentials)
    return Response(status_code=204)


@router.get("/me", response_model=MeOut)
def me(user: Annotated[SessionUser, Depends(session_user)]) -> dict:
    """Return the signed-in person and the workspaces they belong to.

    Args:
        user: The person, from the session token.

    Returns:
        The `user`, and their `workspaces` with their role in each, in the
        order they joined them. `workspaces` is empty if they belong to none.

    Raises:
        HTTPException: 401 when there is no valid session.
    """
    with session_scope() as session:
        account = session.get(User, user.id)
        if account is None:  # deleted while the request was on its way
            raise HTTPException(401, detail="Log in to continue.")
        return {"user": user_out(account), "workspaces": _memberships(session, user.id)}


@router.post("/guest", response_model=GuestOut)
def guest(request: Request) -> dict:
    """Try the product without an account: a guest with a private copy of the demo.

    The guest gets a workspace of their own holding a fresh copy of the
    made-up sample project, already read, and a made-up company library
    (QA checklist, details register, windows schedule, past project notes)
    already processed into the company graph. A guest account has no email or
    password and stops working after 7 days; the session returned is the
    only way back in. The first call on a new database also builds the demo
    template, which takes a few seconds.

    Args:
        request: The HTTP request, for the caller's address.

    Returns:
        The session `token`, the guest `user`, their `workspace` and the
        demo `project` to open.

    Raises:
        HTTPException: 429 after 10 guest starts from one address in 10
            minutes; 503 if the demo cannot be built on this server.
    """
    _limit(request, "guest")
    template_id = ensure_demo_template()  # before anything is created: 503 leaves nothing behind
    with session_scope() as session:
        user, workspace = create_guest(session)
        project = copy_demo_into(session, template_id, workspace.id, company_pack=True)
        token = start_session(session, user)
        session.flush()
        return {
            "token": token,
            "user": user_out(user),
            "workspace": workspace_out(workspace),
            "project": project_out(project),
        }
