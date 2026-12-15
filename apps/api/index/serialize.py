"""JSON shapes returned by the reader's endpoints.

Field names follow `apps/web/lib/api/types.ts` (`Project`, `ProjectDetail`,
`SheetRevisionOut`, `ElementOut`, `MeasurementOut`, ...). Other routers may
use these functions to return the same shapes, e.g. `project_out` for the
demo project.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from sqlmodel import Session, col, select

import storage
from index.models import (
    CompanyDocument,
    Document,
    Element,
    Measurement,
    Project,
    Sheet,
    SheetRevision,
    View,
)
from index.sheets import revision_key


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def project_out(project: Project) -> dict:
    """Return a project as `Project`; `workspace_id` is null for a project in no workspace."""
    return {
        "id": project.id,
        "workspace_id": project.workspace_id,
        "name": project.name,
        "created_at": _iso(project.created_at),
        "is_demo": bool(project.is_demo_template or project.copied_from_id),
    }


def document_out(document: Document) -> dict:
    """Return a document as `DocumentOut`."""
    return {
        "id": document.id,
        "file_name": document.file_name,
        "discipline": document.discipline,
        "page_count": document.page_count,
        "created_at": _iso(document.created_at),
    }


def view_out(view: View) -> dict:
    """Return a view as `ViewOut`."""
    return {
        "id": view.id,
        "name": view.name,
        "bbox_pt": view.bbox_pt,
        "scale_denominator": view.scale_denominator,
        "origin_pt": view.origin_pt,
        "source": view.source,
    }


def _title_values(session: Session, rev_ids: list[str]) -> dict[str, dict[str, str | None]]:
    out: dict[str, dict[str, str | None]] = defaultdict(dict)
    if not rev_ids:
        return out
    rows = session.exec(
        select(Element).where(
            col(Element.sheet_revision_id).in_(rev_ids), Element.type == "title_field"
        )
    )
    for el in rows:
        attrs = el.attributes or {}
        out[el.sheet_revision_id][attrs.get("field")] = attrs.get("value")
    return out


def sheet_revision_out(
    session: Session,
    rev: SheetRevision,
    *,
    sheet: Sheet | None = None,
    document: Document | None = None,
    views: list[View] | None = None,
    titles: dict[str, str | None] | None = None,
) -> dict:
    """Return a sheet revision as `SheetRevisionOut` (loads what is not passed in)."""
    if sheet is None and rev.sheet_id:
        sheet = session.get(Sheet, rev.sheet_id)
    if document is None:
        document = session.get(Document, rev.document_id)
    if views is None:
        views = list(session.exec(select(View).where(View.sheet_revision_id == rev.id)))
    if titles is None:
        titles = _title_values(session, [rev.id]).get(rev.id, {})
    return {
        "id": rev.id,
        "sheet_id": rev.sheet_id,
        "document_id": rev.document_id,
        "page_index": rev.page_index,
        "discipline": rev.discipline,
        "sheet_number": sheet.sheet_number if sheet else titles.get("sheet_number"),
        "title": titles.get("title") or (sheet.title if sheet else None),
        "revision": rev.revision,
        "status": rev.status,
        "status_reason": rev.status_reason,
        "scale_status": rev.scale_status,
        "needs_confirmation": rev.needs_confirmation,
        "revision_conflict": rev.revision_conflict,
        "width_pt": rev.width_pt,
        "height_pt": rev.height_pt,
        "is_current": rev.is_current,
        "element_counts": rev.element_counts or {},
        "layers": rev.layers or [],
        "warnings": rev.warnings or [],
        "file_url": storage.browser_url(document.blob_url) if document else "",
        "views": [view_out(v) for v in sorted(views, key=lambda v: v.source == "user")],
    }


def company_document_out(session: Session, doc: CompanyDocument) -> dict:
    """Return a company document as `CompanyDocumentOut` (see `company.out`)."""
    from company.out import document_out

    return document_out(session, doc)


def project_detail(session: Session, project: Project) -> dict:
    """Return a project with its documents, sheets and revisions as `ProjectDetail`.

    Sheets are ordered by discipline then sheet number; each sheet's
    revisions oldest first. Pages with no sheet yet (waiting, reading,
    failed, unsupported, or read without a sheet number) are listed in
    `unassigned_revisions`.
    """
    documents = list(
        session.exec(
            select(Document)
            .where(Document.project_id == project.id)
            .order_by(col(Document.created_at))
        )
    )
    docs_by_id = {d.id: d for d in documents}
    revs = list(session.exec(select(SheetRevision).where(SheetRevision.project_id == project.id)))
    sheets = list(session.exec(select(Sheet).where(Sheet.project_id == project.id)))
    rev_ids = [r.id for r in revs]
    views: dict[str, list[View]] = defaultdict(list)
    if rev_ids:
        for v in session.exec(select(View).where(col(View.sheet_revision_id).in_(rev_ids))):
            views[v.sheet_revision_id].append(v)
    titles = _title_values(session, rev_ids)
    sheets_by_id = {s.id: s for s in sheets}
    doc_order = {d.id: i for i, d in enumerate(documents)}

    def out(rev: SheetRevision) -> dict:
        return sheet_revision_out(
            session,
            rev,
            sheet=sheets_by_id.get(rev.sheet_id) if rev.sheet_id else None,
            document=docs_by_id.get(rev.document_id),
            views=views.get(rev.id, []),
            titles=titles.get(rev.id, {}),
        )

    by_sheet: dict[str, list[SheetRevision]] = defaultdict(list)
    unassigned = []
    for r in revs:
        if r.sheet_id and r.sheet_id in sheets_by_id:
            by_sheet[r.sheet_id].append(r)
        else:
            unassigned.append(r)
    sheet_list = []
    for s in sorted(sheets, key=lambda s: (s.discipline != "architectural", s.sheet_number)):
        rs = sorted(
            by_sheet.get(s.id, []),
            key=lambda r: (revision_key(r.revision), doc_order.get(r.document_id, 0)),
        )
        current = next((r.id for r in rs if r.is_current), None)
        sheet_list.append(
            {
                "id": s.id,
                "discipline": s.discipline,
                "sheet_number": s.sheet_number,
                "title": s.title,
                "current_revision_id": current,
                "revisions": [out(r) for r in rs],
            }
        )
    unassigned.sort(key=lambda r: (doc_order.get(r.document_id, 0), r.page_index))
    from company.out import documents_out

    company = list(
        session.exec(
            select(CompanyDocument)
            .where(CompanyDocument.project_id == project.id)
            .order_by(col(CompanyDocument.created_at))
        )
    )
    return {
        "project": project_out(project),
        "documents": [document_out(d) for d in documents],
        "sheets": sheet_list,
        "unassigned_revisions": [out(r) for r in unassigned],
        "company_documents": documents_out(session, company),
    }


def element_out(el: Element) -> dict:
    """Return an element as `ElementOut`."""
    return {
        "id": el.id,
        "sheet_revision_id": el.sheet_revision_id,
        "view_id": el.view_id,
        "type": el.type,
        "tag": el.tag,
        "tag_kind": el.tag_kind,
        "text": el.text,
        "bbox_pt": el.bbox_pt,
        "bbox_mm": el.bbox_mm,
        "position_mm": el.position_mm,
        "attributes": el.attributes or {},
        "layer": el.layer,
        "confidence": el.confidence,
        "source": el.source,
    }


def measurement_out(m: Measurement) -> dict:
    """Return a kept measurement as `MeasurementOut`."""
    return {
        "id": m.id,
        "sheet_revision_id": m.sheet_revision_id,
        "kind": m.kind,
        "points_pt": m.points_pt,
        "value": m.value,
        "dx_mm": m.dx_mm,
        "dy_mm": m.dy_mm,
        "author_name": m.author_name,
        "created_at": _iso(m.created_at),
    }
