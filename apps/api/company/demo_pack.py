"""The made-up company pack every guest workspace starts with (`apps/api/demo/company/`).

Six invented documents (`docs/company-knowledge-v2.md` section 6), made by
`apps/api/demo/make_company_samples.py` except the checklist:

    Requirements
    certifier-documentation-requirements.pdf  a made-up certifier's 25 numbered
                                              documentation requirements
    office-qa-checklist.md                    Sample Design Studio's QA checklist
    Past reviews
    certifier-review-3-ridge-lane.pdf         a certifier's markups on four sheets
                                              of a past house (clouds, boxes,
                                              callouts, notes, a reply)
    engineer-markup-3-ridge-lane.pdf          the engineer's markups on its
                                              structural plan
    certifier-rfi-letter-14-banksia-ct.pdf    a request for information, eight items
    rfi-register-past-jobs.xlsx               20 register rows from three past jobs

`seed_demo_company_pack()` adds them to a workspace's library already
processed offline: the requirements read, indexed and their checks proposed
(unconfirmed, as for any upload: a person switches them on); the past
reviews' comments read, grouped into recurring problems with their checks,
and indexed. So a new guest sees what the Company agent follows and what it
has learned without a model key. Nothing about them is real.
"""

from __future__ import annotations

import logging

from sqlmodel import Session, col, select

import storage
from company.pipeline import create_document, process_document_now
from config import API_DIR
from index.models import CompanyDocument

log = logging.getLogger("drc.company.demo")

DEMO_DIR = API_DIR / "demo" / "company"
DEMO_FILES: tuple[tuple[str, str], ...] = (
    ("certifier-documentation-requirements.pdf", "requirements"),
    ("office-qa-checklist.md", "requirements"),
    ("certifier-review-3-ridge-lane.pdf", "past_review"),
    ("engineer-markup-3-ridge-lane.pdf", "past_review"),
    ("certifier-rfi-letter-14-banksia-ct.pdf", "past_review"),
    ("rfi-register-past-jobs.xlsx", "past_review"),
)

_blobs: dict[str, str] = {}  # file name -> blob URL: each file is stored once per process


def _blob(name: str, data: bytes) -> str:
    if name not in _blobs:
        _blobs[name] = storage.save_bytes(data, name)
    return _blobs[name]


def seed_demo_company_pack(session: Session, workspace_id: str) -> list[str]:
    """Add the made-up company pack to a workspace's library, processed; the caller commits.

    Does nothing when the workspace already has company-wide documents. A
    file that is missing or cannot be processed is left out (and logged); the
    others are still added. Processing runs in the caller's request (about a
    second for the whole pack).

    Args:
        session: Open database session (flushed, not committed).
        workspace_id: The workspace, e.g. a new guest's.

    Returns:
        The ids of the documents added, in `DEMO_FILES` order. Empty when
        the workspace already had a library.
    """
    existing = session.exec(
        select(CompanyDocument.id).where(
            CompanyDocument.workspace_id == workspace_id, col(CompanyDocument.project_id).is_(None)
        )
    ).first()
    if existing is not None:
        return []
    added: list[str] = []
    for name, kind in DEMO_FILES:
        path = DEMO_DIR / name
        if not path.is_file():
            log.warning("demo company file missing name=%s", name)
            continue
        data = path.read_bytes()
        try:
            with session.begin_nested():
                doc = create_document(
                    session,
                    workspace_id=workspace_id,
                    project_id=None,
                    blob_url=_blob(name, data),
                    file_name=name,
                    kind=kind,
                    uploaded_by=None,
                )
                process_document_now(session, doc, data)
                doc.extraction = {**(doc.extraction or {}), "demo": True}
                session.add(doc)
                session.flush()
                added.append(doc.id)
        except Exception as exc:  # noqa: BLE001 - a demo file must not stop a guest's start
            log.warning("demo company file not added name=%s error=%s", name, type(exc).__name__)
    log.info("demo company pack added workspace=%s documents=%d", workspace_id, len(added))
    return added
