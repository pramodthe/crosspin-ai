"""The knowledge graph: typed relations between the things a project holds.

Nothing new is stored for the graph. It is read from tables that already
exist, with a few batched queries per step:

    element --scheduled_by / dimension_of / references / supports /
              same_position--> element     (the `link` table)
    element --on_sheet--> sheet            (the element's sheet revision)
    issue   --evidence--> element          (the issue's evidence items)
    issue   --from_rule--> rule            (the rule that raised it)
    rule    --quotes--> document passage   (the company document line it cites)
    lesson  --drawn_from--> issue          (the issues a lesson was drawn from)

`ProjectGraph` walks these relations outward from some start nodes
(`neighbourhood`), up to two hops by default. The search uses it to add
linked chunks to its hits; `element_graph` builds the picture the interface
shows around one element or tag, and adds the company knowledge about it
there (`company_layer`): nodes of kind "company_entity" from the workspace's
company context graph, e.g. W3 --is_a--> "window" --detail_for-- "TD-14".
Company nodes are only added to that picture, never walked by the search.

A rule is the project's own or a company rule of its workspace's library
(no project).

Node ids are the ids of the things themselves: an element id, a sheet
revision id (for a sheet), a finding id (for an issue), a rule id, a lesson
id, and "<document id>#p<page>l<line>" for a passage of a company document.

Limits: a sheet is a dead end (the walk never continues from a sheet to all
of its elements), each node contributes at most `PER_NODE` relations, and
an issue pinned on an older revision is shown on the same element of the
current revision when there is one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlmodel import Session, col, select

from agents.config import agent_colour, agent_name
from company.ingest import find_quote
from index.models import (
    CompanyDocument,
    Element,
    Finding,
    Lesson,
    Link,
    Project,
    Rule,
    RuleList,
    Sheet,
    SheetRevision,
)
from rules.dsl import MARK_PREFIX_KIND

LINK_RELATIONS = ("scheduled_by", "dimension_of", "references", "supports", "same_position")
RELATIONS = (*LINK_RELATIONS, "on_sheet", "evidence", "from_rule", "quotes", "drawn_from")
# The order relations are followed in, strongest first; it decides which path
# is reported when a node can be reached in several ways.
_PRIORITY = {
    "scheduled_by": 0,
    "supports": 1,
    "evidence": 2,
    "dimension_of": 3,
    "references": 4,
    "from_rule": 5,
    "quotes": 6,
    "drawn_from": 7,
    "same_position": 8,
    "on_sheet": 9,
}
MAX_HOPS = 3
MAX_NODES = 80
PER_NODE = 12
_BATCH = 400


@dataclass(frozen=True)
class Node:
    """One thing in the graph.

    Attributes:
        id: The thing's own id (see the module docstring).
        kind: "element", "sheet", "issue", "rule", "document", "lesson" or
            "company_entity".
        label: A short name, e.g. "W3", "A-501", "Issue 10".
        sub_label: What it is, e.g. "window tag on A-101"; None if nothing to add.
        path_label: How a path names it, e.g. "W3 on A-101", "W3 row on A-501".
        project_id: The project it belongs to; None for workspace-level things.
        sheet_revision_id: The sheet revision to open for it, if any.
        bbox_pt: Where it is on that sheet in page points, if known.
        colour: For issues, the author's colour; None otherwise.
        element_type: For elements, the element type, e.g. "schedule_row".
        entity_type: For company entities (kind "company_entity"), the
            entity type, e.g. "element_type", "detail", "issue_pattern".
        status: For company entities, "confirmed" or "proposed".
    """

    id: str
    kind: str
    label: str
    sub_label: str | None = None
    path_label: str = ""
    project_id: str | None = None
    sheet_revision_id: str | None = None
    bbox_pt: list | None = None
    colour: str | None = None
    element_type: str | None = None
    entity_type: str | None = None
    status: str | None = None


@dataclass(frozen=True)
class Edge:
    """One relation, in its true direction (`source` relates to `target`).

    Attributes:
        source: Node id the relation starts at, e.g. the lintel row.
        target: Node id it points to, e.g. the window row it supports.
        relation: One of `RELATIONS`, e.g. "supports".
        basis: For element links, why the link exists, e.g. "named_in_row".
        confidence: For element links, 0 to 1; None otherwise.
    """

    source: str
    target: str
    relation: str
    basis: str | None = None
    confidence: float | None = None

    def other(self, node_id: str) -> str:
        """Return the node at the other end from `node_id`."""
        return self.target if node_id == self.source else self.source


@dataclass
class Reach:
    """A node found by a walk, and how the walk got there.

    Attributes:
        node: The node reached.
        hops: Relations followed from the nearest start node; 0 for a start node.
        path: The relations followed, in order from the start node. Each
            edge keeps its true direction, so an edge may point "backwards"
            along the path. Empty for a start node.
        start: The start node this one was reached from.
    """

    node: Node
    hops: int
    path: list[Edge] = field(default_factory=list)
    start: str = ""


def passage_node_id(document_id: str, page: int, line: int) -> str:
    """Return the node id of a company document passage, e.g. "3f2a...#p1l5"."""
    return f"{document_id}#p{page}l{line}"


def _short(text: str, limit: int = 60) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _batches(ids: list[str]) -> list[list[str]]:
    return [ids[i : i + _BATCH] for i in range(0, len(ids), _BATCH)]


def element_mark(el: Element) -> str | None:
    """Return an element's tag or schedule mark, upper case, e.g. "W3"; None without one."""
    value = el.tag or (el.attributes or {}).get("mark")
    return str(value).strip().upper() if value else None


