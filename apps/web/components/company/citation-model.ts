/**
 * Company citations: what the Company agent cites from company knowledge in
 * a reply or an issue, turned into one of two shapes the chat and the issue
 * cards show (docs/company-knowledge-v2.md sections 1 and 4):
 *
 * - a requirement: a line quoted from a requirements document ("Certifier
 *   requirements, item 4.2: '...'"), which opens the source at that line;
 * - "Raised before": a past reviewer's comment on the same problem
 *   ("Certifier, review of 3 Ridge Lane, A-501: 'W5 not shown in window
 *   schedule.'"), which opens the markup viewer.
 *
 * Chat citations arrive as `knowledge.cited` hits (`source_kind`
 * "company_document", "company_entity" or "review_comment", details in
 * `meta`); issue citations as `FindingOut.company_citations`. Fields are read
 * defensively, so a citation missing some of them still shows what it has.
 */
import type { FindingCompanyCitation, KnowledgeHit } from "../../lib/api/types";

/** A line quoted from a requirements document. */
export interface RequirementCitation {
  kind: "requirement";
  /** The document the quote comes from; null when unknown. */
  documentId: string | null;
  fileName: string | null;
  page: number | null;
  line: number | null;
  /** The words quoted from the document; null when none was sent. */
  quote: string | null;
  /** What the requirement is about, e.g. "Window tags in schedule"; null when none. */
  title: string | null;
  /** Where it comes from as the API wrote it, e.g. "Certifier requirements, item 4.2"; null when none. */
  label: string | null;
}

/** A past reviewer's comment that raised the same problem ("Raised before"). */
export interface RaisedBeforeCitation {
  kind: "review_comment";
  /** Opens the markup viewer; null when the comment is not known (nothing to open). */
  commentId: string | null;
  documentId: string | null;
  fileName: string | null;
  page: number | null;
  sheetNumber: string | null;
  projectName: string | null;
  reviewer: string | null;
  reviewerRole: string | null;
  /** The comment as the reviewer wrote it. */
  text: string | null;
  patternId: string | null;
  patternTitle: string | null;
}

export type CompanyCitation = RequirementCitation | RaisedBeforeCitation;

function str(v: unknown): string | null {
  return typeof v === "string" && v.trim() ? v.trim() : null;
}

function num(v: unknown): number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() && Number.isFinite(Number(v))) return Number(v);
  return null;
}

/** True for a hit from company knowledge: a requirement passage, an index entry, or a past review comment. */
export function isCompanyHit(hit: Pick<KnowledgeHit, "source_kind">): boolean {
  return hit.source_kind === "company_entity" || hit.source_kind === "company_document" || hit.source_kind === "review_comment";
}

/** The words a hit quotes: `meta.quote` (or `meta.text`), else its text without the "file, line 5: " the index puts in front. */
function quoteOf(hit: KnowledgeHit, key: "quote" | "text"): string | null {
  const meta = (hit.meta ?? {}) as Record<string, unknown>;
  const given = str(meta[key]);
  if (given) return given;
  const text = str(hit.text);
  if (!text) return null;
  const prefix = hit.title ? `${hit.title}: ` : "";
  return prefix && text.startsWith(prefix) ? text.slice(prefix.length).trim() || null : text;
}

/** An entry's name from a hit title such as "Lintel not resized (issue pattern)": the kind in brackets goes. */
function nameOf(title: string | null, type: string | null): string | null {
  if (!title) return null;
  const kind = (type ?? "").replace(/_/g, " ");
  return kind && title.endsWith(` (${kind})`) ? title.slice(0, -(kind.length + 3)) : title;
}

/**
 * Read a company citation out of a knowledge hit.
 *
 * Args:
 *     hit: A hit from `knowledge.cited` or the search.
 *
 * Returns:
 *     A "Raised before" citation for a review comment, a requirement for a
 *     company passage or index entry, or null when the hit is not from
 *     company knowledge.
 */
