"""Registering an uploaded PDF as a document with one sheet revision per page.

`register_document` opens the stored file once to count pages and read page
sizes; the pages are read later, one request each, by
`reader.pipeline.ingest_sheet_revision`.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

import storage
from index.models import DISCIPLINES, Document, SheetRevision
from reader.pymupdf_backend import PyMuPdfBackend

log = logging.getLogger(__name__)


def register_document(
    session: Session, project_id: str, blob_url: str, file_name: str, discipline: str
) -> tuple[Document, list[SheetRevision]]:
    """Open an uploaded PDF and create its document and per-page sheet revisions.

    Adds the rows to the session and flushes; the caller commits.

    Args:
        session: Open database session.
        project_id: The project the file belongs to.
        blob_url: Where the file is stored, from `storage.save_bytes`.
        file_name: The original file name, e.g. "set-a-architectural.pdf".
        discipline: "architectural" or "structural".

    Returns:
        The document and its sheet revisions (status "waiting"), in page order.

    Raises:
        ValueError: If the file is not a PDF or cannot be opened; the message
            says why, for the user (R1.5). Also for an unknown discipline.
    """
    if discipline not in DISCIPLINES:
        raise ValueError("Choose a discipline: architectural or structural.")
    try:
        data = storage.read_bytes(blob_url)
    except FileNotFoundError as exc:
        raise ValueError("The uploaded file was not found; please upload it again.") from exc
    doc = PyMuPdfBackend().open(data)  # raises ValueError with a reason
    try:
        sizes = [doc.page_size(i) for i in range(doc.page_count())]
    finally:
        doc.close()
    document = Document(
        project_id=project_id,
        blob_url=blob_url,
        file_name=file_name,
        discipline=discipline,
        page_count=len(sizes),
    )
    session.add(document)
    revisions = []
    for i, (w, h) in enumerate(sizes):
        rev = SheetRevision(
            project_id=project_id,
            document_id=document.id,
            page_index=i,
            discipline=discipline,
            status="waiting",
            width_pt=w,
            height_pt=h,
        )
        session.add(rev)
        revisions.append(rev)
    session.flush()
    log.info("registered document %s with %d pages", document.id, len(sizes))
    return document, revisions
