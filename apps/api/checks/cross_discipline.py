"""Cross-discipline check: architectural changes against structural sheets (R17, R18).

For each new architectural revision that has an earlier revision of the same
sheet (contract 5.6):

1. `index.diff.compare_revisions(new, previous)` lists what changed.
2. A changed architectural value is a schedule row whose `width_mm` changed,
   or a dimension whose `value_mm` changed and that is linked to a tag
   (`related_tag`).
3. From the changed tag (its tags and schedule rows) follow `supports` links
   (named in a structural row, high confidence), then `same_position` links
   (medium) to structural elements. A structural schedule row whose location
   names the tag counts as named in the row even if the link was not stored.
4. Compare the architectural width with the structural row's
   `opening_width_mm` (or `span_mm` minus 2 x 150 mm bearing). Beyond 10 mm:
   a "mismatch" finding pinned on the architectural tag, the architectural
   schedule row and the structural row (0.9). No comparable value: "review
   needed" (0.6). Changed line work that no linked element explains and that
   overlaps structural elements once the sheets are aligned on the grid:
   "possible effect" (0.4).
5. One draft notice per affected discipline (design.md 9.4); never sent.
6. When nothing is found the message says no linked structural elements were
   affected and does not say the change is safe (R17.6).

`run_cross_discipline_check()` is called after a document is finalized and by
the coordinator ("what does revision B affect?"). `check_revisions()` is the
same check inside an existing run (a review that includes this agent).
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field

from sqlmodel import Session, select

from checks.notices import NoticeItem, notice_out, notice_text, save_notice
from index.models import CheckResult, Notice, Run, Sheet, SheetRevision, utcnow
from knowledge.indexing import refresh_linked_chunks
from rules.dsl import El, ProjectIndex
from rules.findings_store import (
    StoreResult,
    compute_fingerprint,
    element_key,
    evidence_item,
    findings_out,
    store_finding,
)

log = logging.getLogger("drc.cross")

AGENT_ID = "cross-discipline"
TOLERANCE_MM = 10.0
BEARING_MM = 150.0
KIND_WORDS = {"window": "Window", "door": "Door"}


@dataclass
class ArchChange:
    """One architectural element whose width changed between revisions.

    Attributes:
        tag: e.g. "W3".
        old: Old width in mm, if known.
        new: New width in mm.
        sources: Where the change shows, e.g. ["A-501 window schedule", "A-101 dimension"].
        revision_ids: The new revisions it was seen on.
        row: The architectural schedule row in the new revision, if it changed there.
        dimension: The changed dimension, if any.
    """

    tag: str
    old: float | None
    new: float
    sources: list[str] = field(default_factory=list)
    revision_ids: set[str] = field(default_factory=set)
    row: El | None = None
    dimension: El | None = None


@dataclass
class CrossResult:
    """Everything one cross-discipline check produced.

    Attributes:
        changes: `RevisionChanges.to_dict()` per compared revision.
        stored: Findings stored (created, updated or suppressed as dismissed).
        notices: Notices drafted or reused.
        message: The summary for the user; never says a change is safe.
        compared: Labels of the revisions compared, e.g. ["A-101 rev B"].
    """

    changes: list[dict] = field(default_factory=list)
    stored: list[StoreResult] = field(default_factory=list)
    notices: list[Notice] = field(default_factory=list)
    message: str = ""
    compared: list[str] = field(default_factory=list)


def _num(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    m = re.search(r"-?\d+(?:\.\d+)?", str(value).replace(",", ""))
    return float(m.group(0)) if m else None


def _fmt(v: float | None) -> str:
    if v is None:
        return "?"
    return str(int(round(v))) if abs(v - round(v)) < 1e-6 else f"{v:.1f}"


def previous_revision(session: Session, rev: SheetRevision) -> SheetRevision | None:
    """Return the revision of the same sheet that came before `rev`, if any.

    Args:
        session: Open database session.
        rev: The new revision.

    Returns:
        The latest ready revision of the same sheet ingested before it (by
        ingest time, else by revision letter). None for a sheet's first revision.
    """
    if not rev.sheet_id:
        return None
    others = [
        r
        for r in session.exec(select(SheetRevision).where(SheetRevision.sheet_id == rev.sheet_id))
        if r.id != rev.id and r.status == "ready"
    ]
    if not others:
        return None
    if rev.ingested_at is not None:
        earlier = [
            r for r in others if r.ingested_at is not None and r.ingested_at <= rev.ingested_at
        ]
        if earlier:
            return max(earlier, key=lambda r: r.ingested_at)  # type: ignore[arg-type, return-value]
    if rev.revision:
        earlier = [r for r in others if (r.revision or "") < rev.revision]
        if earlier:
            return max(earlier, key=lambda r: r.revision or "")
    return None


def grid_location(index: ProjectIndex, el: El) -> str:
    """Return where an element sits on the grid, e.g. "B-C/2"; "" without gridlines.

    Args:
        index: The project snapshot.
        el: An element with a box on the page.

    Returns:
        "<horizontal grids>/<vertical grids>", each one label when the
        element is on the line and "X-Y" when it is between two lines.
    """
    if not el.bbox_pt or len(el.bbox_pt) != 4:
        return ""
    cx, cy = (el.bbox_pt[0] + el.bbox_pt[2]) / 2, (el.bbox_pt[1] + el.bbox_pt[3]) / 2
    verticals: list[tuple[float, str]] = []
    horizontals: list[tuple[float, str]] = []
    for g in index.of_type(el.revision_id, "gridline"):
        label = str(g.attributes.get("label") or g.tag or "").strip()
        if not label or not g.bbox_pt:
            continue
        x0, y0, x1, y1 = g.bbox_pt
        orientation = str(g.attributes.get("orientation") or "").lower()
        vertical = orientation.startswith("v") if orientation else (y1 - y0) > (x1 - x0)
        if vertical:
            verticals.append(((x0 + x1) / 2, label))
        else:
            horizontals.append(((y0 + y1) / 2, label))

    def place(lines: list[tuple[float, str]], value: float) -> str:
        if not lines:
            return ""
        lines.sort()
        near = min(lines, key=lambda t: abs(t[0] - value))
        if abs(near[0] - value) <= 12:
            return near[1]
        before = [t for t in lines if t[0] < value]
        after = [t for t in lines if t[0] > value]
        if before and after:
            return f"{before[-1][1]}-{after[0][1]}"
        return near[1]

    h, v = place(horizontals, cy), place(verticals, cx)
    return f"{h}/{v}" if h and v else (h or v)


def _arch_changes(index: ProjectIndex, changes: list, rev_id: str) -> dict[str, ArchChange]:
    found: dict[str, ArchChange] = {}
    sheet = index.sheet_number(rev_id)
    for ch in changes:
        if ch.kind != "changed":
            continue
        if ch.element_type == "schedule_row" and "width_mm" in ch.changed_attributes:
            old, new = ch.changed_attributes["width_mm"]
            el = index.elements.get(ch.new_element_id or "")
            tag = (ch.tag or (el.mark if el else "") or "").upper()
            kind = index.row_kind(el) if el else None
            source = f"{sheet} {kind} schedule" if kind else f"{sheet} schedule"
            attr_row = el
            attr_dim = None
        elif (
            ch.element_type == "dimension"
            and ch.related_tag
            and "value_mm" in ch.changed_attributes
        ):
            old, new = ch.changed_attributes["value_mm"]
            tag = ch.related_tag.upper()
            attr_row, attr_dim = None, index.elements.get(ch.new_element_id or "")
            source = f"{sheet} dimension"
        else:
            continue
        new_v = _num(new)
        if not tag or new_v is None:
            continue
        item = found.setdefault(tag, ArchChange(tag=tag, old=_num(old), new=new_v))
        if attr_row is not None:
            item.row, item.new = attr_row, new_v  # the schedule is the authority on width
            item.old = _num(old) if _num(old) is not None else item.old
        if attr_dim is not None and item.dimension is None:
            item.dimension = attr_dim
        if source not in item.sources:
            item.sources.append(source)
        item.revision_ids.add(rev_id)
    return found


@dataclass
class _Candidate:
    element: El
    basis: str
    confidence: float


def _structural_candidates(index: ProjectIndex, tag: str) -> list[_Candidate]:
    arch = [
        e
        for e in index.elements.values()
        if e.mark == tag and index.sheets[e.revision_id].discipline == "architectural"
    ]
    found: dict[str, _Candidate] = {}
    for kind, basis_default, conf in (
        ("supports", "named_in_row", 0.9),
        ("same_position", "grid_position", 0.6),
    ):
        for a in arch:
            links = [
                li
                for li in index.links_out.get(a.id, []) + index.links_in.get(a.id, [])
                if li.kind == kind
            ]
            for li in links:
                other_id = li.to_id if li.from_id == a.id else li.from_id
                other = index.elements.get(other_id)
                if other is None or index.sheets[other.revision_id].discipline != "structural":
                    continue
                row = _structural_row(index, other)
                target = row or other
                if target.id not in found:
                    found[target.id] = _Candidate(target, li.basis or basis_default, conf)
    # A structural row naming the tag is a "named in row" link even if the
    # link was not stored (e.g. links not rebuilt yet).
    word = re.compile(rf"(?<![A-Z0-9]){re.escape(tag)}(?![0-9])", re.IGNORECASE)
    for row in index.all_of_type("schedule_row"):
        if index.sheets[row.revision_id].discipline != "structural" or row.id in found:
            continue
        texts = [str(v) for k, v in row.attributes.items() if isinstance(v, str) and k != "mark"]
        if any(word.search(t) for t in texts):
            found[row.id] = _Candidate(row, "named_in_row", 0.9)
    return sorted(found.values(), key=lambda c: -c.confidence)


def _structural_row(index: ProjectIndex, el: El) -> El | None:
    if el.type == "schedule_row":
        return el
    rows = index.linked(el.id, "scheduled_by", "out")
    if rows:
        return rows[0]
    if el.mark:
        for row in index.all_of_type("schedule_row"):
            if row.mark == el.mark and index.sheets[row.revision_id].discipline == "structural":
                return row
    return None


def _comparable(row: El) -> tuple[float | None, str]:
    opening = _num(row.attributes.get("opening_width_mm"))
    if opening is not None:
        return opening, f"scheduled for a {_fmt(opening)} opening"
    span = _num(row.attributes.get("span_mm"))
    if span is not None:
        return (
            span - 2 * BEARING_MM,
            f"span {_fmt(span)} (about a {_fmt(span - 2 * BEARING_MM)} opening)",
        )
    return None, "no opening width or span stated"


def _arch_tag_element(index: ProjectIndex, change: ArchChange) -> El | None:
    tags = [
        e
        for e in index.all_of_type("tag")
        if e.mark == change.tag
        and index.sheets[e.revision_id].discipline == "architectural"
        and not index.in_schedule(e)
    ]
    if not tags:
        return None
    on_new = [t for t in tags if t.revision_id in change.revision_ids]
    return (on_new or tags)[0]


def _arch_row_element(index: ProjectIndex, change: ArchChange) -> El | None:
    if change.row is not None:
        return change.row
    for row in index.all_of_type("schedule_row"):
        if row.mark == change.tag and index.sheets[row.revision_id].discipline == "architectural":
            return row
    return None


def _ev(index: ProjectIndex, el: El, label: str) -> dict:
    return evidence_item(
        el.revision_id, el.bbox_pt, element_id=el.id, bbox_mm=el.bbox_mm, label=label
    )


def _key(index: ProjectIndex, el: El) -> str:
    return element_key(
        el.type, index.sheet_number(el.revision_id), el.tag, el.attributes, el.bbox_pt
    )


def _record(session: Session, run_id: str, rev_id: str, status: str, detail: str) -> None:
    session.add(
        CheckResult(
            run_id=run_id,
            rule_id=None,
            agent_id=AGENT_ID,
            sheet_revision_id=rev_id,
            status=status,
            detail=detail,
        )
    )


def check_revisions(
    session: Session, project_id: str, revision_ids: list[str], run_id: str
) -> CrossResult:
    """Run the cross-discipline check for some revisions inside an existing run.

    Args:
        session: Open database session (flushed, not committed).
        project_id: The project.
        revision_ids: New sheet revisions, e.g. A-101 rev B and A-501 rev B.
        run_id: The run the check results and findings belong to.

    Returns:
        The changes, findings, notices and the summary message. Revisions
        that are the first of their sheet are skipped.
    """
    result = CrossResult()
    revs = [
        r for r in session.exec(select(SheetRevision).where(SheetRevision.id.in_(revision_ids)))
    ]  # type: ignore[attr-defined]
    sheets = {s.id: s for s in session.exec(select(Sheet).where(Sheet.project_id == project_id))}
    current = [
        r.id
        for r in session.exec(select(SheetRevision).where(SheetRevision.project_id == project_id))
        if r.is_current and r.status == "ready" and r.sheet_id
    ]
    index = ProjectIndex.load(session, project_id, sorted(set(current) | {r.id for r in revs}))
    has_structural = any(i.discipline == "structural" for i in index.sheets.values())

    from index.diff import compare_revisions

    pairs: list[tuple[SheetRevision, SheetRevision]] = []
    first_only: list[str] = []
    for rev in sorted(
        revs, key=lambda r: sheets[r.sheet_id].sheet_number if r.sheet_id in sheets else ""
    ):
        if rev.status != "ready" or not rev.sheet_id:
            continue
        label = f"{sheets[rev.sheet_id].sheet_number} rev {rev.revision or '?'}"
        prev = previous_revision(session, rev)
        if prev is None:
            first_only.append(label)
            continue
        pairs.append((rev, prev))
        result.compared.append(label)

    if not pairs:
        result.message = (
            f"No earlier revision to compare with for {', '.join(first_only)}. The "
            "cross-discipline "
            "check runs when a sheet gets a new revision."
            if first_only
            else "No ready revisions were given to compare."
        )
        return result

    all_changes: dict[str, ArchChange] = {}
    regions: list[tuple[str, dict]] = []
    old_new: dict[str, tuple[str | None, str | None]] = {}
    for rev, prev in pairs:
        try:
            changes = compare_revisions(session, rev.id, prev.id)
        except (NotImplementedError, ValueError) as exc:
            _record(
                session, run_id, rev.id, "not_completed", f"revision compare unavailable: {exc}"
            )
            continue
        result.changes.append(changes.to_dict())
        old_new[changes.sheet_number] = (prev.revision, rev.revision)
        if rev.discipline != "architectural":
            _record(
                session, run_id, rev.id, "not_applicable", "structural revision; nothing to follow"
            )
            continue
        for tag, ch in _arch_changes(index, changes.element_changes, rev.id).items():
            if tag in all_changes:
                merged = all_changes[tag]
                merged.sources += [s for s in ch.sources if s not in merged.sources]
                merged.revision_ids |= ch.revision_ids
                if ch.row is not None:
                    merged.row, merged.new, merged.old = (
                        ch.row,
                        ch.new,
                        ch.old if ch.old is not None else merged.old,
                    )
                merged.dimension = merged.dimension or ch.dimension
            else:
                all_changes[tag] = ch
        for region in changes.regions:
            regions.append(
                (
                    rev.id,
                    {"kind": region.kind, "bbox_pt": region.bbox_pt, "near_tag": region.near_tag},
                )
            )

    items_by_discipline: dict[str, list[NoticeItem]] = defaultdict(list)
    affected_sheets: dict[str, list[str]] = defaultdict(list)
    linked_tags: set[str] = set()
    for tag, change in sorted(all_changes.items()):
        candidates = _structural_candidates(index, tag) if has_structural else []
        rev_for_check = sorted(change.revision_ids)[0]
        if not candidates:
            _record(
                session, run_id, rev_for_check, "passed", f"{tag}: no linked structural element"
            )
            continue
        linked_tags.add(tag)
        arch_tag = _arch_tag_element(index, change)
        arch_row = _arch_row_element(index, change)
        kind_word = KIND_WORDS.get(
            index.tag_kind_of(arch_tag)
            if arch_tag
            else (index.row_kind(arch_row) if arch_row else ""),
            "Element",
        )
        where_parts = list(change.sources)
        if arch_tag is not None:
            grid = grid_location(index, arch_tag)
            plan_sheet = index.sheet_number(arch_tag.revision_id)
            where_parts = [s for s in where_parts if not s.startswith(f"{plan_sheet} dimension")]
            where_parts.append(f"{plan_sheet} grid {grid}" if grid else plan_sheet)
        changed_text = f"{kind_word} {tag}: width {_fmt(change.old)} -> {_fmt(change.new)}"
        for cand in candidates:
            s_el = cand.element
            s_sheet = index.sheet_number(s_el.revision_id)
            s_mark = s_el.mark or "element"
            s_kind = (
                index.row_kind(s_el) if s_el.type == "schedule_row" else index.tag_kind_of(s_el)
            ) or "element"
            value, value_text = (
                _comparable(s_el)
                if s_el.type == "schedule_row"
                else (None, "no schedule row found")
            )
            evidence = []
            keys = []
            if arch_tag is not None:
                evidence.append(_ev(index, arch_tag, f"{tag} (new width {_fmt(change.new)})"))
                keys.append(_key(index, arch_tag))
            elif change.dimension is not None:
                evidence.append(_ev(index, change.dimension, f"{tag} dimension"))
                keys.append(_key(index, change.dimension))
            if arch_row is not None:
                evidence.append(_ev(index, arch_row, f"{tag} schedule row"))
                keys.append(_key(index, arch_row))
            evidence.append(_ev(index, s_el, f"{s_mark} on {s_sheet}"))
            keys.append(_key(index, s_el))
            if value is not None and abs(value - change.new) <= TOLERANCE_MM:
                _record(
                    session,
                    run_id,
                    rev_for_check,
                    "passed",
                    f"{tag} matches {s_mark} within {TOLERANCE_MM:.0f} mm",
                )
                continue
            if value is not None:
                kind, conf = "mismatch", 0.9
                title = (
                    f"{tag} is now {_fmt(change.new)} wide; "
                    f"{s_kind} {s_mark} on {s_sheet} is for {_fmt(value)}"
                )
                body = (
                    f"{kind_word} {tag} was changed from {_fmt(change.old)} to "
                    f"{_fmt(change.new)} mm "
                    f"({'; '.join(where_parts)}). {s_kind.capitalize()} {s_mark} on {s_sheet} is "
                    f"{value_text}, a difference of {_fmt(abs(change.new - value))} mm (tolerance "
                    f"{TOLERANCE_MM:.0f} mm). Link: {cand.basis.replace('_', ' ')}. Check {s_mark} "
                    "with the structural engineer."
                )
                affects = f"{s_kind} {s_mark} on {s_sheet}, {value_text}"
                next_step = (
                    f"Ask the structural engineer to check {s_kind} {s_mark} for the "
                    f"{_fmt(change.new)} mm opening. A notice is drafted for you to review and "
                    "send yourself."
                )
            else:
                kind, conf = "review_needed", 0.6
                title = f"{tag} changed: review linked {s_kind} {s_mark} on {s_sheet}"
                body = (
                    f"{kind_word} {tag} was changed from {_fmt(change.old)} to "
                    f"{_fmt(change.new)} mm "
                    f"({'; '.join(where_parts)}). {s_kind.capitalize()} {s_mark} on {s_sheet} is "
                    "linked "
                    f"to it ({cand.basis.replace('_', ' ')}) but has {value_text} to compare. "
                    "Review "
                    f"{s_mark} against the new width."
                )
                affects = f"{s_kind} {s_mark} on {s_sheet} (review needed: {value_text})"
                next_step = (
                    f"Ask the structural engineer whether {s_kind} {s_mark} still suits the "
                    f"{_fmt(change.new)} mm opening."
                )
            stored = store_finding(
                session,
                project_id=project_id,
                run_id=run_id,
                author_id=AGENT_ID,
                title=title,
                body=body,
                evidence=evidence,
                fingerprint=compute_fingerprint(f"cross-discipline.{kind}", keys, [s_sheet]),
                rule_key=f"cross-discipline.{kind}",
                kind=kind,
                severity="warning" if kind == "mismatch" else "check",
                confidence=conf,
                recommendation=next_step,
            )
            result.stored.append(stored)
            _record(session, run_id, rev_for_check, "flagged", f"{tag} vs {s_mark}: {kind}")
            if not stored.suppressed:
                items_by_discipline["structural"].append(
                    NoticeItem(
                        changed=changed_text,
                        where="; ".join(where_parts),
                        affects=affects,
                        finding_ids=[stored.finding.id],
                    )
                )
                if s_sheet not in affected_sheets["structural"]:
                    affected_sheets["structural"].append(s_sheet)

    if has_structural:
        _possible_effects(
            session,
            index,
            project_id,
            run_id,
            regions,
            linked_tags,
            result,
            items_by_discipline,
            affected_sheets,
        )

    for rev, _prev in pairs:
        if not any(
            True
            for _ in session.exec(
                select(CheckResult).where(
                    CheckResult.run_id == run_id, CheckResult.sheet_revision_id == rev.id
                )
            )
        ):
            _record(session, run_id, rev.id, "passed", "no linked widths changed")
    session.flush()

    changed_sheets = [(n, o, nw) for n, (o, nw) in sorted(old_new.items())]
    for discipline, items in items_by_discipline.items():
        ids = [i for item in items for i in item.finding_ids]
        subject, body = notice_text(
            project_id, changed_sheets, affected_sheets[discipline], items, ids
        )
        notice, _created = save_notice(
            session,
            project_id=project_id,
            run_id=run_id,
            to_discipline=discipline,
            subject=subject,
            body=body,
            finding_ids=ids,
        )
        result.notices.append(notice)

    shown = [s for s in result.stored if not s.suppressed]
    compared = " and ".join(result.compared)
    if not has_structural:
        result.message = (
            f"Compared {compared} with the previous revisions. The project holds no structural "
            "sheets, so no cross-discipline links could be followed."
        )
    elif not shown:
        result.message = (
            f"No linked structural elements were affected by the changes in {compared}. This does "
            "not mean the change is safe; it means no recorded link was found."
        )
    else:
        names = sorted({f"{s.finding.title}" for s in shown})
        result.message = (
            f"The changes in {compared} affect {len(shown)} structural item"
            f"{'s' if len(shown) != 1 else ''}: {'; '.join(names)}. "
            + (
                "A notice to the structural engineer is drafted for your review; nothing has "
                "been sent."
                if result.notices
                else ""
            )
        ).strip()
    return result


def _possible_effects(
    session: Session,
    index: ProjectIndex,
    project_id: str,
    run_id: str,
    regions: list[tuple[str, dict]],
    linked_tags: set[str],
    result: CrossResult,
    items_by_discipline: dict[str, list[NoticeItem]],
    affected_sheets: dict[str, list[str]],
) -> None:
    # Change regions that no linked element explains, checked for overlap
    # with structural elements after aligning the sheets on the grid.
    from index.alignment import compute_alignment

    struct_revs = [
        rid
        for rid, info in index.sheets.items()
        if info.discipline == "structural"
        and any(not index.in_schedule(t) for t in index.of_type(rid, "tag"))
    ]
    if not struct_revs:
        return
    by_rev: dict[str, list[list]] = defaultdict(list)
    for rev_id, region in regions:
        if region.get("near_tag") and str(region["near_tag"]).upper() in linked_tags:
            continue
        if region.get("bbox_pt"):
            by_rev[rev_id].append(region["bbox_pt"])
    for rev_id, boxes in by_rev.items():
        if index.sheets.get(rev_id) is None or index.sheets[rev_id].discipline != "architectural":
            continue
        for s_rev in struct_revs:
            try:
                alignment = compute_alignment(session, rev_id, s_rev)
            except (NotImplementedError, ValueError) as exc:
                log.info("alignment unavailable for possible effects: %s", type(exc).__name__)
                return
            if alignment.needs_manual_points:
                continue
            a, b, c, d, e, f = alignment.transform
            for box in boxes:
                hits: list[El] = []
                for t in index.of_type(s_rev, "tag"):
                    if index.in_schedule(t) or not t.bbox_pt:
                        continue
                    x0, y0, x1, y1 = t.bbox_pt
                    pts = [(a * x + c * y + e, b * x + d * y + f) for x, y in ((x0, y0), (x1, y1))]
                    tb = [
                        min(p[0] for p in pts),
                        min(p[1] for p in pts),
                        max(p[0] for p in pts),
                        max(p[1] for p in pts),
                    ]
                    if tb[0] <= box[2] and tb[2] >= box[0] and tb[1] <= box[3] and tb[3] >= box[1]:
                        hits.append(t)
                if not hits:
                    continue
                a_sheet, s_sheet = index.sheet_number(rev_id), index.sheet_number(s_rev)
                names = ", ".join(sorted({h.mark or "element" for h in hits}))
                region_ev = evidence_item(rev_id, box, label="Changed line work")
                evidence = [region_ev] + [_ev(index, h, f"{h.mark} on {s_sheet}") for h in hits]
                keys = [_key(index, h) for h in hits]
                stored = store_finding(
                    session,
                    project_id=project_id,
                    run_id=run_id,
                    author_id=AGENT_ID,
                    title=f"Changed line work on {a_sheet} may affect {names} on {s_sheet}",
                    body=(
                        f"Line work changed on {a_sheet} in a region that no linked element "
                        "explains. "
                        f"After aligning {a_sheet} with {s_sheet} on the grid, the region overlaps "
                        f"{names}. Lower confidence: check whether the change affects them."
                    ),
                    evidence=evidence,
                    fingerprint=compute_fingerprint(
                        "cross-discipline.possible_effect",
                        keys,
                        [a_sheet],
                        f"{round(box[0] / 20)}:{round(box[1] / 20)}",
                    ),
                    rule_key="cross-discipline.possible_effect",
                    recommendation=(
                        f"Overlay {a_sheet} on {s_sheet} and check whether {names} is affected."
                    ),
                    kind="possible_effect",
                    severity="info",
                    confidence=0.4,
                )
                result.stored.append(stored)
                _record(session, run_id, rev_id, "flagged", f"possible effect on {names}")
                if not stored.suppressed:
                    items_by_discipline["structural"].append(
                        NoticeItem(
                            changed=f"Changed line work on {a_sheet}",
                            where=a_sheet,
                            affects=f"possibly {names} on {s_sheet} (lower confidence)",
                            finding_ids=[stored.finding.id],
                        )
                    )
                    if s_sheet not in affected_sheets["structural"]:
                        affected_sheets["structural"].append(s_sheet)


def run_cross_discipline_check(
    session: Session,
    project_id: str,
    new_revision_ids: list[str],
    visitor_id: str | None = None,
) -> dict:
    """Run the check for newly ingested revisions and draft notices.

    Revisions that are the first revision of their sheet are skipped (nothing
    to compare against). Safe to call twice: findings are deduplicated by
    fingerprint and a notice for the same findings is reused. Commits.

    Args:
        session: Open database session.
        project_id: The project.
        new_revision_ids: Sheet revisions just ingested, e.g. A-101 rev B and A-501 rev B.
        visitor_id: Who triggered it, for the run record.

    Returns:
        {"run_id": str | None, "changes": [RevisionChanges.to_dict(), ...],
         "findings": [finding dict, ...], "notices": [notice dict, ...],
         "message": str}. `message` never says a change is safe (R17.6).
        `run_id` is None when no revision had an earlier one to compare with.
    """
    from agents.report import finish_run_report

    # The check runs right after a document's links are rebuilt: bring the
    # search text of tags and schedule rows, which names what they link to,
    # up to date. A failure is logged there, never raised.
    refresh_linked_chunks(session, project_id)
    run = Run(
        project_id=project_id,
        kind="cross_discipline",
        agent_ids=[AGENT_ID],
        scope={"sheet_revision_ids": list(new_revision_ids)},
        visitor_id=visitor_id,
        status="running",
    )
    session.add(run)
    session.flush()
    result = check_revisions(session, project_id, list(new_revision_ids), run.id)
    if not result.compared:
        session.delete(run)
        session.commit()
        return {
            "run_id": None,
            "changes": [],
            "findings": [],
            "notices": [],
            "message": result.message,
        }
    run.status = "finished"
    run.finished_at = utcnow()
    run.report = {
        "plan": {"agents": {AGENT_ID: {"checks_total": len(result.compared)}}},
        "message": result.message,
    }
    session.add(run)
    session.flush()
    finish_run_report(session, run, extra={"message": result.message})
    session.commit()
    shown = [s.finding for s in result.stored if not s.suppressed]
    return {
        "run_id": run.id,
        "changes": result.changes,
        "findings": findings_out(session, shown),
        "notices": [notice_out(n) for n in result.notices],
        "message": result.message,
    }
