"""Read the review markups of a marked-up PDF: clouds, boxes, callouts, notes and replies.

A certifier, engineer, builder or client marks up a drawing set in Bluebeam
or Acrobat; each markup is a PDF annotation. `read_markups()` turns them into
comments (`CommentDraft`), one per thing the reviewer said:

    - Every annotation is read with PyMuPDF (`page.annots()`): its type, text
      (`info["content"]`; for a text box, the text itself), author
      (`info["title"]`), subject, date, box, cloudy border, and for a callout
      the end of its leader line.
    - A reply (an annotation "in reply to" another) joins its parent's
      comment as a "Reply from <author>: ..." line.
    - A cloud or box and the callout or note that explains it are one
      comment: grouped by the PDF ("in reply to" with reply type Group, as
      Bluebeam's Cloud+ does), or because the callout points into the shape
      or the note sits on it. The comment takes the shape's kind and box.
    - An annotation with no text is ignored unless it is grouped with one
      that has text.
    - `target_text`: the drawing words inside the markup's box (tags first,
      e.g. "W5"), else the nearest tag-like word to the callout's end or the
      note.
    - The sheet number, sheet title and project come from the page's title
      block (the drawing reader's stage), read from a copy of the page with
      the annotations taken out, so a reviewer's text box near the title
      block is not read as a title block value.

Kinds (`index.models.MARKUP_KINDS`): Polygon, Square and Circle with a cloudy
border are "cloud"; Square (and a polygon without clouds) "rectangle";
Circle "ellipse"; FreeText with a leader line "callout", without "text";
Text (a sticky note) "note"; Line "arrow"; Highlight, Underline, StrikeOut
and Squiggly "highlight"; Ink and PolyLine "ink"; anything else "note".

Limits: the first 400 pages are read (as for any company PDF). Rich text
boxes whose plain text PyMuPDF cannot see are skipped. Comment text is
never logged.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

from company.ingest import UnsupportedDocument, normalise
from company.readers import MAX_PAGES, title_block_fields
from company.review_text import (
    CommentDraft,
    leading_number,
    parse_date,
    reviewer_role,
    tag_like,
)

log = logging.getLogger("drc.company.markups")

SHAPE_KINDS = ("cloud", "rectangle", "ellipse", "ink", "arrow", "highlight")
TEXT_KINDS = ("callout", "text", "note")
NEAR_PT = 80.0  # how far from a callout's end to look for a tag
NEAR_NOTE_PT = 30.0  # how far from a sticky note (it sits beside what it is about)
GROUP_PAD_PT = 8.0  # a callout ending this close to a shape points into it
MAX_TARGET_CHARS = 80
MAX_TARGET_WORDS = 3

_SKIP_TYPES = {"Popup", "Link", "Widget"}
_HIGHLIGHTS = {"Highlight", "Underline", "StrikeOut", "Squiggly"}


@dataclass
class _Annot:
    xref: int
    type: str
    kind: str
    text: str
    author: str
    subject: str
    date: str
    rect: list[float]
    parent: int = 0  # the annotation it answers or is grouped with
    grouped: bool = False  # True: one markup with its parent; False: a reply
    callout_end: tuple[float, float] | None = None
    members: list[_Annot] = field(default_factory=list)
    replies: list[_Annot] = field(default_factory=list)


def read_markups(data: bytes, file_name: str) -> list[CommentDraft]:
    """Read every review markup of a PDF as comments, page by page.

    Args:
        data: The PDF's bytes.
        file_name: The file's name, e.g. "certifier-review-3-ridge-lane.pdf";
            used to tell the reviewer's role when the author's name does not.

    Returns:
        One draft per comment, in page order and then top to bottom, left to
        right. Empty if the PDF has no markups with text.

    Raises:
        UnsupportedDocument: If the PDF cannot be opened or needs a password.
    """
    import pymupdf

    from reader.pymupdf_backend import _LOCK as PYMUPDF_LOCK

    with PYMUPDF_LOCK:
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
            clean = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:  # noqa: BLE001 - PyMuPDF raises several types
            raise UnsupportedDocument("the PDF could not be opened") from exc
        if doc.needs_pass:
            doc.close()
            clean.close()
            raise UnsupportedDocument(
                "the PDF is password protected; remove the password and upload it again"
            )
    out: list[CommentDraft] = []
    try:
        for index in range(min(doc.page_count, MAX_PAGES)):
            with PYMUPDF_LOCK:
                annots = _annotations(doc, index)
            if not any(a.text for a in annots):
                continue
            with PYMUPDF_LOCK:
                words = _words_without_annotations(clean, index)
            fields = title_block_fields(clean, index)
            out += _page_comments(annots, words, fields, index + 1, file_name)
    finally:
        with PYMUPDF_LOCK:
            doc.close()
            clean.close()
    log.debug("markups read file_kind=pdf comments=%d", len(out))
    return out


# ---------------------------------------------------------------------------
# Reading one page
# ---------------------------------------------------------------------------


def _annotations(doc, index: int) -> list[_Annot]:  # noqa: ANN001
    page = doc[index]
    found: list[_Annot] = []
    for annot in page.annots():
        type_name = annot.type[1]
        if type_name in _SKIP_TYPES:
            continue
        info = annot.info or {}
        border = annot.border or {}
        cloudy = (border.get("clouds") or -1) > 0 or "/S/C" in _key(doc, annot.xref, "BE")
        rect = [round(float(v), 2) for v in annot.rect]
        if type_name in ("Polygon", "PolyLine") and annot.vertices:
            # A cloud's box includes its bumps; its own corners are what it circles.
            xs = [float(v[0]) for v in annot.vertices]
            ys = [float(v[1]) for v in annot.vertices]
            rect = [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)]
        callout = None
        if type_name == "FreeText" and _is_callout(doc, annot.xref, annot.vertices or []):
            first = annot.vertices[0]
            callout = (float(first[0]), float(first[1]))
        item = _Annot(
            xref=annot.xref,
            type=type_name,
            kind=_kind(type_name, cloudy, callout is not None),
            text=normalise(info.get("content") or ""),
            author=normalise(info.get("title") or ""),
            subject=normalise(info.get("subject") or ""),
            date=info.get("creationDate") or info.get("modDate") or "",
            rect=rect,
            callout_end=callout,
        )
        parent = annot.irt_xref or 0
        if parent:
            item.parent = parent
            item.grouped = _key(doc, annot.xref, "RT").strip("/") == "Group"
        found.append(item)
    return found


def _key(doc, xref: int, key: str) -> str:  # noqa: ANN001
    kind, value = doc.xref_get_key(xref, key)
    return "" if kind == "null" else str(value)


def _is_callout(doc, xref: int, vertices: list) -> bool:  # noqa: ANN001
    # A text box with a leader line. PyMuPDF gives every text box a placeholder
    # leader starting at the page corner, so a leader counts only when the
    # box says it is a callout, or the leader starts somewhere real.
    if _key(doc, xref, "IT").strip("/") == "FreeTextCallout":
        return bool(vertices)
    return bool(vertices) and (round(vertices[0][0]), round(vertices[0][1])) != (0, 0)


def _kind(type_name: str, cloudy: bool, callout: bool) -> str:
    if type_name in ("Polygon", "Square", "Circle") and cloudy:
        return "cloud"
    if type_name in ("Square", "Polygon"):
        return "rectangle"
    if type_name == "Circle":
        return "ellipse"
    if type_name == "FreeText":
        return "callout" if callout else "text"
    if type_name == "Line":
        return "arrow"
    if type_name in _HIGHLIGHTS:
        return "highlight"
    if type_name in ("Ink", "PolyLine"):
        return "ink"
    return "note"


def _words_without_annotations(clean, index: int) -> list[tuple]:  # noqa: ANN001
    # The page's own words: text boxes are annotations, and PyMuPDF would
    # otherwise read their text as if it were part of the drawing.
    clean.xref_set_key(clean[index].xref, "Annots", "null")  # the copy only; nothing is saved
    page = clean[index]
    return [(w[0], w[1], w[2], w[3], w[4]) for w in page.get_text("words")]


def _page_comments(
    annots: list[_Annot], words: list[tuple], fields: dict, page_no: int, file_name: str
) -> list[CommentDraft]:
    by_xref = {a.xref: a for a in annots}
    roots: list[_Annot] = []
    for a in annots:
        parent = by_xref.get(a.parent)
        if parent is None:
            roots.append(a)
            continue
        while parent.parent and parent.parent in by_xref and not parent.grouped:
            parent = by_xref[parent.parent]  # a reply to a reply belongs to the first comment
        # Something said "in reply to" a shape with no text explains that shape.
        if a.grouped or (not parent.text and not parent.members):
            parent.members.append(a)
        else:
            parent.replies.append(a)
    _group_by_position(roots)
    drafts = []
    for root in roots:
        draft = _draft(root, words, fields, page_no, file_name)
        if draft is not None:
            drafts.append(draft)
    drafts.sort(key=lambda d: (round((d.rect or [0, 0])[1] / 20), (d.rect or [0])[0]))
    return drafts


def _group_by_position(roots: list[_Annot]) -> None:
    # A text-less shape and a callout pointing into it (or a note sitting on
    # it) are one comment. Each shape takes the nearest such annotation.
    shapes = [r for r in roots if r.kind in SHAPE_KINDS and not r.text and not r.members]
    talkers = [r for r in roots if r.kind in TEXT_KINDS and r.text and not r.members]
    taken: set[int] = set()
    for shape in sorted(shapes, key=lambda s: _area(s.rect)):
        best: tuple[float, _Annot] | None = None
        for t in talkers:
            if t.xref in taken:
                continue
            point = t.callout_end or _centre(t.rect)
            if t.callout_end is None and not _overlaps(t.rect, shape.rect):
                continue
            if not _inside(point, shape.rect, GROUP_PAD_PT) and t.callout_end is not None:
                continue
            d = _distance(point, _centre(shape.rect))
            if best is None or d < best[0]:
                best = (d, t)
        if best is not None:
            taken.add(best[1].xref)
            shape.members.append(best[1])
    for t in [r for r in roots if r.xref in taken]:
        roots.remove(t)


def _draft(
    root: _Annot, words: list[tuple], fields: dict, page_no: int, file_name: str
) -> CommentDraft | None:
    parts = [root, *root.members]
    texts = [p.text for p in parts if p.text]
    if not texts:
        return None  # a shape nobody explained
    shape = next((p for p in parts if p.kind in SHAPE_KINDS), None)
    talker = next((p for p in parts if p.text), root)
    callout_end = next((p.callout_end for p in parts if p.callout_end), None)
    kind = shape.kind if shape is not None else talker.kind
    rect = shape.rect if shape is not None else talker.rect
    author = next((p.author for p in parts if p.author), "") or "Unknown reviewer"
    dates = [d for d in (parse_date(p.date) for p in parts) if d is not None]
    number, text = leading_number(" ".join(texts))
    replies = [
        (r.author, r.text)
        for r in sorted(_all_replies(root), key=lambda r: (parse_date(r.date) is None, r.xref))
        if r.text
    ]
    subject = next((p.subject for p in parts if p.subject), "")
    if shape is not None:  # the words inside the shape, else near its leader or centre
        target = _target(shape.rect, words, [callout_end, _centre(shape.rect)])
    elif talker.kind == "callout":  # a callout's box also spans its leader line: use the end
        target = _target(None, words, [callout_end])
    else:
        target = _target(talker.rect, words, [_centre(talker.rect)], NEAR_NOTE_PT)
    return CommentDraft(
        text=text,
        markup_kind=kind,
        reviewer=author,
        reviewer_role=reviewer_role(author, subject, file_name),
        page=page_no,
        number=number,
        sheet_number=fields.get("sheet_number"),
        sheet_title=fields.get("title"),
        project_name=fields.get("project"),
        rect=rect,
        target_text=target,
        commented_at=min(dates) if dates else None,
        replies=replies,
    )


def _all_replies(root: _Annot) -> list[_Annot]:
    out: list[_Annot] = []
    for part in [root, *root.members]:
        for reply in part.replies:
            out.append(reply)
            out += _all_replies(reply)
    return out


# ---------------------------------------------------------------------------
# What the markup points at
# ---------------------------------------------------------------------------


def _target(
    rect: list[float] | None,
    words: list[tuple],
    origins: list[tuple[float, float] | None],
    near: float = NEAR_PT,
) -> str | None:
    # The words inside the box (tags first), else the nearest tag-like word
    # to the first origin that has one within `near` points.
    inside = [w for w in words if rect is not None and _inside(_centre(w[:4]), rect, 0.0)]
    if inside:
        tags = _unique(w[4].strip(".,;:()") for w in inside if tag_like(w[4]))
        joined = _joined_reference(inside)
        if joined:
            return joined
        if tags:
            return " ".join(tags[:MAX_TARGET_WORDS])
        text = normalise(" ".join(w[4] for w in _reading_order(inside)))
        return text[:MAX_TARGET_CHARS] or None
    for origin in origins:
        if origin is None:
            continue
        close = [
            (_distance(origin, _centre(w[:4])), w[4].strip(".,;:()"))
            for w in words
            if tag_like(w[4])
        ]
        close = [n for n in close if n[0] <= near]
        if close:
            return min(close)[1]
    return None


def _joined_reference(inside: list[tuple]) -> str | None:
    # A reference bubble is drawn as two words, "4" over "A-302": read "4/A-302".
    numbers = [w[4] for w in inside if w[4].isdigit() and len(w[4]) <= 3]
    sheets = [w[4] for w in inside if tag_like(w[4]) and "-" in w[4]]
    if len(numbers) == 1 and len(sheets) == 1 and len(inside) <= 3:
        return f"{numbers[0]}/{sheets[0]}"
    return None


def _reading_order(words: list[tuple]) -> list[tuple]:
    return sorted(words, key=lambda w: (round(w[1] / 4), w[0]))


def _unique(items) -> list[str]:  # noqa: ANN001
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out


def _centre(box) -> tuple[float, float]:  # noqa: ANN001
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def _inside(point: tuple[float, float], box: list[float], pad: float) -> bool:
    return box[0] - pad <= point[0] <= box[2] + pad and box[1] - pad <= point[1] <= box[3] + pad


def _overlaps(a: list[float], b: list[float]) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _area(box: list[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])
