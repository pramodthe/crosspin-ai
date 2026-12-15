"""A simple limit on sign-ups, log-ins and guest starts per IP address.

Each attempt, successful or not, is one `auth_attempt` row. An IP address
may make `LIMIT` attempts of one kind in `WINDOW`; the next one is refused
with 429 until the oldest attempt in the window is old enough. Rows older
than the window are deleted as new attempts arrive, so the table stays small.

The IP address is the one the API sees (`request.client.host`). Behind a
proxy, start uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy>`
so that is the visitor's address and not the proxy's. Only a SHA-256 hash of
the address is stored.

This is a speed bump, not a defence against a distributed attack: the count
and the insert are not one atomic step, and many addresses get many tries.
"""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta

from fastapi import Request
from sqlalchemy import delete, func
from sqlmodel import Session, col, select

from auth.sessions import aware
from index.models import AuthAttempt, utcnow

LIMIT = 10
WINDOW = timedelta(minutes=10)
KINDS = ("login", "signup", "guest")


class RateLimited(Exception):
    """Too many attempts of one kind from one address.

    Attributes:
        retry_after_s: Seconds until the next attempt will be accepted.
    """

    def __init__(self, retry_after_s: int):
        super().__init__(f"Too many attempts; try again in {retry_after_s} s.")
        self.retry_after_s = retry_after_s


def client_key(request: Request) -> str:
    """Return the stored form of the caller's address: its SHA-256 hex digest."""
    host = request.client.host if request.client else "unknown"
    return hashlib.sha256(host.encode("utf-8")).hexdigest()


def record_attempt(session: Session, kind: str, key: str, now: datetime | None = None) -> None:
    """Count one attempt, or refuse it when the address has used up its attempts.

    Commits `session`: the attempt counts even if the request then fails.

    Args:
        session: Open database session.
        kind: "login", "signup" or "guest".
        key: The caller's address from `client_key`.
        now: The current time; None reads the clock (tests pass one).

    Raises:
        RateLimited: If `LIMIT` attempts of this kind came from this address
            in the last `WINDOW`. Nothing is recorded then.
        ValueError: If `kind` is not one of `KINDS`.
    """
    if kind not in KINDS:
        raise ValueError(f"Unknown kind of attempt: {kind!r}.")
    now = now or utcnow()
    start = now - WINDOW
    session.exec(delete(AuthAttempt).where(col(AuthAttempt.created_at) < start))
    count, oldest = session.exec(
        select(func.count(col(AuthAttempt.id)), func.min(col(AuthAttempt.created_at))).where(
            col(AuthAttempt.kind) == kind,
            col(AuthAttempt.client_key) == key,
            col(AuthAttempt.created_at) >= start,
        )
    ).one()
    if count >= LIMIT:
        session.commit()  # keep the clean-up
        wait = (aware(oldest) + WINDOW - now).total_seconds() if oldest else WINDOW.total_seconds()
        raise RateLimited(max(1, math.ceil(wait)))
    session.add(AuthAttempt(kind=kind, client_key=key, created_at=now))
    session.commit()
