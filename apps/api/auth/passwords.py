"""Hash and check passwords with scrypt from Python's standard library.

A stored hash reads "scrypt$16384$8$1$<salt>$<key>": the scrypt cost
parameters, a random 16-byte salt and the 64-byte derived key, both in
base64. Keeping the parameters in the string means they can be raised later
for new passwords while old hashes still check.

Each hash takes about 16 MB of memory and a few tens of milliseconds, on
purpose: that is what makes guessing slow. Nothing here logs a password.

Usage:

    stored = hash_password("correct horse battery")
    verify_password("correct horse battery", stored)   # True
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

N, R, P = 2**14, 8, 1  # scrypt cost: CPU and memory (n), block size (r), parallelism (p)
KEY_BYTES = 64
SALT_BYTES = 16
MIN_LENGTH = 10
MAX_LENGTH = 1024  # longer input is refused rather than hashed
_MAX_MEMORY = 64 * 1024 * 1024  # OpenSSL's default ceiling (32 MB) is too close to 16 MB

# Used to spend the same time on an unknown email as on a wrong password.
_DUMMY_SALT = b"\x00" * SALT_BYTES


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int, length: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=length, maxmem=_MAX_MEMORY
    )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def password_problem(password: str) -> str | None:
    """Say what is wrong with a new password, in words for the person typing it.

    Args:
        password: The password as typed, e.g. "correct horse battery".

    Returns:
        A message such as "Use at least 10 characters for the password.", or
        None when the password can be used.
    """
    if len(password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters for the password."
    if len(password) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters for the password."
    return None


def hash_password(password: str) -> str:
    """Return the string to store for a new password, with a fresh random salt.

    Args:
        password: The password, already checked with `password_problem`.

    Returns:
        "scrypt$16384$8$1$<salt>$<key>"; two calls with the same password
        give different strings.
    """
    salt = secrets.token_bytes(SALT_BYTES)
    key = _scrypt(password, salt, N, R, P, KEY_BYTES)
    return f"scrypt${N}${R}${P}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored: str | None) -> bool:
    """Check a password against a stored hash, in constant time.

    With no stored hash (an unknown email, or a guest account) the same
    scrypt work is still done, so the answer takes as long as a wrong
    password and does not tell whether the email exists.

    Args:
        password: The password as typed.
        stored: The account's `password_hash`; None when there is no account.

    Returns:
        True only when `stored` is a well-formed scrypt hash of `password`.
    """
    if len(password) > MAX_LENGTH:
        return False
    try:
        scheme, n, r, p, salt, key = (stored or "").split("$")
        expected = base64.b64decode(key, validate=True)
        params = (int(n), int(r), int(p), base64.b64decode(salt, validate=True))
        if scheme != "scrypt" or not expected:
            raise ValueError("not a scrypt hash")
    except ValueError:
        _scrypt(password, _DUMMY_SALT, N, R, P, KEY_BYTES)
        return False
    n_, r_, p_, salt_ = params
    actual = _scrypt(password, salt_, n_, r_, p_, len(expected))
    return hmac.compare_digest(actual, expected)
