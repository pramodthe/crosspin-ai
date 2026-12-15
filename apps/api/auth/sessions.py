"""Session tokens: start one, find its account, end it.

A token is 43 random URL-safe characters (`secrets.token_urlsafe(32)`),
given to the browser once, which sends it back as `Authorization: Bearer
<token>`. The `session` table keeps only its SHA-256 hash.

A session lasts 30 days from its last use: using it moves the expiry
forward, at most once a day so a busy page does not write on every request.
A guest's session never outlives the guest account (7 days). Expired
sessions are deleted when they are next presented, and when their account
logs in again.

Usage:

    token = start_session(session, user)      # then session.commit()
    user = user_for_token(session, token)     # None when unknown or expired
    end_session(session, token)
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlmodel import Session, col, select

from index.models import AuthSession, User, utcnow

SESSION_TTL = timedelta(days=30)
GUEST_TTL = timedelta(days=7)
_SLIDE_AT_MOST_EVERY = timedelta(days=1)


def token_hash(token: str) -> str:
    """Return the SHA-256 hex digest of a session token, the form that is stored."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def aware(value: datetime) -> datetime:
    """Return a time with its time zone; SQLite gives times back without one (they are UTC)."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _expiry(user: User, now: datetime) -> datetime:
    expires = now + SESSION_TTL
    if user.expires_at is not None:
        expires = min(expires, aware(user.expires_at))
    return expires


def start_session(session: Session, user: User) -> str:
    """Add a new session for an account and return its token.

    The caller commits. The token is returned only here; it cannot be read
    back from the database later.

    Args:
        session: Open database session.
        user: The account, already flushed (it needs its id).

    Returns:
        The token to give the browser, 43 URL-safe characters.
    """
    token = secrets.token_urlsafe(32)
    now = utcnow()
    session.add(
        AuthSession(
            user_id=user.id,
            token_hash=token_hash(token),
            created_at=now,
            last_used_at=now,
            expires_at=_expiry(user, now),
        )
    )
    return token


def user_for_token(session: Session, token: str, now: datetime | None = None) -> User | None:
    """Return the account a token belongs to, sliding the session's expiry forward.

    An expired session, or one whose guest account has expired, is deleted
    and counts as unknown. This may commit `session`.

    Args:
        session: Open database session.
        token: The token from the `Authorization` header.
        now: The current time; None reads the clock (tests pass one).

    Returns:
        The account, or None when the token is unknown or expired.
    """
    now = now or utcnow()
    row = session.exec(
        select(AuthSession).where(AuthSession.token_hash == token_hash(token))
    ).first()
    if row is None:
        return None
    user = session.get(User, row.user_id)
    expired = aware(row.expires_at) <= now
    if user is None or expired or (user.expires_at and aware(user.expires_at) <= now):
        session.delete(row)
        session.commit()
        return None
    new_expiry = _expiry(user, now)
    if new_expiry - aware(row.expires_at) >= _SLIDE_AT_MOST_EVERY:
        row.expires_at = new_expiry
        row.last_used_at = now
        session.add(row)
        session.commit()
    return user


def end_session(session: Session, token: str) -> bool:
    """Delete the session of a token, so it stops working at once.

    The caller commits.

    Args:
        session: Open database session.
        token: The token from the `Authorization` header.

    Returns:
        True when a session was deleted, False when the token was unknown.
    """
    result = session.exec(
        delete(AuthSession).where(col(AuthSession.token_hash) == token_hash(token))
    )
    return bool(result.rowcount)


def delete_expired_sessions(session: Session, user_id: str, now: datetime | None = None) -> None:
    """Delete one account's expired sessions; the caller commits.

    Args:
        session: Open database session.
        user_id: The account.
        now: The current time; None reads the clock.
    """
    session.exec(
        delete(AuthSession).where(
            col(AuthSession.user_id) == user_id, col(AuthSession.expires_at) <= (now or utcnow())
        )
    )