def element_kind(el: Element) -> str | None:
    """Return what a tag or schedule row is about, e.g. "window"; None when unknown."""
    attrs = el.attributes or {}
    kind = el.tag_kind or attrs.get("schedule_kind") or attrs.get("tag_kind")
    if kind:
        return str(kind).lower()
    mark = element_mark(el) or ""
    return MARK_PREFIX_KIND.get(mark[:1]) if mark else None


def current_revision_ids(session: Session, project_id: str) -> set[str]:
    """Return the ids of a project's current sheet revisions; empty if it has none."""
    return set(
        session.exec(
            select(SheetRevision.id).where(
                SheetRevision.project_id == project_id,
                col(SheetRevision.is_current).is_(True),
            )
        )
    )


def _distance(a: Element, b: Element) -> float:
    if not a.bbox_pt or not b.bbox_pt or len(a.bbox_pt) != 4 or len(b.bbox_pt) != 4:
        return 0.0
    ax, ay = (a.bbox_pt[0] + a.bbox_pt[2]) / 2, (a.bbox_pt[1] + a.bbox_pt[3]) / 2
    bx, by = (b.bbox_pt[0] + b.bbox_pt[2]) / 2, (b.bbox_pt[1] + b.bbox_pt[3]) / 2
    return abs(ax - bx) + abs(ay - by)


def current_twins(
    session: Session,
    project_id: str,
    elements: list[Element],
    current: set[str],
    known: dict[str, Element],
) -> dict[str, str]:
    """Map elements on superseded revisions to the same element on the current one.

    "The same element" is the element with the same fingerprint (type, tag
    and sheet number) on a current revision; when several share it (three W1
    tags on one plan) the nearest on the page is taken.

    Args:
        session: Open database session.
        project_id: The project.
        elements: Elements to map; ones already on a current revision are skipped.
        current: The project's current sheet revision ids.
        known: Element cache, by id; the twins found are added to it.

    Returns:
        Old element id to current element id. An element with no current
        twin (its sheet no longer shows it) is left out.
    """
    old = [e for e in elements if e.sheet_revision_id not in current and e.fingerprint]
    if not old:
        return {}
    by_print: dict[str, list[Element]] = {}
    for batch in _batches(sorted({e.fingerprint for e in old})):
        rows = session.exec(
            select(Element).where(
                Element.project_id == project_id, col(Element.fingerprint).in_(batch)
            )
        )
        for el in rows:
            if el.sheet_revision_id in current:
                by_print.setdefault(el.fingerprint, []).append(known.setdefault(el.id, el))
    out: dict[str, str] = {}
    for el in old:
        candidates = by_print.get(el.fingerprint) or []
        if candidates:
            out[el.id] = min(candidates, key=lambda c: (_distance(c, el), c.id)).id
    return out


def canonical_links(
    session: Session,
    project_id: str,
    element_ids: list[str],
    known: dict[str, Element],
    current: set[str] | None = None,
) -> list[Edge]:
    """Return the links of some elements as they stand on the current sheets.

    Each revision keeps its own links, so after a sheet is revised a tag on
    an unrevised sheet still points at the schedule row of the old revision.
    For an element on a current revision this follows those links to the
    same element on the current revision instead, and also picks up links
    recorded against the element's own older revisions. Links whose other
    end no longer exists on a current sheet are dropped. An element on a
    superseded revision gets its links exactly as recorded.

    Args:
        session: Open database session.
        project_id: The project.
        element_ids: The elements whose links are wanted.
        known: Element cache, by id; every element met is added to it.
        current: The project's current sheet revision ids; read when None.

    Returns:
        One edge per (from, to, kind), each touching at least one of
        `element_ids`. Empty if the elements have no links.
    """
    current = current_revision_ids(session, project_id) if current is None else current
    ordered = [i for i in dict.fromkeys(element_ids) if i]
    _load_into(session, project_id, ordered, known)
    starts = [known[i] for i in ordered if i in known]
    wanted = set(ordered)
    live = {e.id for e in starts if e.sheet_revision_id in current}
    # Older revisions of the live elements: their links count too.
    touch = {e.id for e in starts}
    prints = sorted({e.fingerprint for e in starts if e.id in live and e.fingerprint})
    for batch in _batches(prints):
        rows = session.exec(
            select(Element).where(
                Element.project_id == project_id, col(Element.fingerprint).in_(batch)
            )
        )
        for el in rows:
            known.setdefault(el.id, el)
            if el.sheet_revision_id not in current:
                touch.add(el.id)
    links: dict[str, Link] = {}
    for batch in _batches(sorted(touch)):
        rows = session.exec(
            select(Link).where(
                Link.project_id == project_id,
                col(Link.from_element_id).in_(batch) | col(Link.to_element_id).in_(batch),
            )
        )
        for link in rows:
            links[link.id] = link
    ends = sorted({x for li in links.values() for x in (li.from_element_id, li.to_element_id)})
    _load_into(session, project_id, ends, known)
    twins = current_twins(
        session, project_id, [known[x] for x in ends if x in known], current, known
    )
    edges: dict[tuple[str, str, str], Edge] = {}
    for link in links.values():
        raw = (link.from_element_id, link.to_element_id)
        if raw[0] not in known or raw[1] not in known:
            continue
        if raw[0] in wanted and raw[0] not in live or raw[1] in wanted and raw[1] not in live:
            a, b = raw  # asked about a superseded element: links as recorded
        else:
            a, b = (twins.get(x, x) for x in raw)
            if (
                known[a].sheet_revision_id not in current
                or known[b].sheet_revision_id not in current
            ):
                continue  # the other end is gone from the current sheets
        if a == b or (a not in wanted and b not in wanted):
            continue
        edges.setdefault((a, b, link.kind), Edge(a, b, link.kind, link.basis, link.confidence))
    return list(edges.values())


