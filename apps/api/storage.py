"""File storage for uploaded PDFs and company documents.

Two backends, chosen by `STORAGE_BACKEND`:

    - "local" (default): files under `Settings.storage_dir`, served by
      `GET /files/{key}` through signed links that expire (see
      `auth/signing.py`). Blob URL: "local://<id>/<name>".
    - "s3": any S3-compatible bucket (AWS S3, Cloudflare R2, Backblaze B2,
      MinIO), set with the `S3_*` variables. Blob URL: "s3://<bucket>/<key>".
      The browser gets a presigned link that stops working after
      `S3_URL_EXPIRES_S` seconds; the bucket itself stays private.

A blob URL is an opaque string kept in the database; only this module
interprets it. Reading and linking go by the URL's own prefix, not by the
configured backend, so files stored before a switch of backend keep working.

Usage:

    url = save_bytes(pdf_bytes, "set-a.pdf")   # "local://<id>/set-a.pdf"
    data = read_bytes(url)
    link = browser_url(url)    # "http://localhost:8000/files/<id>/set-a.pdf?exp=...&sig=..."

Limits: a file is held in memory whole while it is saved or read (uploads
are capped at 100 MB), and nothing here deletes a stored file.
"""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from auth.signing import file_link_expiry, sign_file_link
from config import get_settings
from index.models import new_id

_PREFIX = "local://"
_S3_PREFIX = "s3://"
BACKENDS = ("local", "s3")

_s3_client: Any = None


def _root() -> Path:
    return get_settings().storage_dir.resolve()


def backend() -> str:
    """Return the configured backend name, "local" or "s3".

    Raises:
        ValueError: If `STORAGE_BACKEND` is neither, or is "s3" with no
            `S3_BUCKET` set.
    """
    settings = get_settings()
    name = settings.storage_backend
    if name not in BACKENDS:
        raise ValueError(f'STORAGE_BACKEND must be "local" or "s3", not {name!r}.')
    if name == "s3" and not settings.s3_bucket:
        raise ValueError("STORAGE_BACKEND=s3 needs S3_BUCKET, the bucket to store files in.")
    return name


def check_configuration() -> str:
    """Validate the storage settings at start-up, without touching the store.

    Returns:
        A short description for the start-up log, e.g. "local" or "s3".

    Raises:
        ValueError: If the settings are not usable, naming the variable to fix.
    """
    return backend()


def set_s3_client(client: Any) -> None:
    """Replace the S3 client, e.g. with a fake in tests; None builds a real one again.

    Args:
        client: An object with `put_object`, `get_object` and
            `generate_presigned_url`, as a boto3 S3 client has.
    """
    global _s3_client
    _s3_client = client


def _s3() -> Any:
    # One client per process: boto3 clients are safe to share between threads.
    global _s3_client
    if _s3_client is None:
        import boto3
        from botocore.config import Config

        settings = get_settings()
        _s3_client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url or None,
            region_name=settings.s3_region or None,
            aws_access_key_id=settings.s3_access_key_id or None,
            aws_secret_access_key=settings.s3_secret_access_key or None,
            # Signature version 4 is the one every S3-compatible service accepts.
            config=Config(signature_version="s3v4"),
        )
    return _s3_client


def safe_file_name(file_name: str) -> str:
    """Return a file name safe to store, e.g. "../My Plan (1).pdf" -> "My Plan _1_.pdf"."""
    base = Path(file_name.replace("\\", "/")).name.strip()
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")
    return (base or "file")[:120]


def _content_type(name: str) -> str:
    if name.lower().endswith(".md"):
        return "text/markdown"
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def save_bytes(data: bytes, file_name: str) -> str:
    """Store a file in the configured backend and return its blob URL.

    Args:
        data: The file's bytes.
        file_name: The original name, e.g. "set-a.pdf"; unsafe characters
            are replaced.

    Returns:
        The blob URL to keep in the database: "local://3f2a...c9/set-a.pdf",
        or "s3://my-bucket/3f2a...c9/set-a.pdf" with the "s3" backend.

    Raises:
        ValueError: If the storage settings are not usable.
    """
    key = new_id()
    name = safe_file_name(file_name)
    if backend() == "s3":
        bucket = get_settings().s3_bucket
        _s3().put_object(
            Bucket=bucket, Key=f"{key}/{name}", Body=data, ContentType=_content_type(name)
        )
        return f"{_S3_PREFIX}{bucket}/{key}/{name}"
    folder = _root() / key
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)
    return f"{_PREFIX}{key}/{name}"


