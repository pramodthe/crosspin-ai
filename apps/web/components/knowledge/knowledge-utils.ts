/**
 * Pure helpers for the knowledge screens: how a hit was found, in plain
 * words; the path of a graph hit written out; which words of a snippet to
 * mark; where a hit or a graph node leads when it is clicked.
 */
import type { BBox, KnowledgeGraph, KnowledgeGraphNode, KnowledgeHit, KnowledgePathStep, KnowledgeSourceKind } from "@/lib/api/types";
import { roleLabel } from "../company/review-comments";

/** How a hit was found, in the words shown to people. */
export const VIA_LABEL: Record<KnowledgeHit["via"], string> = {
  semantic: "Matched by meaning",
  keyword: "Matched by words",
  hybrid: "Matched by meaning and words",
  graph: "Found by following links",
};

/** A longer line for the tooltip on the "via" label. */
export const VIA_DETAIL: Record<KnowledgeHit["via"], string> = {
  semantic: "Its meaning is close to your question, even where the words differ.",
  keyword: "It contains words from your question, such as a tag or a sheet number.",
  hybrid: "It is close in meaning and also contains words from your question.",
  graph: "It is linked to one of the other results. The path shows how.",
};

export const SOURCE_LABEL: Record<KnowledgeSourceKind, string> = {
  element: "Drawing",
  company_document: "Company document",
  issue: "Issue",
  lesson: "Lesson",
  company_entity: "Company knowledge",
  review_comment: "Past review comment",
};

export const NODE_KIND_LABEL: Record<KnowledgeGraphNode["kind"], string> = {
  element: "Drawing element",
  sheet: "Sheet",
  issue: "Issue",
  rule: "Rule",
  document: "Document",
  lesson: "Lesson",
  company_entity: "Company knowledge",
};

const RELATION_WORDS: Record<string, string> = {
  is_a: "is a",
  scheduled_by: "scheduled by",
  dimension_of: "dimension of",
  references: "references",
  supports: "supports",
  same_position: "same position as",
  on_sheet: "on sheet",
  evidence: "points at",
  from_rule: "raised by rule",
  quotes: "quotes",
  drawn_from: "drawn from",
};

/** Write a relation for people, e.g. "scheduled_by" becomes "scheduled by". Unknown relations lose their underscores. */
export function relationLabel(relation: string): string {
  return RELATION_WORDS[relation] ?? (relation || "linked to").replace(/_/g, " ");
}

// ---------------------------------------------------------------------------
// Paths
// ---------------------------------------------------------------------------

export type PathPart =
  | { kind: "node"; label: string }
  /** `forward` is true when the relation runs from the node before it to the node after it. */
  | { kind: "relation"; label: string; forward: boolean }
  /** The next step does not continue from the last node: a new chain starts. */
  | { kind: "break" };

/**
 * Turn a graph hit's path into a chain of nodes and relations.
 *
 * Steps that continue from the previous node extend the chain. A step whose
 * `to_label` is the previous node is walked backwards and marked so. A step
 * that shares no node with the one before starts a new chain after a break.
 *
 * Args:
 *     path: `KnowledgeHit.path`, in the order the search followed it.
 *
 * Returns:
 *     Parts alternating node, relation, node, e.g. for W3's tag to its
 *     schedule row to the lintel row that supports it: W3 on A-101, scheduled
 *     by (forward), W3 row on A-501, supports (backward), L3 row on S-501.
 *     Empty for an empty path.
 */
export function pathParts(path: KnowledgePathStep[]): PathPart[] {
  const parts: PathPart[] = [];
  let last: string | null = null;
  for (const step of path ?? []) {
    if (!step || !step.from_label || !step.to_label) continue;
    const relation = relationLabel(step.relation);
    if (last !== null && step.from_label === last) {
      parts.push({ kind: "relation", label: relation, forward: true }, { kind: "node", label: step.to_label });
      last = step.to_label;
    } else if (last !== null && step.to_label === last) {
      parts.push({ kind: "relation", label: relation, forward: false }, { kind: "node", label: step.from_label });
      last = step.from_label;
    } else {
      if (last !== null) parts.push({ kind: "break" });
      parts.push({ kind: "node", label: step.from_label }, { kind: "relation", label: relation, forward: true }, { kind: "node", label: step.to_label });
      last = step.to_label;
    }
  }
  return parts;
}