def _load_into(
    session: Session, project_id: str, ids: list[str], known: dict[str, Element]
) -> None:
    missing = [i for i in dict.fromkeys(ids) if i and i not in known]
    for batch in _batches(missing):
        rows = session.exec(
            select(Element).where(col(Element.id).in_(batch), Element.project_id == project_id)
        )
        for el in rows:
            known[el.id] = el


class ProjectGraph:
    """Reads the typed relations of one project and walks them.

    Create one per request; it caches what it reads. Use `element_node`,
    `issue_node` and friends to turn ids into nodes, and `neighbourhood` to
    walk outward from them.

    Attributes:
        project_id: The project whose elements, links, issues and rules are read.
        nodes: Every node read so far, by id.
    """

    def __init__(self, session: Session, project_id: str):
        self.session = session
        self.project_id = project_id
        self.nodes: dict[str, Node] = {}
        self._elements: dict[str, Element] = {}
        self._sheets: dict[str, tuple[str, str, str | None, bool]] = {}
        self._findings: dict[str, Finding] | None = None
        self._evidence: dict[str, list[str]] = {}  # element id -> finding ids
        self._finding_elements: dict[str, list[str]] = {}  # finding id -> element ids
        self._lessons: list[Lesson] | None = None
        self._passages: dict[str, str | None] = {}  # rule id -> passage node id
        self._rules: dict[str, Rule | None] = {}
        self._current: set[str] | None = None
        self._workspace_id: str | None = None  # "" once read for a project in no workspace

    # --- loading -----------------------------------------------------------

    def _load_elements(self, ids: list[str]) -> None:
        _load_into(self.session, self.project_id, ids, self._elements)
        self._load_sheets([e.sheet_revision_id for e in self._elements.values()])

    def current_revisions(self) -> set[str]:
        """Return the ids of the project's current sheet revisions."""
        if self._current is None:
            self._current = current_revision_ids(self.session, self.project_id)
        return self._current

    def _load_sheets(self, revision_ids: list[str]) -> None:
        missing = [r for r in dict.fromkeys(revision_ids) if r and r not in self._sheets]
        for batch in _batches(missing):
            rows = self.session.exec(
                select(SheetRevision, Sheet)
                .join(Sheet, col(Sheet.id) == col(SheetRevision.sheet_id))
                .where(col(SheetRevision.id).in_(batch))
            )
            for rev, sheet in rows:
                self._sheets[rev.id] = (
                    sheet.sheet_number,
                    sheet.title or "",
                    rev.revision,
                    bool(rev.is_current),
                )

    def sheet_number(self, revision_id: str | None) -> str:
        """Return the sheet number of a sheet revision, e.g. "A-101"; "" if unknown."""
        if not revision_id:
            return ""
        self._load_sheets([revision_id])
        info = self._sheets.get(revision_id)
        return info[0] if info else ""

    def _load_findings(self) -> dict[str, Finding]:
        if self._findings is not None:
            return self._findings
        rows = list(self.session.exec(select(Finding).where(Finding.project_id == self.project_id)))
        self._findings = {f.id: f for f in rows}
        wanted = [
            e.get("element_id") for f in rows for e in f.evidence or [] if e.get("element_id")
        ]
        self._load_elements(wanted)
        twins = self._current_twins(wanted)
        for f in rows:
            ids: list[str] = []
            for item in f.evidence or []:
                element_id = twins.get(item.get("element_id") or "", item.get("element_id"))
                if element_id and element_id in self._elements and element_id not in ids:
                    ids.append(element_id)
                    self._evidence.setdefault(element_id, []).append(f.id)
            self._finding_elements[f.id] = ids
        return self._findings

    def _current_twins(self, element_ids: list[str]) -> dict[str, str]:
        # An issue raised on revision A still concerns the same element after
        # revision B replaced the sheet.
        elements = [self._elements[i] for i in dict.fromkeys(element_ids) if i in self._elements]
        twins = current_twins(
            self.session, self.project_id, elements, self.current_revisions(), self._elements
        )
        self._load_sheets([self._elements[t].sheet_revision_id for t in twins.values()])
        return twins

    def _load_lessons(self) -> list[Lesson]:
        if self._lessons is None:
            project = self.session.get(Project, self.project_id)
            workspace_id = project.workspace_id if project else None
            query = select(Lesson).where(Lesson.status != "archived")
            if workspace_id:
                query = query.where(
                    (Lesson.workspace_id == workspace_id) | (Lesson.project_id == self.project_id)
                )
            else:
                query = query.where(Lesson.project_id == self.project_id)
            self._lessons = list(self.session.exec(query))
        return self._lessons

    def _workspace(self) -> str | None:
        if self._workspace_id is None:
            project = self.session.get(Project, self.project_id)
            self._workspace_id = (project.workspace_id if project else None) or ""
        return self._workspace_id or None

    def _rule_is_ours(self, rule: Rule | None) -> bool:
        # The project's own rule, or a company rule of its workspace's library.
        if rule is None:
            return False
        if rule.project_id == self.project_id:
            return True
        return (
            rule.project_id is None
            and bool(self._workspace())
            and (rule.workspace_id == self._workspace())
        )

    def _rule(self, rule_id: str | None) -> Rule | None:
        if not rule_id:
            return None
        if rule_id not in self._rules:
            rule = self.session.get(Rule, rule_id)
            self._rules[rule_id] = rule if self._rule_is_ours(rule) else None
        return self._rules[rule_id]

    # --- nodes -------------------------------------------------------------

    def element_node(self, element_id: str) -> Node | None:
        """Return the node of an element of this project; None if there is none."""
        if element_id in self.nodes:
            return self.nodes[element_id]
        self._load_elements([element_id])
        el = self._elements.get(element_id)
        if el is None:
            return None
        sheet = self.sheet_number(el.sheet_revision_id)
        where = f" on {sheet}" if sheet else ""
        mark = element_mark(el)
        kind = element_kind(el)
        attrs = el.attributes or {}
        if el.type == "tag":
            label, sub, path = mark or "tag", f"{kind or 'element'} tag{where}", f"{mark}{where}"
        elif el.type == "schedule_row":
            label = mark or "row"
            sub = f"{kind + ' ' if kind else ''}schedule row{where}"
            path = f"{mark or 'row'} row{where}"
        elif el.type == "dimension":
            value = attrs.get("value_mm") or el.text or "dimension"
            label, sub, path = str(value), f"dimension{where}", f"{value} dimension{where}"
        elif el.type == "reference":
            label = el.text or str(attrs.get("target_sheet") or "reference")
            sub, path = f"reference{where}", f"reference {label}{where}"
        elif el.type == "note":
            heading = str(attrs.get("heading") or "").strip() or _short(el.text or "Notes", 30)
            label = heading.capitalize()
            sub, path = f"notes{where}", f"{label}{where}"
        elif el.type == "title_field":
            label = f"{sheet} title block" if sheet else "Title block"
            sub, path = "title block", label
        elif el.type == "schedule":
            label = str(attrs.get("name") or el.text or "Schedule").capitalize()
            sub, path = f"schedule{where}", f"{label}{where}"
        else:
            label = mark or el.type.replace("_", " ")
            sub = f"{el.type.replace('_', ' ')}{where}"
            path = f"{label}{where}"
        node = Node(
            id=el.id,
            kind="element",
            label=label,
            sub_label=sub,
            path_label=path,
            project_id=el.project_id,
            sheet_revision_id=el.sheet_revision_id,
            bbox_pt=list(el.bbox_pt) if el.bbox_pt else None,
            element_type=el.type,
        )
        self.nodes[node.id] = node
        return node

    def sheet_node(self, revision_id: str) -> Node | None:
        """Return the node of a sheet (by sheet revision id); None if it has no sheet."""
        if revision_id in self.nodes:
            return self.nodes[revision_id]
        self._load_sheets([revision_id])
        info = self._sheets.get(revision_id)
        if info is None:
            return None
        number, title, revision, _current = info
        sub = ", ".join(p for p in (title, f"rev {revision}" if revision else "") if p) or None
        node = Node(
            id=revision_id,
            kind="sheet",
            label=number,
            sub_label=sub,
            path_label=number,
            project_id=self.project_id,
            sheet_revision_id=revision_id,
        )
        self.nodes[node.id] = node
        return node

    def issue_node(self, finding_id: str) -> Node | None:
        """Return the node of an issue of this project; None if there is none."""
        if finding_id in self.nodes:
            return self.nodes[finding_id]
        finding = self._load_findings().get(finding_id)
        if finding is None:
            return None
        first = (finding.evidence or [{}])[0]
        number = f"Issue {finding.number}" if finding.number else "Issue"
        node = Node(
            id=finding.id,
            kind="issue",
            label=number,
            sub_label=_short(f"{finding.title} ({finding.status})", 90),
            path_label=number,
            project_id=finding.project_id,
            sheet_revision_id=first.get("sheet_revision_id"),
            bbox_pt=list(first["bbox_pt"]) if first.get("bbox_pt") else None,
            colour=agent_colour(finding.author_kind, finding.author_id),
        )
        self.nodes[node.id] = node
        return node

    def rule_node(self, rule_id: str) -> Node | None:
        """Return the node of a stored rule of this project; None if there is none."""
        if rule_id in self.nodes:
            return self.nodes[rule_id]
        rule = self._rule(rule_id)
        if rule is None:
            return None
        rule_list = self.session.get(RuleList, rule.rule_list_id)
        node = Node(
            id=rule.id,
            kind="rule",
            label=_short(rule.text, 70),
            sub_label=rule_list.name if rule_list else rule.key,
            path_label=f"rule “{_short(rule.text, 60)}”",
            project_id=rule.project_id,
        )
        self.nodes[node.id] = node
        return node

    def passage_node(self, document_id: str, page: int, line: int) -> Node | None:
        """Return the node of one company document passage; None for an unknown document."""
        node_id = passage_node_id(document_id, page, line)
        if node_id in self.nodes:
            return self.nodes[node_id]
        doc = self.session.get(CompanyDocument, document_id)
        if doc is None:
            return None
        many_pages = len(doc.text_pages or []) > 1
        where = f"page {page}, line {line}" if many_pages else f"line {line}"
        node = Node(
            id=node_id,
            kind="document",
            label=doc.file_name,
            sub_label=where,
            path_label=f"{doc.file_name}, {where}",
            project_id=doc.project_id,
        )
        self.nodes[node.id] = node
        return node

    def lesson_node(self, lesson_id: str) -> Node | None:
        """Return the node of a lesson this project can see; None if there is none."""
        if lesson_id in self.nodes:
            return self.nodes[lesson_id]
        lesson = next((x for x in self._load_lessons() if x.id == lesson_id), None)
        if lesson is None:
            return None
        node = Node(
            id=lesson.id,
            kind="lesson",
            label=_short(lesson.title, 70),
            sub_label=f"lesson ({lesson.status})",
            path_label=f"lesson “{_short(lesson.title, 60)}”",
            project_id=lesson.project_id,
        )
        self.nodes[node.id] = node
        return node

    def author_of(self, finding_id: str) -> str:
        """Return the display name of an issue's author, e.g. "Architecture agent"."""
        finding = self._load_findings().get(finding_id)
        return agent_name(finding.author_kind, finding.author_id) if finding else ""

    # --- relations ---------------------------------------------------------

    def _rule_passage(self, rule: Rule) -> Node | None:
        if rule.id not in self._passages:
            node = None
            if rule.source_document_id and rule.source_quote:
                doc = self.session.get(CompanyDocument, rule.source_document_id)
                where = find_quote(doc.text_pages or [], rule.source_quote) if doc else None
                if where is not None:
                    node = self.passage_node(rule.source_document_id, where.page, where.line)
            self._passages[rule.id] = node.id if node else None
        node_id = self._passages[rule.id]
        return self.nodes.get(node_id) if node_id else None

    def _element_edges(self, ids: list[str]) -> dict[str, list[Edge]]:
        out: dict[str, list[Edge]] = {i: [] for i in ids}
        if not ids:
            return out
        links = canonical_links(
            self.session, self.project_id, ids, self._elements, self.current_revisions()
        )
        self._load_sheets([e.sheet_revision_id for e in self._elements.values()])
        for edge in links:
            for end in (edge.source, edge.target):
                if end in out:
                    out[end].append(edge)
        self._load_findings()
        for element_id in ids:
            for finding_id in self._evidence.get(element_id, []):
                out[element_id].append(Edge(finding_id, element_id, "evidence"))
            el = self._elements.get(element_id)
            if el is not None and el.sheet_revision_id in self._sheets:
                out[element_id].append(Edge(element_id, el.sheet_revision_id, "on_sheet"))
        return out

    def _issue_edges(self, finding_id: str) -> list[Edge]:
        finding = self._load_findings().get(finding_id)
        if finding is None:
            return []
        edges = [
            Edge(finding_id, e, "evidence") for e in self._finding_elements.get(finding_id, [])
        ]
        if self._rule(finding.rule_id) is not None:
            edges.append(Edge(finding_id, finding.rule_id, "from_rule"))  # type: ignore[arg-type]
        for lesson in self._load_lessons():
            if finding_id in (lesson.finding_ids or []):
                edges.append(Edge(lesson.id, finding_id, "drawn_from"))
        return edges

    def _rule_edges(self, rule_id: str) -> list[Edge]:
        rule = self._rule(rule_id)
        if rule is None:
            return []
        edges = []
        passage = self._rule_passage(rule)
        if passage is not None:
            edges.append(Edge(rule_id, passage.id, "quotes"))
        for finding in self._load_findings().values():
            if finding.rule_id == rule_id:
                edges.append(Edge(finding.id, rule_id, "from_rule"))
        return edges

    def _passage_edges(self, node_id: str) -> list[Edge]:
        document_id = node_id.split("#", 1)[0]
        edges = []
        rules = self.session.exec(select(Rule).where(Rule.source_document_id == document_id))
        for rule in rules:
            if not self._rule_is_ours(rule):
                continue
            self._rules[rule.id] = rule
            passage = self._rule_passage(rule)
            if passage is not None and passage.id == node_id:
                edges.append(Edge(rule.id, node_id, "quotes"))
        return edges

    def _lesson_edges(self, lesson_id: str) -> list[Edge]:
        lesson = next((x for x in self._load_lessons() if x.id == lesson_id), None)
        if lesson is None:
            return []
        known = self._load_findings()
        return [Edge(lesson_id, f, "drawn_from") for f in lesson.finding_ids or [] if f in known]

    def edges_of(self, node_ids: list[str]) -> dict[str, list[Edge]]:
        """Return the relations touching each node, strongest first.

        Args:
            node_ids: Nodes already known to this graph (made with one of
                the `*_node` methods).

        Returns:
            Node id to its relations in both directions, at most `PER_NODE`
            each. A sheet has none (it is a dead end); an unknown id has none.
        """
        out: dict[str, list[Edge]] = {i: [] for i in node_ids}
        elements = [i for i in node_ids if i in self.nodes and self.nodes[i].kind == "element"]
        out.update(self._element_edges(elements))
        for node_id in node_ids:
            node = self.nodes.get(node_id)
            if node is None:
                continue
            if node.kind == "issue":
                out[node_id] = self._issue_edges(node_id)
            elif node.kind == "rule":
                out[node_id] = self._rule_edges(node_id)
            elif node.kind == "document":
                out[node_id] = self._passage_edges(node_id)
            elif node.kind == "lesson":
                out[node_id] = self._lesson_edges(node_id)
        for node_id, edges in out.items():
            edges.sort(key=lambda e: (_PRIORITY.get(e.relation, 99), -(e.confidence or 1.0)))
            out[node_id] = edges[:PER_NODE]
        return out

    def node_for_edge_end(self, edge: Edge, node_id: str) -> Node | None:
        """Return (creating if needed) the node at one end of an edge."""
        if node_id in self.nodes:
            return self.nodes[node_id]
        if edge.relation in LINK_RELATIONS:
            return self.element_node(node_id)
        if edge.relation == "on_sheet":
            return (
                self.element_node(node_id) if node_id == edge.source else self.sheet_node(node_id)
            )
        if edge.relation == "evidence":
            return (
                self.issue_node(node_id) if node_id == edge.source else self.element_node(node_id)
            )
        if edge.relation == "from_rule":
            return self.issue_node(node_id) if node_id == edge.source else self.rule_node(node_id)
        if edge.relation == "quotes":
            return self.rule_node(node_id) if node_id == edge.source else self.nodes.get(node_id)
        if edge.relation == "drawn_from":
            return self.lesson_node(node_id) if node_id == edge.source else self.issue_node(node_id)
        return None

    def neighbourhood(
        self, start_ids: list[str], hops: int = 2, max_nodes: int = MAX_NODES
    ) -> tuple[dict[str, Reach], list[Edge]]:
        """Walk outward from some nodes and return what is within reach.

        Args:
            start_ids: Nodes to start from (made with the `*_node` methods);
                unknown ids are ignored.
            hops: How many relations to follow, 1 to 3; 2 by default.
            max_nodes: Stop adding nodes after this many, e.g. 80.

        Returns:
            (reached, edges): every node reached, by id, with its hop count
            and the path that led to it (start nodes have 0 hops and an empty
            path), in the order found; and every relation between two
            reached nodes, each once. Both empty if no start node is known.
        """
        hops = max(1, min(int(hops), MAX_HOPS))
        reached: dict[str, Reach] = {}
        for node_id in start_ids:
            node = self.nodes.get(node_id)
            if node is not None and node_id not in reached:
                reached[node_id] = Reach(node, 0, [], node_id)
        edges: dict[tuple[str, str, str], Edge] = {}
        frontier = list(reached)
        for hop in range(1, hops + 1):
            found: list[str] = []
            per_node = self.edges_of(frontier)
            for node_id in frontier:
                for edge in per_node.get(node_id, []):
                    other_id = edge.other(node_id)
                    other = self.node_for_edge_end(edge, other_id)
                    if other is None:
                        continue
                    if other_id not in reached:
                        if len(reached) >= max_nodes:
                            continue
                        here = reached[node_id]
                        reached[other_id] = Reach(other, hop, [*here.path, edge], here.start)
                        if other.kind != "sheet":  # a sheet is never walked from
                            found.append(other_id)
                    edges[(edge.source, edge.target, edge.relation)] = edge
            frontier = found
            if not frontier:
                break
        # Relations between nodes found on the last hop (or both already
        # reached) are part of the picture even though no path used them.
        last = self.edges_of([i for i in frontier if i in reached]) if frontier else {}
        for found_edges in last.values():
            for edge in found_edges:
                if edge.source in reached and edge.target in reached:
                    edges[(edge.source, edge.target, edge.relation)] = edge
        return reached, list(edges.values())

    def path_steps(self, path: list[Edge]) -> list[dict]:
        """Return a path as `KnowledgePathStep` dicts, one per relation.

        Each step keeps the relation's true direction: `from_label` is the
        thing the relation starts at ("L3 row on S-501" supports ...), even
        when the path was walked the other way.

        Args:
            path: The edges of a `Reach`.

        Returns:
            [{"from_label", "relation", "to_label"}, ...]. Empty for an empty path.
        """
        steps = []
        for edge in path:
            source, target = self.nodes.get(edge.source), self.nodes.get(edge.target)
            steps.append(
                {
                    "from_label": source.path_label if source else "",
                    "relation": edge.relation,
                    "to_label": target.path_label if target else "",
                }
            )
        return steps