export function companyCitation(hit: KnowledgeHit): CompanyCitation | null {
  if (!isCompanyHit(hit)) return null;
  const meta = (hit.meta ?? {}) as Record<string, unknown>;
  if (hit.source_kind === "review_comment") {
    return {
      kind: "review_comment",
      commentId: str(meta.comment_id) ?? (hit.source_id || null),
      documentId: str(meta.document_id),
      fileName: str(meta.file_name) ?? str(meta.document),
      page: num(meta.page),
      sheetNumber: str(meta.sheet_number) ?? hit.sheet_number ?? null,
      projectName: str(meta.project_name) ?? hit.project_name ?? null,
      reviewer: str(meta.reviewer),
      reviewerRole: str(meta.reviewer_role),
      text: quoteOf(hit, "text"),
      patternId: str(meta.pattern_id),
      patternTitle: str(meta.pattern_title),
    };
  }
  const entityHit = hit.source_kind === "company_entity";
  const entityType = str(meta.entity_type) ?? (entityHit ? str(meta.type) : null);
  return {
    kind: "requirement",
    documentId: str(meta.document_id) ?? (entityHit ? null : hit.source_id || null),
    fileName: str(meta.file_name) ?? str(meta.document_name) ?? str(meta.document),
    page: num(meta.page),
    line: num(meta.line),
    quote: quoteOf(hit, "quote"),
    title: entityHit ? (str(meta.entity_name) ?? str(meta.name) ?? nameOf(str(hit.title), entityType)) : str(meta.entity_name),
    label: str(meta.label),
  };
}

/**
 * Read a company citation stored with an issue (`FindingOut.company_citations`).
 *
 * Returns:
 *     A "Raised before" citation for `source_kind` "review_comment" (or one
 *     carrying a `comment_id`), else a requirement.
 */
export function findingCitation(c: FindingCompanyCitation): CompanyCitation {
  if (c.source_kind === "review_comment" || str(c.comment_id)) {
    return {
      kind: "review_comment",
      commentId: str(c.comment_id),
      documentId: str(c.document_id),
      fileName: str(c.file_name) ?? str(c.document),
      page: num(c.page),
      sheetNumber: str(c.sheet_number),
      projectName: str(c.project_name),
      reviewer: str(c.reviewer),
      reviewerRole: str(c.reviewer_role),
      text: str(c.text) ?? str(c.quote),
      patternId: str(c.pattern_id),
      patternTitle: str(c.pattern_title),
    };
  }
  return {
    kind: "requirement",
    documentId: str(c.document_id),
    fileName: str(c.document) ?? str(c.file_name),
    page: num(c.page),
    line: num(c.line),
    quote: str(c.quote),
    title: str(c.name),
    label: str(c.label),
  };
}

/**
 * Split citations into the two lists an issue card or a reply shows.
 *
 * Returns:
 *     `raisedBefore` and `requirements`, each in the order given; a
 *     requirement without a quote or a place is dropped (nothing to show).
 */
export function splitCitations(citations: CompanyCitation[]): { raisedBefore: RaisedBeforeCitation[]; requirements: RequirementCitation[] } {
  const raisedBefore: RaisedBeforeCitation[] = [];
  const requirements: RequirementCitation[] = [];
  for (const c of citations) {
    if (c.kind === "review_comment") {
      if (c.text) raisedBefore.push(c);
    } else if (c.quote || c.fileName || c.label) requirements.push(c);
  }
  return { raisedBefore, requirements };
}

/**
 * Where a requirement comes from, in words.
 *
 * Returns:
 *     The API's label when it sent one (e.g. "Certifier requirements, item
 *     4.2"), else e.g. "QA checklist.md, page 3, line 12"; "" when nothing is known.
 */
export function citationPlace(c: Pick<RequirementCitation, "fileName" | "page" | "line"> & { label?: string | null }): string {
  if (c.label) return c.label;
  return [c.fileName, c.page != null ? `page ${c.page}` : null, c.line != null ? `line ${c.line}` : null].filter(Boolean).join(", ");
}

function squash(text: string): string {
  return (text ?? "").toLowerCase().replace(/\s+/g, " ").trim();
}

/**
 * Find the line a citation points at on one page of a document.
 *
 * Args:
 *     lines: The page's lines, in order.
 *     line: The line number the API gave (1 is the first line); null when unknown.
 *     quote: The quoted words; used when the line is unknown or does not hold them.
 *
 * Returns:
 *     The index (0-based) of the line to mark: the given line when it holds
 *     the quote's start (or there is no quote), else the first line holding
 *     the quote's start, else the given line if it exists. -1 when nothing fits.
 */
export function locateLine(lines: string[], line: number | null, quote: string | null): number {
  const at = line != null && line >= 1 && line <= lines.length ? line - 1 : -1;
  const head = squash(quote ?? "").slice(0, 40);
  if (!head) return at;
  if (at !== -1 && squash(lines[at]).includes(head.slice(0, 20))) return at;
  const found = lines.findIndex((l) => squash(l).includes(head.slice(0, 20)));
  return found !== -1 ? found : at;
}
