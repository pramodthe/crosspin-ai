"""The server secret, and signed, expiring links to stored files.

PDF.js and plain `<a href>` links fetch files by URL and cannot send the
session header, so `storage.browser_url` gives them a link that carries its
own proof instead:

    /files/<key>?exp=<unix time>&sig=<signature>

`sig` is an HMAC-SHA256 of the key and the expiry time made with the server
secret, so a link cannot be changed to another file or a later time, and it
stops working at `exp`. Anyone holding a link can use it until then (like a
presigned S3 link), which is why links last about an hour.

The expiry is rounded up to the next quarter of `FILE_URL_EXPIRES_S`, so the
same file gets the same link for a while. The browser caches PDFs by link,
and a link that changed on every request would make it download the same
drawing again each time the project is reloaded. A link therefore works for
at least `FILE_URL_EXPIRES_S` seconds and at most a quarter longer.

The secret comes from `SECRET_KEY`. In development, when it is not set, a
random one is kept in `apps/api/.data/secret_key` (made on first start); in
production (`APP_ENV=production`) the API refuses to start without it.
Neither the secret nor a signature is ever logged: uvicorn's access log
prints each request's full address, so `hide_signatures_in_logs()` (called
when the app is imported) replaces `sig=...` there with `sig=<hidden>`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from pathlib import Path
from typing import Literal

from config import API_DIR, get_settings

DEV_SECRET_FILE = API_DIR / ".data" / "secret_key"
MIN_SECRET_LENGTH = 32
APP_ENVS = ("development", "production")

_dev_secret: dict[Path, bytes] = {}


def development_secret(path: Path = DEV_SECRET_FILE) -> bytes:
    """Return the development secret kept in a file, creating it on first use.

    Two processes starting at once agree on one secret: the file is created
    exclusively, and the one that loses the race reads what the other wrote.

    Args:
        path: Where the secret lives, by default `apps/api/.data/secret_key`.

    Returns:
        The secret's bytes: 64 random URL-safe characters.
    """
    if path in _dev_secret:
        return _dev_secret[path]
    value = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    if not value:
        path.parent.mkdir(parents=True, exist_ok=True)
        value = secrets.token_urlsafe(48)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            value = path.read_text(encoding="utf-8").strip()
        else:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(value + "\n")
    _dev_secret[path] = value.encode("utf-8")
    return _dev_secret[path]


def server_secret() -> bytes:
    """Return the secret that signs file links.

    Returns:
        `SECRET_KEY` when it is set, else (in development only) the secret
        kept in `apps/api/.data/secret_key`.

    Raises:
        RuntimeError: In production with no `SECRET_KEY`.
    """
    settings = get_settings()
    if settings.secret_key:
        return settings.secret_key.encode("utf-8")
    if settings.is_production:
        raise RuntimeError("SECRET_KEY must be set when APP_ENV=production.")
    return development_secret()


def check_configuration() -> str:
    """Validate the account settings at start-up, before serving any request.

    Returns:
        A short description for the start-up log, e.g. "accounts on".

    Raises:
        ValueError: If `APP_ENV` is unknown, or in production when
            `SECRET_KEY` is missing or shorter than 32 characters or
            `AUTH_REQUIRED` is off. The message names the variable to fix.
    """
    settings = get_settings()
    if settings.app_env not in APP_ENVS:
        raise ValueError(
            f'APP_ENV must be "development" or "production", not {settings.app_env!r}.'
        )
    if settings.is_production:
        if not settings.secret_key:
            raise ValueError(
                "APP_ENV=production needs SECRET_KEY, a long random value that signs file "
                "links. Make one with: python -c 'import secrets; print(secrets.token_urlsafe(48))'"
            )
        if len(settings.secret_key) < MIN_SECRET_LENGTH:
            raise ValueError(f"SECRET_KEY must be at least {MIN_SECRET_LENGTH} characters long.")
        if not settings.auth_required:
            raise ValueError("AUTH_REQUIRED=0 is not allowed when APP_ENV=production.")
    server_secret()  # in development, makes the secret file now rather than on first use
    return "accounts on" if settings.auth_required else "accounts off (AUTH_REQUIRED=0)"


def file_link_expiry(now: float | None = None) -> int:
    """Return when a file link made now stops working, as a Unix time.

    Args:
        now: The current Unix time; None reads the clock.

    Returns:
        A Unix time between `FILE_URL_EXPIRES_S` and 1.25 times that from
        now, rounded so links made close together share it.
    """
    ttl = get_settings().file_url_expires_s
    step = max(1, ttl // 4)
    current = int(time.time() if now is None else now)
    return ((current + ttl) // step + 1) * step


def sign_file_link(key: str, expires: int) -> str:
    """Return the signature for a link to one stored file.

    Args:
        key: The storage key, e.g. "3f2a...c9/set-a.pdf" (not URL-encoded).
        expires: When the link stops working, as a Unix time.

    Returns:
        43 URL-safe characters (an HMAC-SHA256 in base64 without padding).
    """
    message = f"file\n{key}\n{expires}".encode()
    digest = hmac.new(server_secret(), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def check_file_link(
    key: str, expires: str | None, signature: str | None, now: float | None = None
) -> Literal["ok", "expired", "invalid"]:
    """Check the `exp` and `sig` of a file link against its key.

    Args:
        key: The storage key from the link's path.
        expires: The link's `exp` value, e.g. "1765843200"; None if missing.
        signature: The link's `sig` value; None if missing.
        now: The current Unix time; None reads the clock.

    Returns:
        "ok" for a link this server signed that has not expired yet,
        "expired" for one it signed whose time has passed, "invalid" for
        anything else (missing, changed, or signed with another secret).
    """
    if not expires or not signature or not (expires.isascii() and expires.isdigit()):
        return "invalid"
    expected = sign_file_link(key, int(expires))
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        return "invalid"
    current = time.time() if now is None else now
    return "ok" if int(expires) > current else "expired"


_SIGNATURE = re.compile(r"([?&]sig=)[^&\s\"]*")


def redact_signatures(text: str) -> str:
    """Return text with every file-link signature hidden, e.g. "?sig=abc" -> "?sig=<hidden>"."""
    return _SIGNATURE.sub(r"\1<hidden>", text)


class HideSignatures(logging.Filter):
    """A logging filter that hides file-link signatures in a record's message and arguments."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Rewrite the record in place; always keep it."""
        if isinstance(record.msg, str):
            record.msg = redact_signatures(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                redact_signatures(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def hide_signatures_in_logs(logger_name: str = "uvicorn.access") -> None:
    """Make a logger hide file-link signatures; calling it twice adds one filter.

    Args:
        logger_name: The logger that prints request addresses, by default
            uvicorn's access log.
    """
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, HideSignatures) for f in logger.filters):
        logger.addFilter(HideSignatures())