/**
 * Write a graph hit's path as one line of text (for screen readers and copy).
 *
 * Returns:
 *     E.g. "W3 on A-101 → scheduled by → W3 row on A-501 ← supports ← L3 row
 *     on S-501": arrows point the way each relation runs. Chains that do not
 *     join are separated by "; ". Empty for an empty path.
 */
export function pathText(path: KnowledgePathStep[]): string {
  return pathParts(path)
    .map((p) => (p.kind === "node" ? p.label : p.kind === "relation" ? (p.forward ? `→ ${p.label} →` : `← ${p.label} ←`) : ";"))
    .join(" ")
    .replace(/ ;/g, ";");
}

// ---------------------------------------------------------------------------
// Snippets
// ---------------------------------------------------------------------------

const STOP_WORDS = new Set(
  "a an and are as at be been before by did do does for from had has have how i in is it its of on or our over say says seen that the their there this to under was we were what when where which who why with you your about any all can".split(" "),
);

/**
 * Pick the words of a question worth marking in a snippet.
 *
 * Returns:
 *     Lower-case terms without common words, e.g. "what does the checklist
 *     say about dates" gives ["checklist", "dates"]; "lintel over W3" gives
 *     ["lintel", "w3"]. Single letters are dropped.
 */
export function queryTerms(query: string): string[] {
  const out: string[] = [];
  for (const raw of (query ?? "").toLowerCase().match(/[a-z0-9][a-z0-9-]*/g) ?? []) {
    if (raw.length < 2 || STOP_WORDS.has(raw) || out.includes(raw)) continue;
    out.push(raw);
  }
  return out;
}

function termPattern(term: string): string {
  const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // A tag or sheet number (it has a digit) must match whole: W3 is not W30.
  if (/\d/.test(term)) return `${escaped}(?![a-z0-9])`;
  // A plain word also matches its other endings: "dates" marks "date" and "dated".
  const stem = term.length > 4 && term.endsWith("s") ? escaped.slice(0, -1) : escaped;
  return `${stem}[a-z]*`;
}

export interface MarkedText {
  text: string;
  match: boolean;
}

/**
 * Split a snippet into pieces, flagging the ones that match the question.
 *
 * Args:
 *     text: The snippet, e.g. "Every sheet shall show the drawing date."
 *     query: What was asked, e.g. "what does the checklist say about dates".
 *
 * Returns:
 *     The pieces in order; joined, they give `text` back unchanged. One
 *     unmatched piece when nothing matches or the question has no useful words.
 */
export function markTerms(text: string, query: string): MarkedText[] {
  const terms = queryTerms(query);
  if (!text) return [];
  if (!terms.length) return [{ text, match: false }];
  const re = new RegExp(`(?<![a-z0-9])(?:${terms.map(termPattern).join("|")})`, "gi");
  const out: MarkedText[] = [];
  let at = 0;
  for (const m of text.matchAll(re)) {
    const start = m.index ?? 0;
    if (!m[0]) continue;
    if (start > at) out.push({ text: text.slice(at, start), match: false });
    out.push({ text: m[0], match: true });
    at = start + m[0].length;
  }
  if (at < text.length) out.push({ text: text.slice(at), match: false });
  return out;
}

// ---------------------------------------------------------------------------
// Where a hit is, and where it leads
// ---------------------------------------------------------------------------

/**
 * Say where a hit comes from, for the line under its title.
 *
 * Args:
 *     hit: The hit.
 *     showProject: False inside one project, where naming it on every row is noise.
 *
 * Returns:
 *     The parts to join, e.g. ["12 Example Street", "A-501"], or for a
 *     document passage ["12 Example Street", "page 1, line 3"]. Empty when
 *     nothing is known.
 */
