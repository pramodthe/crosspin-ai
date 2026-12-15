"""Check-plan primitives for lookup rules, run as code over the element index.

A lookup rule's `plan` is a small JSON object naming one primitive
(design.md 7.2), for example:

    {"op": "every_has_link", "select": {"type": "tag", "tag_kind": ["window", "door"]},
     "link": "scheduled_by"}

`parse_plan()` validates a plan; `run_plan()` runs it over a `ProjectIndex`
(an in-memory snapshot of the project's current sheets, elements and links)
and returns a status per sheet plus the flags that become findings. No model
is involved anywhere in this module (R14.3).

Primitives:
    every_has_link: every selected element has a link of a given kind (R15.1).
    every_row_has_tag: every schedule row has a tag with its mark (R15.2).
    reference_resolves: every reference names a sheet in the set (R15.3).
    linked_values_equal: linked elements agree on a value within a tolerance (R15.4).
    field_present: a title block field has a value on every sheet (R15.5).
    sheet_list_matches: the sheet list and the sheets in the set agree (R15.6).
    text_present: the notes of a sheet mention given words (company rules).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlmodel import Session, select

from index.models import Element, Link, Sheet, SheetRevision
from index.numbers import find_sheet, number_key
from reader.scale import not_drawn_to_scale

# ---------------------------------------------------------------------------
# Plan schemas
# ---------------------------------------------------------------------------


class Selector(BaseModel):
    """Which elements a primitive looks at.

    Attributes:
        type: Element type, e.g. "tag".
        tag_kind: Tag kinds to keep, e.g. ["window", "door"]; None keeps all.
    """

    model_config = ConfigDict(extra="forbid")

    type: str
    tag_kind: list[str] | None = None


class EveryHasLink(BaseModel):
    """Every selected element has a link of the given kind."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["every_has_link"]
    select: Selector
    link: str
    direction: Literal["out", "in", "any"] = "out"


class EveryRowHasTag(BaseModel):
    """Every schedule row (of the given kinds) has a tag with its mark on some sheet."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["every_row_has_tag"]
    schedule_kind: list[str] | None = None


class ReferenceResolves(BaseModel):
    """Every detail or section reference names a sheet that is in the set."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["reference_resolves"]


class LinkedSide(BaseModel):
    """One side of a comparison: an element reached from the anchor, and a value.

    Attributes:
        link: Link kind to follow from the anchor; None means the anchor itself.
        direction: "out" follows links from the anchor, "in" links to it.
        attribute: The attribute to compare, e.g. "width_mm".
        label: How the side is named in findings, e.g. "dimension".
    """

    model_config = ConfigDict(extra="forbid")

    link: str | None = None
    direction: Literal["out", "in"] = "out"
    attribute: str
    label: str = "value"


class LinkedValuesEqual(BaseModel):
    """Two elements linked through an anchor agree on a value within a tolerance."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["linked_values_equal"]
    select: Selector
    left: LinkedSide
    right: LinkedSide
    tolerance: float = Field(default=10.0, ge=0)


class FieldPresent(BaseModel):
    """Every sheet's title block has a value for each named field."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["field_present"]
    fields: list[str] = Field(default_factory=list)
    field: str | None = None

    @model_validator(mode="after")
    def _one_or_more(self) -> FieldPresent:
        if self.field and self.field not in self.fields:
            self.fields = [*self.fields, self.field]
        self.field = None
        if not self.fields:
            raise ValueError("field_present needs at least one field")
        self.fields = [f.strip().lower().replace(" ", "_") for f in self.fields]
        return self


class SheetListMatches(BaseModel):
    """The sheet list names exactly the sheets in the set (skipped without a list)."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["sheet_list_matches"]


class TextPresent(BaseModel):
    """The notes of each sheet that has notes mention every given word.

    Attributes:
        terms: Words that must all appear, matched on word stems, e.g. ["waterproof"].
        pattern: A phrase whose significant words are used as terms.
        heading: Only notes blocks whose heading contains this word count,
            e.g. "general" for GENERAL NOTES; None means every notes block.
    """

    model_config = ConfigDict(extra="forbid")

    op: Literal["text_present"]
    terms: list[str] = Field(default_factory=list)
    pattern: str | None = None
    heading: str | None = None

    @model_validator(mode="after")
    def _terms(self) -> TextPresent:
        if self.pattern and not self.terms:
            self.terms = significant_words(self.pattern)
        # Stems are taken at match time, so validating twice changes nothing.
        self.terms = [t.strip().lower() for t in self.terms if t.strip()]
        if not self.terms:
            raise ValueError("text_present needs at least one term")
        return self


Plan = Annotated[
    EveryHasLink
    | EveryRowHasTag
    | ReferenceResolves
    | LinkedValuesEqual
    | FieldPresent
    | SheetListMatches
    | TextPresent,
    Field(discriminator="op"),
]
_PLAN_ADAPTER: TypeAdapter[Any] = TypeAdapter(Plan)

PRIMITIVES = (
    "every_has_link",
    "every_row_has_tag",
    "reference_resolves",
    "linked_values_equal",
    "field_present",
    "sheet_list_matches",
    "text_present",
)


def parse_plan(plan: dict) -> BaseModel:
    """Validate a check plan.

    Args:
        plan: e.g. {"op": "field_present", "field": "date"}.

    Returns:
        The validated plan model.

    Raises:
        pydantic.ValidationError: If the plan does not match any primitive.
    """
    return _PLAN_ADAPTER.validate_python(plan)


def plan_json_schema() -> dict:
    """Return the JSON schema of all primitives, for the rule compiler's prompt."""
    return _PLAN_ADAPTER.json_schema()


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

