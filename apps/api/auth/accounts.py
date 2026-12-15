"""Accounts: sign up, check a log-in, start a guest, and give a workspace an owner.

The functions here change the database and leave committing to the caller,
so an endpoint can make an account, its first workspace and its session in
one transaction. No email is sent: there is no address check and no
password reset in this version.

Usage:

    user, workspace = create_account(session, "sam@example.com", "a long password", "Sam")
    user = check_login(session, "Sam@Example.com", "a long password")   # None if wrong
"""

from __future__ import annotations

import re

from sqlmodel import Session, col, select

from auth.passwords import hash_password, password_problem, verify_password
from auth.sessions import GUEST_TTL, delete_expired_sessions
from index.models import User, Workspace, WorkspaceMember, utcnow

MAX_EMAIL = 254
MAX_NAME = 80
GUEST_NAME = "Guest"
# One "@", no spaces, and a dot in the part after it: enough to catch typing
# mistakes. Whether the address is real is not checked (no email is sent).
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class EmailTaken(Exception):
    """An account with this email already exists."""


def normalise_email(email: str) -> str:
    """Return an email address in the form it is stored and looked up in.

    Args:
        email: As typed, e.g. "  Sam@Example.COM ".

    Returns:
        Trimmed and in lower case, e.g. "sam@example.com".

    Raises:
        ValueError: If it does not look like an email address, in words for
            the person typing it.
    """
    value = email.strip().lower()
    if len(value) > MAX_EMAIL or not _EMAIL.match(value):
        raise ValueError("Enter an email address, e.g. sam@example.com.")
    return value


def clean_name(name: str) -> str:
    """Return a display name with runs of spaces made single, e.g. "Sam  Drafter" -> "Sam Drafter".

    Raises:
        ValueError: If the name is empty or longer than 80 characters.
    """
    value = " ".join(name.split())
    if not value:
        raise ValueError("Enter your name.")
    if len(value) > MAX_NAME:
        raise ValueError(f"Use at most {MAX_NAME} characters for your name.")
    return value


def add_workspace(session: Session, name: str, owner: User | None) -> Workspace:
    """Add a workspace and make its creator its owner; the caller commits.

    Args:
        session: Open database session.
        name: The workspace's name, e.g. "Sam's workspace"; cut to 200 characters.
        owner: The person creating it; None (accounts off, no session) makes a
            workspace with no owner and no members.

    Returns:
        The new workspace, flushed so it has its id.
    """
    workspace = Workspace(name=name[:200], owner_id=owner.id if owner else None)
    session.add(workspace)
    session.flush()
    if owner is not None:
        session.add(WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="owner"))
        session.flush()
    return workspace


def create_account(
    session: Session, email: str, password: str, name: str
) -> tuple[User, Workspace]:
    """Add an account with its first workspace, "<name>'s workspace"; the caller commits.

    Args:
        session: Open database session.
        email: As typed; stored in lower case.
        password: As typed; at least 10 characters. Only its scrypt hash is stored.
        name: The person's name, e.g. "Sam Drafter".

    Returns:
        (the account, its workspace), both flushed.

    Raises:
        ValueError: If the email, password or name cannot be used; the
            message says why.
        EmailTaken: If an account already has this email.
    """
    email = normalise_email(email)
    name = clean_name(name)
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    if session.exec(select(User.id).where(col(User.email) == email)).first() is not None:
        raise EmailTaken(email)
    user = User(email=email, name=name, password_hash=hash_password(password))
    user.last_login_at = user.created_at
    session.add(user)
    session.flush()
    workspace = add_workspace(session, f"{name}'s workspace", user)
    return user, workspace


def check_login(session: Session, email: str, password: str) -> User | None:
    """Return the account an email and password belong to, or None.

    An unknown email and a wrong password both give None, after the same
    amount of work, so the answer does not tell whether the email exists.
    On success the account's expired sessions are cleared and its last
    log-in time is set; the caller commits.

    Args:
        session: Open database session.
        email: As typed; compared in lower case.
        password: As typed.

    Returns:
        The account, or None.
    """
    try:
        email = normalise_email(email)
    except ValueError:
        verify_password(password, None)
        return None
    user = session.exec(select(User).where(col(User.email) == email)).first()
    stored = user.password_hash if user is not None and not user.is_guest else None
    if not verify_password(password, stored) or user is None:
        return None
    now = utcnow()
    user.last_login_at = now
    session.add(user)
    delete_expired_sessions(session, user.id, now)
    return user


def create_guest(session: Session) -> tuple[User, Workspace]:
    """Add a guest account that expires in 7 days, with its own workspace; the caller commits.

    A guest has no email and no password, so the session given now is the
    only way back in. What a guest made is not deleted when the account
    expires; it just cannot be opened any more.

    Args:
        session: Open database session.

    Returns:
        (the guest account, its workspace "Guest workspace"), both flushed.
    """
    now = utcnow()
    user = User(name=GUEST_NAME, is_guest=True, expires_at=now + GUEST_TTL, last_login_at=now)
    session.add(user)
    session.flush()
    workspace = add_workspace(session, "Guest workspace", user)
    return user, workspace


def user_out(user: User) -> dict:
    """Return an account as `UserOut`: id, email, name, is_guest, created_at, expires_at.

    The password hash is never included.
    """
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "is_guest": user.is_guest,
        "created_at": user.created_at.isoformat(),
        "expires_at": user.expires_at.isoformat() if user.expires_at else None,
    }