export function hitWhere(hit: KnowledgeHit, showProject = true): string[] {
  const out: string[] = [];
  if (showProject && hit.project_name) out.push(hit.project_name);
  if (hit.sheet_number) out.push(hit.sheet_number);
  const meta = hit.meta ?? {};
  if (hit.source_kind === "review_comment") {
    // Who wrote it and on which past job; the title already names the role and sheet (`hitTitle`).
    const m = meta as Record<string, string | null | undefined>;
    const name = m.reviewer?.trim() || null;
    const project = m.project_name?.trim() || null;
    return [name, project ? `review of ${project}` : null].filter((x): x is string => !!x);
  }
  if (hit.source_kind === "company_document" || hit.source_kind === "company_entity") {
    // A passage's title already names its file; an index entry's does not.
    if (hit.source_kind === "company_entity" && typeof meta.file_name === "string" && meta.file_name) out.push(meta.file_name);
    const place = [typeof meta.page === "number" ? `page ${meta.page}` : null, typeof meta.line === "number" ? `line ${meta.line}` : null].filter(Boolean).join(", ");
    if (place) out.push(place);
  }
  if (hit.source_kind === "issue" && typeof meta.status === "string") out.push(meta.status);
  return out;
}

/**
 * The title a hit shows.
 *
 * Returns:
 *     The API's title, except for a past review comment, which is named by
 *     who raised it and where, e.g. "Certifier comment on A-501" ("Engineer
 *     comment" when the sheet is not known).
 */
export function hitTitle(hit: KnowledgeHit): string {
  if (hit.source_kind !== "review_comment") return hit.title;
  const m = (hit.meta ?? {}) as Record<string, string | null | undefined>;
  const sheet = m.sheet_number ?? hit.sheet_number;
  return `${roleLabel(m.reviewer_role)} comment${sheet ? ` on ${sheet}` : ""}`;
}

/** What opening a hit or a graph node does. */
export type OpenTarget =
  | { kind: "sheet"; projectId: string; sheetRevisionId: string; bboxPt: BBox | null }
  | { kind: "issue"; projectId: string; findingId: string }
  | { kind: "document"; documentId: string }
  | { kind: "lesson"; lessonId: string }
  /** A passage of a company document, read in the source reader at its page and line. */
  | { kind: "source"; documentId: string; page: number | null; line: number | null; quote: string | null }
  /** A comment from a past review, shown in the markup viewer. */
  | { kind: "review_comment"; commentId: string };