_STOP = {
    "a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "at", "by", "with",
    "all", "every", "each", "any", "is", "are", "be", "shall", "must", "should", "include",
    "includes", "show", "shows", "state", "states", "note", "notes", "general", "drawing",
    "drawings", "sheet", "sheets", "that", "this", "where", "which", "as", "from", "its",
}  # fmt: skip


def stem(word: str) -> str:
    """Return a crude word stem used for matching, e.g. "waterproofing" -> "waterproof"."""
    w = word.lower().strip()
    for suffix in ("ing", "ed", "es", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 4:
            return w[: -len(suffix)]
    return w


def significant_words(text: str) -> list[str]:
    """Return the words of a phrase that carry meaning, in order, without repeats.

    Args:
        text: e.g. "a waterproofing note for all wet areas".

    Returns:
        e.g. ["waterproofing", "wet", "areas"]. Empty if only stop words remain.
    """
    seen: list[str] = []
    for w in re.findall(r"[A-Za-z][A-Za-z\-]+", text):
        lw = w.lower()
        if lw not in _STOP and lw not in seen:
            seen.append(lw)
    return seen


def text_has_terms(text: str, terms: list[str]) -> bool:
    """Return whether every term stem appears in the text as a word or word start."""
    words = [stem(w) for w in re.findall(r"[A-Za-z][A-Za-z\-]*", text or "")]
    stems = [stem(t) for t in terms]
    return all(any(w == t or w.startswith(t) for w in words) for t in stems)


# ---------------------------------------------------------------------------
# Project index snapshot
# ---------------------------------------------------------------------------

MARK_PREFIX_KIND = {
    "W": "window",
    "D": "door",
    "L": "lintel",
    "B": "beam",
    "C": "column",
    "F": "footing",
}


@dataclass
class El:
    """A read-only copy of one element, detached from the database session."""

    id: str
    revision_id: str
    type: str
    tag: str | None
    tag_kind: str | None
    text: str | None
    bbox_pt: list
    bbox_mm: list | None
    position_mm: list | None
    attributes: dict
    fingerprint: str
    confidence: float

    @property
    def mark(self) -> str | None:
        """The tag or schedule mark, upper case, e.g. "W3"; None when it has none."""
        value = self.tag or self.attributes.get("mark")
        return str(value).strip().upper() if value else None

    @property
    def body_text(self) -> str:
        """The element's text: the `text` column, else attributes["text"], else ""."""
        return self.text or str(self.attributes.get("text") or "")


@dataclass
class SheetInfo:
    """One sheet revision in the snapshot, with its sheet number."""

    revision_id: str
    sheet_id: str | None
    sheet_number: str
    title: str
    discipline: str
    revision: str | None
    width_pt: float
    height_pt: float


@dataclass
class LinkInfo:
    """One link between two elements of the snapshot."""

    id: str
    from_id: str
    to_id: str
    kind: str
    basis: str
    confidence: float
    cross_discipline: bool


def _center(b: list) -> tuple[float, float]:
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def _inside(point: tuple[float, float], box: list, pad: float = 1.0) -> bool:
    return box[0] - pad <= point[0] <= box[2] + pad and box[1] - pad <= point[1] <= box[3] + pad


def union_bbox(boxes: list[list]) -> list | None:
    """Return the box enclosing all boxes, or None when there are none."""
    boxes = [b for b in boxes if b and len(b) == 4]
    if not boxes:
        return None
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


class ProjectIndex:
    """An in-memory snapshot of a project's sheets, elements and links.

    Load it once per run with `ProjectIndex.load(...)`; primitives only read it.

    Attributes:
        project_id: The project.
        sheets: Sheet revision id to `SheetInfo`, for the revisions loaded.
        elements: Element id to `El`.
        by_revision: Sheet revision id to its elements.
        all_sheet_numbers: Every sheet number in the project, upper case,
            including sheets whose current revision is not ready.
    """

    def __init__(self, project_id: str):
        self.project_id = project_id
        self.sheets: dict[str, SheetInfo] = {}
        self.elements: dict[str, El] = {}
        self.by_revision: dict[str, list[El]] = defaultdict(list)
        self.links_out: dict[str, list[LinkInfo]] = defaultdict(list)
        self.links_in: dict[str, list[LinkInfo]] = defaultdict(list)
        self.all_sheet_numbers: set[str] = set()
        self._in_schedule: dict[str, bool] = {}

    @classmethod
    def load(
        cls, session: Session, project_id: str, revision_ids: list[str] | None = None
    ) -> ProjectIndex:
        """Read a snapshot of the project from the database.

        Args:
            session: Open database session.
            project_id: The project.
            revision_ids: Sheet revisions to load; None loads every current,
                ready revision that belongs to a sheet.

        Returns:
            The snapshot. Empty (no sheets) when nothing is ready yet.
        """
        idx = cls(project_id)
        sheets = {
            s.id: s for s in session.exec(select(Sheet).where(Sheet.project_id == project_id))
        }
        idx.all_sheet_numbers = {
            s.sheet_number.strip().upper() for s in sheets.values() if s.sheet_number
        }
        query = select(SheetRevision).where(SheetRevision.project_id == project_id)
        revisions = list(session.exec(query))
        if revision_ids is None:
            chosen = [r for r in revisions if r.is_current and r.status == "ready" and r.sheet_id]
        else:
            wanted = set(revision_ids)
            chosen = [r for r in revisions if r.id in wanted and r.sheet_id]
        for rev in chosen:
            sheet = sheets.get(rev.sheet_id or "")
            if sheet is None:
                continue
            idx.sheets[rev.id] = SheetInfo(
                revision_id=rev.id,
                sheet_id=rev.sheet_id,
                sheet_number=sheet.sheet_number,
                title=sheet.title or "",
                discipline=rev.discipline or sheet.discipline,
                revision=rev.revision,
                width_pt=rev.width_pt or 0.0,
                height_pt=rev.height_pt or 0.0,
            )
        if not idx.sheets:
            return idx
        rev_ids = list(idx.sheets)
        for e in session.exec(select(Element).where(Element.sheet_revision_id.in_(rev_ids))):  # type: ignore[attr-defined]
            el = El(
                id=e.id,
                revision_id=e.sheet_revision_id,
                type=e.type,
                tag=e.tag,
                tag_kind=e.tag_kind,
                text=e.text,
                bbox_pt=list(e.bbox_pt or []),
                bbox_mm=list(e.bbox_mm) if e.bbox_mm else None,
                position_mm=list(e.position_mm) if e.position_mm else None,
                attributes=dict(e.attributes or {}),
                fingerprint=e.fingerprint or "",
                confidence=e.confidence,
            )
            idx.elements[el.id] = el
            idx.by_revision[el.revision_id].append(el)
        for link in session.exec(select(Link).where(Link.project_id == project_id)):
            if link.from_element_id in idx.elements and link.to_element_id in idx.elements:
                info = LinkInfo(
                    id=link.id,
                    from_id=link.from_element_id,
                    to_id=link.to_element_id,
                    kind=link.kind,
                    basis=link.basis,
                    confidence=link.confidence,
                    cross_discipline=link.cross_discipline,
                )
                idx.links_out[info.from_id].append(info)
                idx.links_in[info.to_id].append(info)
        return idx

    # --- lookups -----------------------------------------------------------

    def sheet_number(self, revision_id: str) -> str:
        """Return the sheet number of a loaded revision, e.g. "A-101"; "" if unknown."""
        info = self.sheets.get(revision_id)
        return info.sheet_number if info else ""

    def of_type(self, revision_id: str, type_: str) -> list[El]:
        """Return the elements of one type on one sheet revision, in reading order."""
        return [e for e in self.by_revision.get(revision_id, []) if e.type == type_]

    def note_blocks(self, revision_id: str) -> list[El]:
        """Return a sheet's notes blocks, leaving out short labels (room names, view titles)."""
        return [n for n in self.of_type(revision_id, "note") if n.attributes.get("kind") != "label"]

    def all_of_type(self, type_: str) -> list[El]:
        """Return the elements of one type on every loaded sheet revision."""
        return [e for e in self.elements.values() if e.type == type_]

    def linked(self, element_id: str, kind: str, direction: str = "out") -> list[El]:
        """Return elements linked to one element by a link kind.

        Args:
            element_id: The element to start from.
            kind: Link kind, e.g. "scheduled_by".
            direction: "out" (links from it), "in" (links to it) or "any".

        Returns:
            The linked elements that are in the snapshot. Empty if none.
        """
        found: list[El] = []
        if direction in ("out", "any"):
            found += [
                self.elements[li.to_id]
                for li in self.links_out.get(element_id, [])
                if li.kind == kind
            ]
        if direction in ("in", "any"):
            found += [
                self.elements[li.from_id]
                for li in self.links_in.get(element_id, [])
                if li.kind == kind
            ]
        return found

    def in_schedule(self, el: El) -> bool:
        """Return whether an element sits inside a schedule table on its sheet."""
        if el.id in self._in_schedule:
            return self._in_schedule[el.id]
        result = False
        if el.type != "schedule_row" and el.bbox_pt and len(el.bbox_pt) == 4:
            c = _center(el.bbox_pt)
            for other in self.by_revision.get(el.revision_id, []):
                if (
                    other.type in ("schedule", "schedule_row")
                    and other.bbox_pt
                    and _inside(c, other.bbox_pt)
                ):
                    result = True
                    break
        self._in_schedule[el.id] = result
        return result

    def row_kind(self, row: El) -> str | None:
        """Return the kind of a schedule row, e.g. "window"; None when unknown."""
        kind = row.attributes.get("schedule_kind") or row.tag_kind
        if kind:
            return str(kind).lower()
        c = _center(row.bbox_pt) if row.bbox_pt and len(row.bbox_pt) == 4 else None
        for sched in self.of_type(row.revision_id, "schedule"):
            if c and sched.bbox_pt and _inside(c, sched.bbox_pt, pad=4.0):
                skind = sched.attributes.get("schedule_kind")
                if skind:
                    return str(skind).lower()
        mark = row.mark or ""
        return MARK_PREFIX_KIND.get(mark[:1]) if mark else None

    def tag_kind_of(self, el: El) -> str | None:
        """Return a tag's kind, from the reader or from its letter, e.g. "door"."""
        if el.tag_kind:
            return el.tag_kind.lower()
        mark = el.mark or ""
        return MARK_PREFIX_KIND.get(mark[:1]) if mark else None

    def title_value(self, revision_id: str, field_name: str) -> str | None:
        """Return a title block field's value on a sheet, or None when it is empty.

        Args:
            revision_id: The sheet revision.
            field_name: e.g. "revision", "scale", "date".

        Returns:
            The value from the reader's title fields; for sheet number, title
            and revision, the stored sheet values are used when no title field
            holds one. None when no value was found.
        """
        for el in self.of_type(revision_id, "title_field"):
            if str(el.attributes.get("field", "")).lower() == field_name:
                value = str(el.attributes.get("value") or el.text or "").strip()
                if value:
                    return value
        info = self.sheets.get(revision_id)
        if info is None:
            return None
        fallback = {
            "sheet_number": info.sheet_number,
            "title": info.title,
            "revision": info.revision,
        }
        value = fallback.get(field_name)
        return value.strip() if isinstance(value, str) and value.strip() else None

    def title_block_bbox(self, revision_id: str) -> list:
        """Return the box around the title block, or the sheet's bottom-right corner."""
        box = union_bbox([e.bbox_pt for e in self.of_type(revision_id, "title_field")])
        return box or self._corner(revision_id)

    def notes_bbox(self, revision_id: str) -> list:
        """Return the box around the sheet's notes, or the whole sheet when it has none."""
        box = union_bbox([e.bbox_pt for e in self.note_blocks(revision_id)])
        return box or self.sheet_bbox(revision_id)

    def sheet_bbox(self, revision_id: str) -> list:
        """Return the whole page box in points."""
        info = self.sheets.get(revision_id)
        w = info.width_pt if info and info.width_pt else 2384.0
        h = info.height_pt if info and info.height_pt else 1684.0
        return [0.0, 0.0, w, h]

    def _corner(self, revision_id: str) -> list:
        x0, y0, x1, y1 = self.sheet_bbox(revision_id)
        return [x1 - (x1 - x0) * 0.25, y1 - (y1 - y0) * 0.2, x1, y1]

    def schedule_sheets(self, kind: str | None) -> list[str]:
        """Return the sheet numbers holding schedule rows of a kind, sorted."""
        numbers = {
            self.sheet_number(r.revision_id)
            for r in self.all_of_type("schedule_row")
            if kind is None or self.row_kind(r) == kind
        }
        return sorted(n for n in numbers if n)


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass
class Flag:
    """One problem a primitive found; becomes one finding.

    Attributes:
        revision_id: The sheet revision the finding is mainly about.
        elements: Evidence elements, most important first.
        labels: A short label per evidence element, e.g. "W2 schedule row".
        values: Values for the finding title and body templates.
        region_pt: Where to pin it when there are no evidence elements.
        discriminator: Extra text that keeps two flags on the same sheet
            apart when they have no elements, e.g. the field name.
    """

    revision_id: str
    elements: list[El] = field(default_factory=list)
    labels: list[str | None] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    region_pt: list | None = None
    discriminator: str = ""


@dataclass
class PlanResult:
    """A primitive's outcome over the sheets in scope.

    Attributes:
        statuses: Sheet revision id to "passed", "flagged" or "not_applicable".
        flags: The problems found, one per future finding.
    """

    statuses: dict[str, str] = field(default_factory=dict)
    flags: list[Flag] = field(default_factory=list)

    def finish(self, scope: list[str], applicable: set[str]) -> PlanResult:
        """Fill in each sheet's status from the flags and the applicable sheets."""
        flagged = {f.revision_id for f in self.flags}
        for rev in scope:
            if rev in flagged:
                self.statuses[rev] = "flagged"
            elif rev in applicable:
                self.statuses[rev] = "passed"
            else:
                self.statuses[rev] = "not_applicable"
        return self


# ---------------------------------------------------------------------------
# Primitives
# ---------------------------------------------------------------------------


def _matches(index: ProjectIndex, el: El, sel: Selector) -> bool:
    if el.type != sel.type:
        return False
    if sel.tag_kind:
        kind = index.row_kind(el) if el.type == "schedule_row" else index.tag_kind_of(el)
        if kind not in sel.tag_kind:
            return False
    if el.type == "tag" and index.in_schedule(el):
        return False  # a mark printed inside a schedule table is not a drawn tag
    return True


def _every_has_link(plan: EveryHasLink, index: ProjectIndex, scope: list[str]) -> PlanResult:
    result, applicable = PlanResult(), set()
    for rev in scope:
        groups: dict[str, list[El]] = defaultdict(list)
        for el in index.by_revision.get(rev, []):
            if _matches(index, el, plan.select):
                if plan.link == "scheduled_by" and not index.schedule_sheets(
                    index.tag_kind_of(el) or plan.select.type
                ):
                    # The set has no schedule of this kind at all (none drawn yet, or
                    # none read from a scanned set): there is nothing to check the tag
                    # against, and flagging every tag would only repeat that.
                    continue
                applicable.add(rev)
                if not index.linked(el.id, plan.link, plan.direction):
                    groups[el.mark or el.id].append(el)
        for mark, els in groups.items():
            kind = index.tag_kind_of(els[0]) or plan.select.type
            sheets = index.schedule_sheets(kind)
            result.flags.append(
                Flag(
                    revision_id=rev,
                    elements=els,
                    labels=[mark] * len(els),
                    values={
                        "tag": mark,
                        "kind": kind,
                        "sheet": index.sheet_number(rev),
                        "schedule_sheets": ", ".join(sheets) if sheets else "none found",
                    },
                )
            )
    return result.finish(scope, applicable)


def _every_row_has_tag(plan: EveryRowHasTag, index: ProjectIndex, scope: list[str]) -> PlanResult:
    result, applicable = PlanResult(), set()
    drawn = {t.mark for t in index.all_of_type("tag") if t.mark and not index.in_schedule(t)}
    checked = ", ".join(sorted(index.sheet_number(r) for r in index.sheets))
    for rev in scope:
        for row in index.of_type(rev, "schedule_row"):
            kind = index.row_kind(row)
            if plan.schedule_kind and kind not in plan.schedule_kind:
                continue
            if not row.mark:
                continue
            applicable.add(rev)
            linked_tags = [
                t for t in index.linked(row.id, "scheduled_by", "in") if not index.in_schedule(t)
            ]
            if row.mark in drawn or linked_tags:
                continue
            result.flags.append(
                Flag(
                    revision_id=rev,
                    elements=[row],
                    labels=[f"{row.mark} schedule row"],
                    values={
                        "mark": row.mark,
                        "tag": row.mark,
                        "kind": kind or "schedule",
                        "sheet": index.sheet_number(rev),
                        "sheets_checked": checked,
                    },
                )
            )
    return result.finish(scope, applicable)


_REF_RE = re.compile(r"(?P<detail>[A-Za-z0-9]+)\s*/\s*(?P<sheet>[A-Za-z]{1,2}-?\d{2,4})")


def reference_target(el: El) -> tuple[str | None, str | None]:
    """Return a reference's (detail number, target sheet), e.g. ("5", "A-301")."""
    target = el.attributes.get("target_sheet")
    detail = el.attributes.get("detail_number")
    if not target:
        m = _REF_RE.search(el.body_text or el.tag or "")
        if m:
            detail, target = detail or m.group("detail"), m.group("sheet")
    return (str(detail) if detail else None), (str(target).strip().upper() if target else None)


def _reference_resolves(
    plan: ReferenceResolves, index: ProjectIndex, scope: list[str]
) -> PlanResult:
    """One flag per missing sheet, pinned on every callout to it, on every sheet.

    A set that leaves out its section sheets has the same callouts to them on
    every plan; one issue per missing sheet ("A3101 is called up but is not in
    the set", pinned on each callout) says what is wrong once, where a flag per
    callout would repeat it dozens of times.
    """
    result, applicable = PlanResult(), set()
    missing: dict[str, list[tuple[str, El, str]]] = {}
    for rev in scope:
        for ref in index.of_type(rev, "reference"):
            detail, target = reference_target(ref)
            if not target:
                continue
            applicable.add(rev)
            if index.linked(ref.id, "references", "out") or find_sheet(
                target, index.all_sheet_numbers
            ):
                continue
            text = f"{detail}/{target}" if detail else target
            missing.setdefault(number_key(target), []).append((rev, ref, text))
    flagged: set[str] = set()
    for hits in missing.values():
        revs = list(dict.fromkeys(rev for rev, _, _ in hits))
        flagged.update(revs)
        target = reference_target(hits[0][1])[1]
        callouts = list(dict.fromkeys(text for _, _, text in hits))
        result.flags.append(
            Flag(
                revision_id=revs[0],
                elements=[ref for _, ref, _ in hits],
                labels=[f"{text} on {index.sheet_number(rev)}" for rev, _, text in hits],
                values={
                    "reference": ", ".join(callouts),
                    "detail": "",
                    "target_sheet": target,
                    "sheet": ", ".join(index.sheet_number(r) for r in revs),
                    "callout_count": len(hits),
                    "sheet_count": len(revs),
                    "sheets_in_set": ", ".join(sorted(index.all_sheet_numbers)),
                },
                discriminator=f"missing:{number_key(target)}",
            )
        )
    result.finish(scope, applicable)
    for rev in flagged:
        result.statuses[rev] = "flagged"  # every sheet calling it up, not only the first
    return result


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
        return float(m.group(0)) if m else None
    return None


def _side(index: ProjectIndex, anchor: El, side: LinkedSide) -> list[El]:
    if side.link is None:
        return [anchor]
    found = index.linked(anchor.id, side.link, side.direction)
    if not found and side.link == "dimension_of" and side.direction == "in" and anchor.mark:
        # Dimensions may carry the tag they measure instead of (or as well as) a link.
        found = [
            d
            for d in index.of_type(anchor.revision_id, "dimension")
            if str(d.attributes.get("related_tag") or "").upper() == anchor.mark
        ]
    return found


def _fmt(value: float) -> str:
    return str(int(round(value))) if abs(value - round(value)) < 1e-6 else f"{value:.1f}"


def _linked_values_equal(
    plan: LinkedValuesEqual, index: ProjectIndex, scope: list[str]
) -> PlanResult:
    result, applicable = PlanResult(), set()
    seen: set[tuple[str, str]] = set()
    for rev in scope:
        for anchor in index.by_revision.get(rev, []):
            if not _matches(index, anchor, plan.select):
                continue
            for left in _side(index, anchor, plan.left):
                lv = _number(left.attributes.get(plan.left.attribute))
                if lv is None:
                    continue
                for right in _side(index, anchor, plan.right):
                    rv = _number(right.attributes.get(plan.right.attribute))
                    if rv is None:
                        continue
                    applicable.add(rev)
                    if abs(lv - rv) <= plan.tolerance or (left.id, right.id) in seen:
                        continue
                    seen.add((left.id, right.id))
                    tag = anchor.mark or ""
                    evidence = [left, right] + (
                        [anchor] if anchor.id not in (left.id, right.id) else []
                    )
                    labels = [f"{tag} {plan.left.label}", f"{tag} {plan.right.label}", tag][
                        : len(evidence)
                    ]
                    result.flags.append(
                        Flag(
                            revision_id=rev,
                            elements=evidence,
                            labels=labels,
                            values={
                                "tag": tag,
                                "left_label": plan.left.label,
                                "right_label": plan.right.label,
                                "left_value": _fmt(lv),
                                "right_value": _fmt(rv),
                                "left_sheet": index.sheet_number(left.revision_id),
                                "right_sheet": index.sheet_number(right.revision_id),
                                "difference": _fmt(abs(lv - rv)),
                                "tolerance": _fmt(plan.tolerance),
                                "sheet": index.sheet_number(rev),
                            },
                        )
                    )
    return result.finish(scope, applicable)


FIELD_LABELS = {
    "sheet_number": "sheet number",
    "title": "drawing title",
    "revision": "revision",
    "scale": "scale",
    "date": "date",
    "project": "project name",
    "drawn": "drawn by",
}


def _not_drawn_to_scale(index: ProjectIndex, rev: str) -> bool:
    return not_drawn_to_scale(index.title_value(rev, "title"))


def _field_present(plan: FieldPresent, index: ProjectIndex, scope: list[str]) -> PlanResult:
    result = PlanResult()
    for rev in scope:
        for name in plan.fields:
            if index.title_value(rev, name):
                continue
            if name == "scale" and _not_drawn_to_scale(index, rev):
                continue  # a render, axonometric, palette or drawing list has no scale
            label = FIELD_LABELS.get(name, name.replace("_", " "))
            result.flags.append(
                Flag(
                    revision_id=rev,
                    region_pt=index.title_block_bbox(rev),
                    labels=[f"Title block: {label}"],
                    values={"field": name, "field_label": label, "sheet": index.sheet_number(rev)},
                    discriminator=name,
                )
            )
    return result.finish(scope, set(scope))


def _sheet_list_matches(
    plan: SheetListMatches, index: ProjectIndex, scope: list[str]
) -> PlanResult:
    result, applicable = PlanResult(), set()
    for rev in scope:
        entries = index.of_type(rev, "sheet_list_entry")
        if not entries:
            continue
        applicable.add(rev)
        listed: dict[str, El] = {}
        for e in entries:
            number = str(e.attributes.get("sheet_number") or e.tag or "").strip().upper()
            if number:
                listed[number] = e
        # One flag for what the list names that is not in the set, one for what
        # the set has that the list leaves out: a list of a whole project read
        # against one package names dozens of other sheets, which is one fact.
        absent = [
            (n, e) for n, e in listed.items() if not find_sheet(n, index.all_sheet_numbers)
        ]
        if absent:
            names = [n for n, _ in absent]
            result.flags.append(
                Flag(
                    revision_id=rev,
                    elements=[e for _, e in absent],
                    labels=names,
                    values={
                        "listed": ", ".join(names),
                        "sheet": index.sheet_number(rev),
                        "problem": (
                            f"lists {names[0]}, which is not in the set"
                            if len(names) == 1
                            else f"lists {len(names)} sheets that are not in the set: "
                            f"{_shortlist(names)}"
                        ),
                    },
                    discriminator="listed-not-in-set",
                )
            )
        discipline = index.sheets[rev].discipline
        unlisted = sorted(
            info.sheet_number.strip().upper()
            for info in index.sheets.values()
            if info.discipline == discipline
            and not find_sheet(info.sheet_number.strip().upper(), listed)
        )
        if unlisted:
            result.flags.append(
                Flag(
                    revision_id=rev,
                    region_pt=union_bbox([e.bbox_pt for e in entries]),
                    labels=[f"Sheet list: {n} missing" for n in unlisted],
                    values={
                        "listed": ", ".join(unlisted),
                        "sheet": index.sheet_number(rev),
                        "problem": (
                            f"does not list {unlisted[0]}, which is in the set"
                            if len(unlisted) == 1
                            else f"does not list {len(unlisted)} sheets that are in the set: "
                            f"{_shortlist(unlisted)}"
                        ),
                    },
                    discriminator="in-set-not-listed",
                )
            )
    return result.finish(scope, applicable)


def _shortlist(names: list[str], most: int = 12) -> str:
    """Name up to `most` items, then say how many more: "A1, A2 and 7 more"."""
    if len(names) <= most:
        return ", ".join(names)
    return f"{', '.join(names[:most])} and {len(names) - most} more"


def _note_heading(note: El) -> str:
    heading = note.attributes.get("heading")
    if heading:
        return str(heading)
    return (note.body_text.strip().splitlines() or [""])[0]


def _text_present(plan: TextPresent, index: ProjectIndex, scope: list[str]) -> PlanResult:
    result, applicable = PlanResult(), set()
    terms_text = ", ".join(f'"{t}"' for t in plan.terms)
    for rev in scope:
        notes = index.note_blocks(rev)
        if plan.heading:
            word = plan.heading.lower()
            notes = [n for n in notes if word in _note_heading(n).lower()]
        if not notes:
            continue
        applicable.add(rev)
        combined = " ".join(n.body_text for n in notes)
        if text_has_terms(combined, plan.terms):
            continue
        result.flags.append(
            Flag(
                revision_id=rev,
                region_pt=index.notes_bbox(rev),
                labels=["Notes"],
                values={
                    "terms": terms_text,
                    "note_count": len(notes),
                    "sheet": index.sheet_number(rev),
                },
                discriminator="notes",
            )
        )
    return result.finish(scope, applicable)


_RUNNERS = {
    "every_has_link": _every_has_link,
    "every_row_has_tag": _every_row_has_tag,
    "reference_resolves": _reference_resolves,
    "linked_values_equal": _linked_values_equal,
    "field_present": _field_present,
    "sheet_list_matches": _sheet_list_matches,
    "text_present": _text_present,
}


def run_plan(plan: dict | BaseModel, index: ProjectIndex, scope: list[str]) -> PlanResult:
    """Run one check plan over the sheets in scope.

    Args:
        plan: A plan dict or validated plan model.
        index: The project snapshot.
        scope: Sheet revision ids the rule applies to.

    Returns:
        A status for every sheet in scope and the flags found. Flags are only
        raised on sheets in scope, though some primitives look across the
        whole snapshot (a schedule row's tag may be on any sheet).

    Raises:
        pydantic.ValidationError: If `plan` is a dict that is not a valid plan.
    """
    model = parse_plan(plan) if isinstance(plan, dict) else plan
    return _RUNNERS[model.op](model, index, scope)


# ---------------------------------------------------------------------------
# Plain-words interpretation and default finding text
# ---------------------------------------------------------------------------


def describe_plan(plan: dict | BaseModel) -> str:
    """Return what a plan checks, in plain words, e.g. for the rules panel (R14.2).

    Args:
        plan: A plan dict or validated plan model.

    Returns:
        One sentence, e.g. "Checks that every sheet's title block has a date."
    """
    p = parse_plan(plan) if isinstance(plan, dict) else plan
    if isinstance(p, EveryHasLink):
        kinds = " and ".join(p.select.tag_kind or [p.select.type])
        target = (
            "a row in the matching schedule" if p.link == "scheduled_by" else f"a '{p.link}' link"
        )
        if p.link == "scheduled_by":
            return (
                f"Checks that every {kinds} {p.select.type} has {target} (skipped for a kind "
                "with no schedule anywhere in the set)."
            )
        return f"Checks that every {kinds} {p.select.type} has {target}."
    if isinstance(p, EveryRowHasTag):
        kinds = " and ".join(p.schedule_kind or ["schedule"])
        return f"Checks that every row of the {kinds} schedules has a matching tag on some sheet."
    if isinstance(p, ReferenceResolves):
        return "Checks that every detail or section reference points to a sheet that is in the set."
    if isinstance(p, LinkedValuesEqual):
        return (
            f"Checks that the {p.left.label} ({p.left.attribute}) and the {p.right.label} "
            f"({p.right.attribute}) of each {p.select.type} agree within {_fmt(p.tolerance)} mm."
        )
    if isinstance(p, FieldPresent):
        labels = [FIELD_LABELS.get(f, f.replace("_", " ")) for f in p.fields]
        joined = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
        article = "an" if joined[:1] in "aeiou" else "a"
        text = f"Checks that every sheet's title block has {article} {joined}."
        if "scale" in p.fields:
            text = text[:-1] + (
                " (renders, perspectives, axonometrics, palettes, drawing lists and cover "
                "sheets need no scale)."
            )
        return text
    if isinstance(p, SheetListMatches):
        return (
            "Checks that the sheet list and the sheets in the set are the same "
            "(skipped when there is no list)."
        )
    if isinstance(p, TextPresent):
        words = ", ".join(f'"{t}"' for t in p.terms)
        if p.heading:
            return f"Checks that the {p.heading} notes on each sheet that has them mention {words}."
        return f"Checks that the notes on each sheet that has notes mention {words}."
    return "Checks the set with a lookup over the element index."


DEFAULT_TEMPLATES: dict[str, dict[str, str]] = {
    "every_has_link": {
        "title": "{tag} has no schedule row",
        "body": "Tag {tag} on {sheet} has no row in a {kind} schedule. "
        "Schedules checked: {schedule_sheets}.",
        "recommendation": "Add a row for {tag} to the {kind} schedule, or remove the tag if "
        "{tag} is no longer part of the design.",
    },
    "every_row_has_tag": {
        "title": "{mark} is scheduled but not tagged",
        "body": "The {kind} schedule on {sheet} has a row for {mark}, but no {mark} tag was "
        "found on any sheet. Sheets checked: {sheets_checked}.",
        "recommendation": "Tag {mark} where it occurs on the plans or elevations, or remove "
        "its row from the schedule.",
    },
    "reference_resolves": {
        "title": "Reference {reference} points to a missing sheet",
        "body": "Reference {reference} on {sheet} points to sheet {target_sheet}, which is not "
        "in the set. Sheets in the set: {sheets_in_set}.",
        "recommendation": "Add sheet {target_sheet} to the set, or update the reference on "
        "{sheet}.",
    },
    "linked_values_equal": {
        "title": "{tag}: {right_label} {right_value} vs {left_label} {left_value}",
        "body": "The {right_label} for {tag} on {right_sheet} gives {right_value} mm; the "
        "{left_label} on {left_sheet} gives {left_value} mm (difference {difference} mm, "
        "tolerance {tolerance} mm).",
        "recommendation": "Confirm which value is intended for {tag}, then update the other "
        "so both places agree.",
    },
    "field_present": {
        "title": "{sheet} title block has no {field_label}",
        "body": "No {field_label} was found in the title block of {sheet}.",
        "recommendation": "Fill in the {field_label} in the title block of {sheet}.",
    },
    "sheet_list_matches": {
        "title": "Sheet list on {sheet} {problem}",
        "body": "The sheet list on {sheet} {problem}.",
        "recommendation": "Update the sheet list so it names exactly the sheets in the set.",
    },
    "text_present": {
        "title": "{sheet}: notes do not mention {terms}",
        "body": "The notes on {sheet} do not mention {terms}.",
        "recommendation": "Add a note covering {terms} to {sheet}, or confirm another sheet "
        "covers it.",
    },
}


# every_has_link checks many kinds of link; its wording must name the right one.
_LINK_TEMPLATES: dict[str, dict[str, str]] = {
    "dimension_of": {
        "title": "{tag} has no dimension",
        "body": "No dimension on {sheet} spans the opening tagged {tag}.",
        "recommendation": "Add a dimension across the opening tagged {tag} on {sheet}.",
    },
    "references": {
        "title": "{tag} points to no sheet in the set",
        "body": "{tag} on {sheet} is not linked to a sheet in the set.",
        "recommendation": "Point {tag} at a sheet that is in the set, or add the missing sheet.",
    },
}


def template_for_plan(plan: dict) -> dict[str, str]:
    """Return the finding title and body templates that fit a check plan.

    Args:
        plan: A check plan, e.g. {"op": "every_has_link", "link": "dimension_of", ...}.

    Returns:
        The templates for the plan's primitive; for `every_has_link` they name
        the link checked (a schedule row, a dimension, ...). Empty for an
        unknown primitive.
    """
    op = plan.get("op", "")
    if op == "every_has_link":
        link = str(plan.get("link") or "scheduled_by")
        if link == "scheduled_by":
            return dict(DEFAULT_TEMPLATES[op])
        return dict(
            _LINK_TEMPLATES.get(
                link,
                {
                    "title": f"{{tag}} has no {link.replace('_', ' ')} link",
                    "body": f"{{tag}} on {{sheet}} has no {link.replace('_', ' ')} link.",
                },
            )
        )
    return dict(DEFAULT_TEMPLATES.get(op, {}))


def scope_for_plan(plan: dict) -> dict:
    """Return the sheets a check plan makes sense on, as a rule scope.

    A requirement for dimensions applies only to sheets that are dimensioned
    (plans), not to elevations or schedules, which never carry them.

    Args:
        plan: A check plan.

    Returns:
        A scope such as {"sheets_with": ["dimension"]}; empty for every sheet.
    """
    if plan.get("op") == "every_has_link" and plan.get("link") == "dimension_of":
        return {"sheets_with": ["dimension"]}
    return {}


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render(template: str, values: dict[str, Any]) -> str:
    """Fill a finding template; unknown placeholders are left as they are."""
    return template.format_map(_SafeDict({k: v for k, v in values.items()}))