def key_of(blob_url: str) -> str:
    """Return the storage key of a local blob URL, e.g. "<id>/set-a.pdf".

    Raises:
        FileNotFoundError: If the URL is not a "local://" one.
    """
    if not blob_url.startswith(_PREFIX):
        raise FileNotFoundError("Not a stored file.")
    return blob_url[len(_PREFIX) :]


def s3_location(blob_url: str) -> tuple[str, str]:
    """Return the bucket and key of an S3 blob URL.

    Args:
        blob_url: e.g. "s3://my-bucket/3f2a...c9/set-a.pdf".

    Returns:
        (bucket, key), e.g. ("my-bucket", "3f2a...c9/set-a.pdf").

    Raises:
        FileNotFoundError: If the URL is not an "s3://bucket/key" one.
    """
    if not blob_url.startswith(_S3_PREFIX):
        raise FileNotFoundError("Not a file stored in S3.")
    bucket, _, key = blob_url[len(_S3_PREFIX) :].partition("/")
    if not bucket or not key:
        raise FileNotFoundError("Not a file stored in S3.")
    return bucket, key


def path_for_key(key: str) -> Path:
    """Return the file on disk for a local storage key.

    Raises:
        FileNotFoundError: If the key points outside the store or no file is there.
    """
    root = _root()
    path = (root / key).resolve()
    if root not in path.parents or not path.is_file():
        raise FileNotFoundError("No stored file with that key.")
    return path


def read_bytes(blob_url: str) -> bytes:
    """Return the stored file's bytes, from whichever backend the URL names.

    Raises:
        FileNotFoundError: If nothing is stored at `blob_url`.
    """
    if blob_url.startswith(_S3_PREFIX):
        bucket, key = s3_location(blob_url)
        try:
            return _s3().get_object(Bucket=bucket, Key=key)["Body"].read()
        except Exception as exc:
            if _is_missing(exc):
                raise FileNotFoundError("No stored file at that address.") from exc
            raise
    return path_for_key(key_of(blob_url)).read_bytes()


def _is_missing(exc: Exception) -> bool:
    # botocore reports a missing object as a ClientError with one of these codes.
    error = getattr(exc, "response", None) or {}
    code = str(error.get("Error", {}).get("Code", "")) if isinstance(error, dict) else ""
    return code in ("NoSuchKey", "404", "NotFound", "NoSuchBucket")


def browser_url(blob_url: str) -> str:
    """Return an address the browser can fetch the file from.

    Args:
        blob_url: A blob URL from `save_bytes`.

    Returns:
        For a local file, ".../files/<key>?exp=<unix time>&sig=<signature>"
        on this API, a link that works for about `FILE_URL_EXPIRES_S`
        seconds (with `AUTH_REQUIRED=0`, plain ".../files/<key>"). For an S3
        file, a presigned link that works for `S3_URL_EXPIRES_S` seconds.
        Either way a page left open longer must load the project again to
        get fresh links. Any other string comes back unchanged.
    """
    if blob_url.startswith(_S3_PREFIX):
        try:
            bucket, key = s3_location(blob_url)
        except FileNotFoundError:
            return blob_url
        name = key.rsplit("/", 1)[-1]
        return _s3().generate_presigned_url(
            "get_object",
            Params={
                "Bucket": bucket,
                "Key": key,
                # Open in the browser (PDF.js fetches it) instead of downloading.
                "ResponseContentDisposition": f'inline; filename="{name}"',
                "ResponseContentType": _content_type(name),
            },
            ExpiresIn=get_settings().s3_url_expires_s,
        )
    try:
        key = key_of(blob_url)
    except FileNotFoundError:
        return blob_url
    settings = get_settings()
    link = f"{settings.public_api_url.rstrip('/')}/files/{quote(key)}"
    if not settings.auth_required:
        return link
    expires = file_link_expiry()
    return f"{link}?exp={expires}&sig={sign_file_link(key, expires)}"