def path_text(path: list[dict]) -> str:
    """Return a graph path as one line for a reply or a tool result.

    Steps keep each relation's true direction, so a step walked backwards
    is written with the arrows reversed.

    Args:
        path: `KnowledgePathStep` dicts in the order walked, e.g. from
            `ProjectGraph.path_steps`.

    Returns:
        e.g. "W3 on A-101 → scheduled by → W3 row on A-501 ← supports ← L3
        row on S-501". Empty for an empty path.
    """
    if not path:
        return ""
    first = path[0]
    here = first["from_label"]
    if len(path) > 1 and here in (path[1]["from_label"], path[1]["to_label"]):
        here = first["to_label"]  # the walk entered the first relation at its far end
    line = here
    for step in path:
        relation = step["relation"].replace("_", " ")
        if step["from_label"] == here:
            here = step["to_label"]
            line += f" → {relation} → {here}"
        else:
            here = step["from_label"]
            line += f" ← {relation} ← {here}"
    return line


def node_out(node: Node) -> dict:
    """Return a node in the REST shape `KnowledgeGraphNode`.

    A company entity node (kind "company_entity") also has `entity_type`
    and `status` ("confirmed" or "proposed").
    """
    out = {
        "id": node.id,
        "kind": node.kind,
        "label": node.label,
        "sub_label": node.sub_label,
        "project_id": node.project_id,
        "sheet_revision_id": node.sheet_revision_id,
        "bbox_pt": node.bbox_pt,
        "colour": node.colour,
    }
    if node.kind == "company_entity":
        out["entity_type"] = node.entity_type
        out["status"] = node.status
    return out