function metaNumber(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

/**
 * Work out what clicking a search hit opens.
 *
 * Returns:
 *     The sheet (at the element's box) for a drawing hit, the issue for an
 *     issue hit, the passage (document, page and line) for a company
 *     document or a company index entry that names its document, the
 *     comment for a past review comment, the lesson otherwise. Null when
 *     the hit lacks what is needed (e.g. a drawing hit with no sheet, an
 *     index entry with no document).
 */
export function hitTarget(hit: KnowledgeHit): OpenTarget | null {
  const meta = hit.meta ?? {};
  if (hit.source_kind === "issue") return hit.project_id ? { kind: "issue", projectId: hit.project_id, findingId: hit.source_id } : null;
  if (hit.source_kind === "company_document") {
    const documentId = typeof meta.document_id === "string" && meta.document_id ? meta.document_id : hit.source_id;
    const quote = typeof meta.quote === "string" && meta.quote ? meta.quote : hit.text || null;
    return { kind: "source", documentId, page: metaNumber(meta.page), line: metaNumber(meta.line), quote };
  }
  if (hit.source_kind === "review_comment") {
    const commentId = typeof meta.comment_id === "string" && meta.comment_id ? meta.comment_id : hit.source_id;
    return commentId ? { kind: "review_comment", commentId } : null;
  }
  if (hit.source_kind === "company_entity") {
    // The company index has no screen of its own: an entry opens the document it was read from.
    if (typeof meta.document_id !== "string" || !meta.document_id) return null;
    const quote = typeof meta.quote === "string" && meta.quote ? meta.quote : null;
    return { kind: "source", documentId: meta.document_id, page: metaNumber(meta.page), line: metaNumber(meta.line), quote };
  }
  if (hit.source_kind === "lesson") return { kind: "lesson", lessonId: hit.source_id };
  if (hit.project_id && hit.sheet_revision_id) return { kind: "sheet", projectId: hit.project_id, sheetRevisionId: hit.sheet_revision_id, bboxPt: hit.bbox_pt ?? null };
  return null;
}

/** Strip a "kind:" prefix from a graph node id, e.g. "issue:abc" gives "abc"; an id without one is returned as it is. */
export function bareId(nodeId: string): string {
  const i = nodeId.lastIndexOf(":");
  return i === -1 ? nodeId : nodeId.slice(i + 1);
}

/**
 * Work out what clicking a graph node opens.
 *
 * Returns:
 *     The sheet for an element or a sheet node (at the element's box when
 *     known), the issue, the document or the lesson. Null for a rule, a
 *     company index entry, and a node that lacks what is needed.
 */
export function nodeTarget(node: KnowledgeGraphNode): OpenTarget | null {
  switch (node.kind) {
    case "element":
    case "sheet":
      return node.project_id && node.sheet_revision_id ? { kind: "sheet", projectId: node.project_id, sheetRevisionId: node.sheet_revision_id, bboxPt: node.kind === "element" ? (node.bbox_pt ?? null) : null } : null;
    case "issue":
      return node.project_id ? { kind: "issue", projectId: node.project_id, findingId: bareId(node.id) } : null;
    case "document":
      return { kind: "document", documentId: bareId(node.id) };
    case "lesson":
      return { kind: "lesson", lessonId: bareId(node.id) };
    default:
      return null;
  }
}

/**
 * Build the address that opens a sheet or an issue on a project's canvas.
 *
 * Returns:
 *     E.g. "/p/abc?rev=r1&bbox=10,20,30,40" or "/p/abc?findings=f1". Null for
 *     documents and lessons, which do not live on the canvas.
 */
export function canvasHref(target: OpenTarget): string | null {
  if (target.kind === "issue") return `/p/${target.projectId}?findings=${encodeURIComponent(target.findingId)}`;
  if (target.kind !== "sheet") return null;
  const bbox = target.bboxPt ? `&bbox=${target.bboxPt.map((n) => Math.round(n * 10) / 10).join(",")}` : "";
  return `/p/${target.projectId}?rev=${encodeURIComponent(target.sheetRevisionId)}${bbox}`;
}

/** Read a "x0,y0,x1,y1" box from an address; null when it is missing or not four numbers. */
export function parseBBox(value: string | null | undefined): BBox | null {
  if (!value) return null;
  const nums = value.split(",").map(Number);
  return nums.length === 4 && nums.every(Number.isFinite) ? (nums as BBox) : null;
}

/** Say what clicking a target does, for a button's accessible name, e.g. "Open on the canvas". */
export function targetVerb(target: OpenTarget | null): string {
  if (!target) return "Nothing to open";
  if (target.kind === "sheet") return "Open on the canvas";
  if (target.kind === "issue") return "Open the issue";
  if (target.kind === "document") return "Open the document";
  if (target.kind === "source") return "Read it in the source";
  if (target.kind === "review_comment") return "Show the markup";
  return "Show the lesson";
}

// ---------------------------------------------------------------------------
// What an element is linked to
// ---------------------------------------------------------------------------

export interface LinkedItem {
  node: KnowledgeGraphNode;
  /** The relation that reaches this node, in words, e.g. "scheduled by". */
  relation: string;
  /** True when the relation runs towards this node; false when this node points back at the one before. */
  forward: boolean;
  /** 1 for a direct link from the selected element, 2 for a link of a link. */
  hops: number;
  /** The label of the node this one was reached from; null for direct links. */
  through: string | null;
}

/**
 * List what the graph's centre is linked to, nearest first.
 *
 * Args:
 *     graph: The answer of the graph endpoint for a selected element.
 *
 * Returns:
 *     One item per node other than the centre that a chain of edges reaches,
 *     direct links first (in edge order), then links of links. Each says by
 *     which relation it was reached and from where. Empty when the graph has
 *     no centre or the centre has no links.
 */
export function linkedItems(graph: KnowledgeGraph | null | undefined): LinkedItem[] {
  if (!graph || !graph.center) return [];
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  if (!byId.has(graph.center)) return [];
  const seen = new Set<string>([graph.center]);
  const out: LinkedItem[] = [];
  let frontier = [graph.center];
  for (let hops = 1; frontier.length && hops <= 4; hops++) {
    const next: string[] = [];
    for (const from of frontier) {
      for (const e of graph.edges) {
        const forward = e.from === from;
        const other = forward ? e.to : e.to === from ? e.from : null;
        if (!other || seen.has(other) || !byId.has(other)) continue;
        seen.add(other);
        next.push(other);
        out.push({ node: byId.get(other)!, relation: relationLabel(e.relation), forward, hops, through: hops > 1 ? (byId.get(from)?.label ?? null) : null });
      }
    }
    frontier = next;
  }
  return out;
}
