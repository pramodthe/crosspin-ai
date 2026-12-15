"""File endpoints: upload a file to storage and serve stored files.

See docs/contract.md section 3.1 (`POST /uploads`, `GET /files/{key}`).

`GET /files/{key}` needs no session header, because PDF.js and plain links
fetch files by URL; instead each link carries an expiry time and a signature
(`auth/signing.py`), and the API gives out such links only to people who may
see the file. With `AUTH_REQUIRED=0` unsigned links work too.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

import storage
from auth.access import require_user
from auth.signing import check_file_link
from config import get_settings

router = APIRouter(tags=["files"])

MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # R1.2
ALLOWED_SUFFIXES = {".pdf", ".docx", ".txt", ".md", ".csv", ".xlsx"}
_CHUNK = 1024 * 1024


@router.post("/uploads", dependencies=[Depends(require_user)])
def upload(file: UploadFile = File(...)) -> dict:  # noqa: B008 - FastAPI's way to declare a file
    """Store an uploaded drawing PDF or company document (up to 100 MB).

    Company documents may be PDF, Word (.docx), text, Markdown, CSV or Excel
    (.xlsx); they are read up to 50 MB.

    Raises:
        HTTPException: 400 for a file of another type, an empty file, one
            over 100 MB, or a ".pdf" that is not a PDF; 401 without a session.
    """
    name = file.filename or "upload"
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            400,
            detail="Upload a PDF drawing, or a company document as .pdf, .docx, .txt, .md, "
            ".csv or .xlsx.",
        )
    chunks, size = [], 0
    while True:
        chunk = file.file.read(_CHUNK)
        if not chunk:
            break
        size += len(chunk)
        if size > MAX_UPLOAD_BYTES:
            raise HTTPException(400, detail="This file is larger than 100 MB.")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(400, detail="This file is empty.")
    if suffix == ".pdf" and not data.lstrip()[:5].startswith(b"%PDF"):
        raise HTTPException(400, detail="This file is not a PDF, although its name ends in .pdf.")
    blob_url = storage.save_bytes(data, name)
    return {"blob_url": blob_url, "file_name": name, "size": size}


@router.get("/files/{key:path}")
def get_file(
    key: str,
    exp: Annotated[
        str | None, Query(description="When the link stops working, as a Unix time.")
    ] = None,
    sig: Annotated[
        str | None, Query(description="The link's signature, made by the API with its secret.")
    ] = None,
) -> FileResponse:
    """Return a stored file's bytes with a content type from its extension.

    The link must be one the API gave out (a `file_url`) and not have
    expired; links last about an hour, so a page open longer loads the
    project again for fresh ones.

    Args:
        key: The part of a local blob URL after `local://`, e.g. `<id>/set-a.pdf`.
        exp: When the link stops working, as a Unix time.
        sig: The link's signature.

    Raises:
        HTTPException: 403 if the link has expired, or its signature is
            missing or does not match; 404 if no file is stored there.
    """
    if get_settings().auth_required or exp is not None or sig is not None:
        # The signature is checked before the file is looked for, so a
        # refused link says nothing about whether the file exists.
        status = check_file_link(key, exp, sig)
        if status == "expired":
            raise HTTPException(
                403, detail="This file link has expired. Reload the page to get a new one."
            )
        if status != "ok":
            raise HTTPException(
                403, detail="This file link is not valid. Reload the page to get a new one."
            )
    try:
        path = storage.path_for_key(key)
    except FileNotFoundError as exc:
        raise HTTPException(404, detail="File not found.") from exc
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if path.suffix.lower() == ".md":
        media_type = "text/markdown"
    return FileResponse(
        path, media_type=media_type, filename=path.name, content_disposition_type="inline"
    )