def edge_out(edge: Edge) -> dict:
    """Return an edge in the REST shape `KnowledgeGraphEdge`."""
    return {
        "from": edge.source,
        "to": edge.target,
        "relation": edge.relation,
        "basis": edge.basis,
        "confidence": edge.confidence,
    }


def graph_out(nodes: list[Node], edges: list[Edge], center: str | None = None) -> dict:
    """Return nodes and edges in the REST shape `KnowledgeGraph`.

    Args:
        nodes: The nodes, in display order; repeats are dropped.
        edges: The relations; one whose end is not among the nodes is dropped.
        center: The node the graph was built around, if one.

    Returns:
        {"center", "nodes", "edges"}; empty lists when there are no nodes.
    """
    unique = list({n.id: n for n in nodes}.values())
    ids = {n.id for n in unique}
    kept = {
        (e.source, e.target, e.relation): e for e in edges if e.source in ids and e.target in ids
    }
    return {
        "center": center if center in ids else None,
        "nodes": [node_out(n) for n in unique],
        "edges": [edge_out(e) for e in kept.values()],
    }


def current_elements_for_tag(session: Session, project_id: str, tag: str) -> list[Element]:
    """Find the drawn tags and schedule rows with a mark on the current sheets.

    Marks printed inside a schedule table are left out (the row stands for
    them).

    Args:
        session: Open database session.
        project_id: The project.
        tag: The mark, e.g. "W3"; case does not matter.

    Returns:
        Tags first (by sheet number), then schedule rows. Empty if no
        current sheet has the mark.
    """
    mark = tag.strip().upper()
    if not mark:
        return []
    rows = session.exec(
        select(Element, Sheet.sheet_number)
        .join(SheetRevision, col(SheetRevision.id) == col(Element.sheet_revision_id))
        .join(Sheet, col(Sheet.id) == col(SheetRevision.sheet_id))
        .where(
            Element.project_id == project_id,
            col(Element.type).in_(["tag", "schedule_row"]),
            col(SheetRevision.is_current).is_(True),
            SheetRevision.status == "ready",
        )
    ).all()
    found = [(el, number) for el, number in rows if element_mark(el) == mark]
    tags = [(el, number) for el, number in found if el.type == "tag"]
    if tags:
        boxes = _schedule_boxes(session, sorted({el.sheet_revision_id for el, _ in tags}))
        tags = [
            (el, number)
            for el, number in tags
            if not in_schedule(el, boxes.get(el.sheet_revision_id, []))
        ]
    table_rows = [(el, number) for el, number in found if el.type == "schedule_row"]
    ordered = sorted(tags, key=lambda x: (x[1], x[0].id)) + sorted(
        table_rows, key=lambda x: (x[1], x[0].id)
    )
    return [el for el, _ in ordered]


