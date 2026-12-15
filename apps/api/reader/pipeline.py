"""Drawing reader pipeline: one PDF page in, elements in the index out.

`ingest_sheet_revision` reads one page with `reader.extract.read_page` and
stores the result: views, elements with millimetre values, snap segments,
layers, warnings and counts. It then attaches the page to its sheet by sheet
number (a new sheet, or a new revision of an existing one).

Logs carry ids, timings and counts only, never drawing text (R21.6).
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace

from sqlmodel import Session, col, delete, select

import storage
from config import get_settings
from index.models import (
    Document,
    Element,
    Link,
    Project,
    Sheet,
    SheetRevision,
    SnapGeometry,
    View,
    Workspace,
    new_id,
    utcnow,
)
from index.sheets import attach_revision, element_fingerprint, recompute_world, world_values
from knowledge.indexing import index_sheet_revision
from llm.client import LlmClient
from reader.extract import PageReading, read_page
from reader.page import ElementDraft
from reader.pymupdf_backend import PyMuPdfBackend
from reader.vision import DrawingList, VisionTitleReader
from reader.vision_sheet import VisionSheetReader

log = logging.getLogger(__name__)


def _r(v: float) -> float:
    return round(float(v), 3)


def _clear(session: Session, rev_id: str) -> None:
    old_ids = list(session.exec(select(Element.id).where(Element.sheet_revision_id == rev_id)))
    if old_ids:
        session.exec(delete(Link).where(col(Link.from_element_id).in_(old_ids)))
        session.exec(delete(Link).where(col(Link.to_element_id).in_(old_ids)))
        session.exec(delete(Element).where(Element.sheet_revision_id == rev_id))
    session.exec(delete(View).where(View.sheet_revision_id == rev_id))
    session.exec(delete(SnapGeometry).where(SnapGeometry.sheet_revision_id == rev_id))
    session.flush()


def _element(rev: SheetRevision, draft: ElementDraft, sheet_number: str | None) -> Element:
    x, y = draft.point
    attrs = dict(draft.attributes)
    attrs["position_pt"] = [_r(x), _r(y)]
    return Element(
        id=new_id(),
        project_id=rev.project_id,
        sheet_revision_id=rev.id,
        type=draft.type,
        tag=draft.tag,
        tag_kind=draft.tag_kind,
        text=draft.text,
        bbox_pt=[_r(v) for v in draft.bbox],
        attributes=attrs,
        layer=draft.layer,
        confidence=round(float(draft.confidence), 3),
        source="reader",
        fingerprint=element_fingerprint(
            draft.type, draft.tag, sheet_number, draft.attributes, (x, y), draft.text
        ),
    )


def store_reading(
    session: Session, rev: SheetRevision, reading: PageReading, layer_states: dict[str, bool]
) -> None:
    """Replace a revision's stored elements with a new reading and attach it to its sheet.

    Args:
        session: Open database session.
        rev: The sheet revision.
        reading: What the reader found on its page.
        layer_states: Layer name to its default visibility in the PDF.
    """
    _clear(session, rev.id)
    rev.width_pt, rev.height_pt = reading.width_pt, reading.height_pt
    rev.layers = [{"name": n, "on": layer_states.get(n, True)} for n in reading.layers]
    rev.ingested_at = utcnow()
    if reading.status == "unsupported":
        rev.status = "unsupported"
        rev.status_reason = "Not supported: no text layer (scanned, or text flattened to outlines)."
        rev.element_counts = {}
        rev.warnings = reading.warnings
        rev.scale_status = "not_set"
        session.add(rev)
        return
    title = reading.title
    sheet_number = title.value("sheet_number") if title else None
    view = View(
        id=new_id(),
        sheet_revision_id=rev.id,
        name="Main view",
        bbox_pt=[0.0, 0.0, _r(reading.width_pt), _r(reading.height_pt)],
        origin_pt=[0.0, 0.0],
        scale_denominator=reading.scale_denominator,
        source="title_block"
        if title and title.value("scale") and reading.scale_denominator
        else "view_title",
    )
    session.add(view)
    elements = [_element(rev, d, sheet_number) for d in reading.elements]
    for i, j in reading.dimension_links:
        elements[i].attributes = {
            **elements[i].attributes,
            "related_tag_element_id": elements[j].id,
        }
    for el in elements:
        world_values(el, view)
        session.add(el)
    session.add(SnapGeometry(sheet_revision_id=rev.id, data={"segments": reading.segments}))
    rev.element_counts = reading.counts()
    rev.warnings = reading.warnings
    rev.scale_status = "set" if reading.scale_denominator else "not_set"
    rev.revision = title.value("revision") if title else None
    rev.status = "ready"
    rev.status_reason = None
    session.flush()
    if sheet_number:
        attach_revision(session, rev, sheet_number, title.value("title"))
    else:
        rev.is_current = False
    recompute_world(session, rev)
    session.add(rev)


def ingest_sheet_revision(session: Session, sheet_revision_id: str) -> SheetRevision:
    """Read one sheet revision into the element index.

    Sets the status to "reading" (committed, so others can see it), runs
    every stage in design.md 4.2, attaches the revision to its sheet
    (creating the sheet, or adding a new revision and marking the latest
    current), and sets the status to "ready", "unsupported" (no text
    layer) or "failed" (with a reason). Running it again replaces the
    revision's elements. Commits.

    Args:
        session: Open database session.
        sheet_revision_id: The page to read.

    Returns:
        The updated sheet revision, including `element_counts`.

    Raises:
        LookupError: If there is no sheet revision with that id.
    """
    rev = session.get(SheetRevision, sheet_revision_id)
    if rev is None:
        raise LookupError("No sheet revision with that id.")
    document = session.get(Document, rev.document_id)
    rev.status, rev.status_reason = "reading", None
    session.add(rev)
    session.commit()
    start = time.perf_counter()
    try:
        data = storage.read_bytes(document.blob_url)
        doc = PyMuPdfBackend().open(data)
        try:
            layer_states = {layer.name: layer.on for layer in doc.layers()}
            reading = read_page(
                doc,
                rev.page_index,
                rev.discipline,
                title_reader=vision_reader(session, rev),
                sheet_reader=vision_sheet_reader(session, rev),
            )
        finally:
            doc.close()
        store_reading(session, rev, reading, layer_states)
        session.commit()
    except Exception as exc:  # noqa: BLE001 - one failed sheet must not stop the others (R22.1)
        session.rollback()
        rev = session.get(SheetRevision, sheet_revision_id)
        rev.status = "failed"
        rev.status_reason = _reason(exc)
        session.add(rev)
        session.commit()
        log.warning(
            "ingest failed for sheet revision %s: %s", sheet_revision_id, type(exc).__name__
        )
        return rev
    # Make the sheet's text searchable; a failure is logged there, never raised.
    index_sheet_revision(session, sheet_revision_id, commit=True)
    session.refresh(rev)
    log.info(
        "ingested sheet revision %s in %.2fs: %s",
        sheet_revision_id,
        time.perf_counter() - start,
        rev.element_counts,
    )
    return rev


def vision_reader(session: Session, rev: SheetRevision) -> VisionTitleReader | None:
    """Return the vision title block reader for a page, or None when not allowed.

    It is used only when all three allow it: the server (`VISION_READING`),
    a model key (not offline mode), and the project's workspace
    (`workspace.vision_reading`). A project outside any workspace follows the
    server setting. Even then `read_page` uses it only on a page with no text
    layer.

    Args:
        session: Open database session.
        rev: The sheet revision about to be read.

    Returns:
        A reader that confirms values against the set's drawing list, or None.
    """
    if not vision_allowed(session, rev):
        return None
    settings = get_settings()
    client = vision_client()
    others = session.exec(
        select(Sheet.sheet_number).where(
            Sheet.project_id == rev.project_id, Sheet.id != rev.sheet_id
        )
    ).all()
    return VisionTitleReader(
        client,
        settings.vision_model or None,
        drawing_list(session, rev.project_id),
        taken={n for n in others if n},
    )


def vision_sheet_reader(session: Session, rev: SheetRevision) -> VisionSheetReader | None:
    """Return the vision drawing reader for a page, or None when not allowed.

    The same switches as `vision_reader` apply. It sends the whole sheet, in
    tiles, and `read_page` uses it only on a page with no text layer.

    Args:
        session: Open database session.
        rev: The sheet revision about to be read.

    Returns:
        A reader of gridlines, callouts, tags, drawing lists and schedules, or None.
    """
    if not vision_allowed(session, rev):
        return None
    return VisionSheetReader(vision_client(), get_settings().vision_model or None)


def vision_allowed(session: Session, rev: SheetRevision) -> bool:
    """Return whether a page may be sent to the vision model.

    All three must allow it: the server (`VISION_READING`), a model key (not
    offline mode), and the project's workspace (`workspace.vision_reading`). A
    project outside any workspace follows the server setting.

    Args:
        session: Open database session.
        rev: The sheet revision about to be read.

    Returns:
        True when vision reading may be used.
    """
    if not get_settings().vision_reading or vision_client().offline:
        return False
    project = session.get(Project, rev.project_id)
    workspace = session.get(Workspace, project.workspace_id) if project else None
    return not (workspace is not None and not workspace.vision_reading)


_vision_client: LlmClient | None = None
VISION_MAX_CONCURRENCY = 24
"""Vision requests in flight at once, across every sheet being read."""


def vision_client() -> LlmClient:
    """Return the model client for vision reading, separate from the shared one.

    Vision requests run on their own event loop (`reader.vision`); an async
    HTTP client must stay on one loop, so they get a client of their own and
    never touch the one the server's other requests use. Created on first use.
    """
    global _vision_client
    if _vision_client is None:
        settings = get_settings()
        # A scanned sheet is about seven requests (title block and tiles), and
        # the browser reads several sheets at once; the shared limit of 8 in
        # flight would queue them, so vision requests get a wider one.
        _vision_client = LlmClient(
            replace(
                settings,
                llm_max_concurrency=max(settings.llm_max_concurrency, VISION_MAX_CONCURRENCY),
            )
        )
    return _vision_client


def drawing_list(session: Session, project_id: str) -> DrawingList:
    """Return the sheet numbers and titles the project's drawing lists name.

    Args:
        session: Open database session.
        project_id: The project.

    Returns:
        Every listed number and title, upper case; empty when no sheet read
        so far carries a drawing list.
    """
    rows = session.exec(
        select(Element.attributes)
        .join(SheetRevision, col(Element.sheet_revision_id) == col(SheetRevision.id))
        .where(SheetRevision.project_id == project_id, Element.type == "sheet_list_entry")
    ).all()
    out = DrawingList()
    for attributes in rows:
        number = str((attributes or {}).get("sheet_number") or "").strip().upper()
        title = " ".join(str((attributes or {}).get("title") or "").split()).upper()
        if number:
            out.numbers.add(number)
        if title:
            out.titles.add(title)
    return out


def _reason(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return "The PDF file was not found in storage; upload it again."
    if isinstance(exc, ValueError) and str(exc):
        return str(exc)
    name = type(exc).__name__
    return f"The reader could not read this page ({name}). Try again, or report the file."