def _schedule_boxes(session: Session, revision_ids: list[str]) -> dict[str, list[list]]:
    boxes: dict[str, list[list]] = {}
    for batch in _batches(revision_ids):
        rows = session.exec(
            select(Element.sheet_revision_id, Element.bbox_pt).where(
                col(Element.sheet_revision_id).in_(batch),
                col(Element.type).in_(["schedule", "schedule_row"]),
            )
        ).all()
        for revision_id, box in rows:
            if box and len(box) == 4:
                boxes.setdefault(revision_id, []).append(list(box))
    return boxes


def in_schedule(el: Element, schedule_boxes: list[list], pad: float = 1.0) -> bool:
    """Return whether an element's centre lies inside one of a sheet's schedule boxes."""
    box = el.bbox_pt or []
    if len(box) != 4:
        return False
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return any(
        b[0] - pad <= x <= b[2] + pad and b[1] - pad <= y <= b[3] + pad for b in schedule_boxes
    )


def walk_from(
    session: Session,
    project_id: str,
    element_id: str | None = None,
    tag: str | None = None,
    hops: int = 2,
) -> tuple[ProjectGraph, list[str], dict[str, Reach], list[Edge]]:
    """Walk the graph outward from one element, or from every element with a tag.

    Args:
        session: Open database session.
        project_id: The project.
        element_id: The element to start from; wins over `tag` when both are given.
        tag: A mark such as "W3": the walk starts from its tags and schedule
            rows on the current sheets.
        hops: How many relations to follow, 1 to 3, e.g. 2.

    Returns:
        (graph, starts, reached, edges): the graph that was read, the start
        node ids (tags first), every node reached with its path, and the
        relations between them. `starts` and the rest are empty when the tag
        is on no current sheet.

    Raises:
        LookupError: If `element_id` is not an element of this project.
        ValueError: If neither `element_id` nor `tag` is given.
    """
    graph = ProjectGraph(session, project_id)
    if element_id:
        if graph.element_node(element_id) is None:
            raise LookupError("Element not found in this project.")
        starts = [element_id]
    elif tag and tag.strip():
        starts = [el.id for el in current_elements_for_tag(session, project_id, tag)]
        for start in starts:
            graph.element_node(start)
    else:
        raise ValueError("Give an element_id or a tag.")
    if not starts:
        return graph, [], {}, []
    reached, edges = graph.neighbourhood(starts, hops=hops)
    return graph, starts, reached, edges


def element_graph(
    session: Session,
    project_id: str,
    element_id: str | None = None,
    tag: str | None = None,
    hops: int = 2,
    company: bool = True,
) -> dict:
    """Build the graph around one element, or around every element with a tag.

    Args:
        session: Open database session.
        project_id: The project.
        element_id: The element to centre on; wins over `tag` when both are given.
        tag: A mark such as "W3": the graph starts from its tags and
            schedule rows on the current sheets.
        hops: How many relations to follow, 1 to 3, e.g. 2.
        company: Also show the company knowledge about the start elements
            and their schedule rows (see `company_layer`).

    Returns:
        A `KnowledgeGraph` dict: `center` is the element (or the first tag
        found), then nodes and edges within reach, then any company entity
        nodes. Empty (no center, no nodes) when the tag is on no current sheet.

    Raises:
        LookupError: If `element_id` is not an element of this project.
        ValueError: If neither `element_id` nor `tag` is given.
    """
    graph, starts, reached, edges = walk_from(session, project_id, element_id, tag, hops)
    if not starts:
        return graph_out([], [])
    nodes = [r.node for r in reached.values()]
    if company:
        more_nodes, more_edges = company_layer(session, graph, reached)
        nodes, edges = nodes + more_nodes, edges + more_edges
    return graph_out(nodes, edges, center=starts[0])


# Words for an entity type under a company node's label.
_ENTITY_WORDS = {
    "element_type": "element type",
    "issue_pattern": "past issue",
    "detail": "typical detail",
}


def company_layer(
    session: Session, graph: ProjectGraph, reached: dict[str, Reach], limit: int = 12
) -> tuple[list[Node], list[Edge]]:
    """Return company knowledge nodes for the tags and schedule rows near the start.

    A tag or schedule row at most one step from the start is linked ("is_a")
    to the company's element type entity of its kind (W3 is a "window");
    that entity's relations bring the typical details, requirements and past
    issue patterns about it. Nodes have kind "company_entity"; an "is_a"
    edge has basis "element_kind", a company relation's edge has its status
    ("confirmed" or "proposed") as basis and its confidence.

    Args:
        session: Open database session.
        graph: The graph that was walked (for its elements).
        reached: The walk's nodes.
        limit: The most company nodes to add, e.g. 12.

    Returns:
        (nodes, edges). Both empty when the project uses no company
        knowledge about these elements, or the project is in no workspace.
    """
    from knowledge.company_context import element_company_links

    kinds: dict[str, set[str]] = {}
    for node_id, r in reached.items():
        if r.hops > 1 or r.node.kind != "element":
            continue
        el = graph._elements.get(node_id)  # noqa: SLF001 - the graph's own cache
        if el is None or el.type not in ("tag", "schedule_row"):
            continue
        kind = element_kind(el)
        if kind:
            kinds[node_id] = {kind}
    if not kinds:
        return [], []
    entities, links = element_company_links(session, graph.project_id, kinds, limit)
    nodes = []
    for e in entities:
        what = _ENTITY_WORDS.get(e.type, e.type.replace("_", " "))
        nodes.append(
            Node(
                id=e.id,
                kind="company_entity",
                label=_short(e.name, 70),
                sub_label=f"{what} in your company knowledge",
                path_label=f"{what} “{_short(e.name, 60)}”",
                entity_type=e.type,
                status=e.status,
            )
        )
    edges = [
        Edge(source, target, relation, basis=basis, confidence=confidence)
        for source, target, relation, basis, confidence in links
    ]
    return nodes, edges
