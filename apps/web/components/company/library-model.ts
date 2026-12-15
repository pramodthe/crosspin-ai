/**
 * Company knowledge files, worked out without React so it can be tested:
 * which group a file belongs to (requirements or past reviews), which files
 * can be dropped, where a file is in its processing, when the list must keep
 * polling, what a ready file's row says, and what deleting one removes.
 *
 * The screens are `RequirementsTab.tsx` and `PastReviewsTab.tsx` (the
 * Company knowledge page) and `ProjectSources.tsx` (the switches inside a
 * project).
 */
import type { CompanyDocumentGroup, CompanyDocumentKind, CompanyDocumentStatus, CompanyLibraryDocument, PastReviewLearned, RequirementsLearned } from "../../lib/api/types";

// ---------------------------------------------------------------------------
// Groups
// ---------------------------------------------------------------------------

/** The kind a new upload gets in each group. */
export const GROUP_KIND: Record<CompanyDocumentGroup, CompanyDocumentKind> = {
  requirements: "requirements",
  past_reviews: "past_review",
};

/** Each group's name, as headings and the project switches show it. */
export const GROUP_LABEL: Record<CompanyDocumentGroup, string> = {
  requirements: "Requirements",
  past_reviews: "Past reviews",
};

/**
 * Say which group a document belongs to.
 *
 * The API sends `group`; for a server that does not, the kind decides as
 * docs/company-knowledge-v2.md maps it (standards, specifications and
 * details are requirements; past projects are past reviews). A spreadsheet
 * without a group counts as requirements, since only the API can tell a
 * comment register from its headers.
 *
 * Returns:
 *     "requirements" or "past_reviews".
 */
export function documentGroup(doc: Pick<CompanyLibraryDocument, "kind" | "group">): CompanyDocumentGroup {
  if (doc.group === "requirements" || doc.group === "past_reviews") return doc.group;
  return doc.kind === "past_review" || doc.kind === "past_project" ? "past_reviews" : "requirements";
}

/**
 * Split documents into the two groups, keeping their order.
 *
 * Returns:
 *     `requirements` and `past_reviews`, each newest first as given.
 */
export function splitByGroup<T extends Pick<CompanyLibraryDocument, "kind" | "group">>(docs: T[] | null | undefined): Record<CompanyDocumentGroup, T[]> {
  const out: Record<CompanyDocumentGroup, T[]> = { requirements: [], past_reviews: [] };
  for (const d of docs ?? []) out[documentGroup(d)].push(d);
  return out;
}

// ---------------------------------------------------------------------------
// Files that can be dropped
// ---------------------------------------------------------------------------

/** The largest file the API reads, in bytes (50 MB). */
export const MAX_FILE_BYTES = 50 * 1024 * 1024;

/** File endings company knowledge reads. */
export const ACCEPTED_EXTENSIONS = [".pdf", ".docx", ".txt", ".md", ".markdown", ".csv", ".xlsx"] as const;

/** The `accept` attribute of the file picker. */
export const ACCEPT_ATTRIBUTE = [
  ...ACCEPTED_EXTENSIONS,
  "application/pdf",
  "text/plain",
  "text/markdown",
  "text/csv",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
].join(",");

/**
 * Say why a file cannot be added, before it is uploaded.
 *
 * Args:
 *     file: The file's name and size in bytes, e.g. `{name: "QA checklist.md", size: 2048}`.
 *
 * Returns:
 *     A sentence saying what is wrong and what to do; null when the file is fine.
 */
export function fileProblem(file: { name: string; size: number }): string | null {
  const name = file.name.toLowerCase();
  if (name.endsWith(".doc") || name.endsWith(".xls")) return `${file.name} is an old Office format. Save it as ${name.endsWith(".doc") ? ".docx" : ".xlsx"}, then add it again.`;
  if (!ACCEPTED_EXTENSIONS.some((ext) => name.endsWith(ext))) return `${file.name} cannot be read. Use PDF, Word (.docx), text, Markdown, CSV or Excel (.xlsx).`;
  if (file.size === 0) return `${file.name} is empty.`;
  if (file.size > MAX_FILE_BYTES) return `${file.name} is larger than 50 MB. Split it, or export the pages that matter.`;
  return null;
}

// ---------------------------------------------------------------------------
// Processing status
// ---------------------------------------------------------------------------

/**
 * The steps a document goes through, in order, as its row names them. The
 * third step is what the app learns from it, which differs by group.
 */
export function statusSteps(group: CompanyDocumentGroup): { status: CompanyDocumentStatus; label: string }[] {
  return [
    { status: "queued", label: "Queued" },
    { status: "reading", label: "Reading" },
    { status: "extracting", label: group === "past_reviews" ? "Learning from comments" : "Finding checks" },
    { status: "ready", label: "Ready" },
  ];
}

/** True while the API is still working on the document. */
export function isWorking(doc: Pick<CompanyLibraryDocument, "status">): boolean {
  return doc.status === "queued" || doc.status === "reading" || doc.status === "extracting";
}

/** How often the list refetches while a document is being processed, in milliseconds. */
export const POLL_MS = 1500;

/**
 * Decide whether the document list keeps polling.
 *
 * Args:
 *     docs: The documents as last fetched; undefined before the first answer.
 *
 * Returns:
 *     `POLL_MS` while any document is queued, being read or being learned
 *     from; false once every one is ready or failed (or the list is empty or
 *     not loaded), so polling stops by itself.
 */
export function libraryPollInterval(docs: Pick<CompanyLibraryDocument, "status">[] | undefined | null): number | false {
  return docs?.some(isWorking) ? POLL_MS : false;
}

/**
 * Say where a document is in its processing, for its row.
 *
 * Returns:
 *     The step's index in `statusSteps` (-1 for failed), its label, a detail
 *     such as "page 12 of 40" when the API reports progress, and the fraction
 *     done (0..1) when it can be worked out, else null.
 */
export function statusLine(doc: Pick<CompanyLibraryDocument, "status" | "progress" | "kind" | "group">): { step: number; label: string; detail: string | null; fraction: number | null } {
  const steps = statusSteps(documentGroup(doc));
  const step = steps.findIndex((s) => s.status === doc.status);
  const label = doc.status === "failed" ? "Failed" : (steps[step]?.label ?? doc.status);
  const p = doc.progress ?? {};
  const done = typeof p.done === "number" ? p.done : null;
  const total = typeof p.total === "number" && p.total > 0 ? p.total : null;
  let detail: string | null = null;
  if (isWorking(doc) && done != null && total != null) {
    const unit = doc.status === "extracting" ? "part" : doc.kind === "spreadsheet" ? "sheet" : "page";
    detail = `${unit} ${Math.min(done, total)} of ${total}`;
  }
  const fraction = isWorking(doc) && done != null && total != null ? Math.max(0, Math.min(1, done / total)) : null;
  return { step, label, detail, fraction };
}

// ---------------------------------------------------------------------------
// What a ready document says
// ---------------------------------------------------------------------------

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString("en-AU")} ${n === 1 ? one : many}`;
}

function asRequirements(learned: CompanyLibraryDocument["learned"]): RequirementsLearned | null {
  return learned && typeof (learned as RequirementsLearned).checks_found === "number" ? (learned as RequirementsLearned) : null;
}

function asPastReview(learned: CompanyLibraryDocument["learned"]): PastReviewLearned | null {
  return learned && typeof (learned as PastReviewLearned).comments_read === "number" ? (learned as PastReviewLearned) : null;
}

/**
 * Say how many checks a requirements document gave.
 *
 * Returns:
 *     E.g. "12 checks found, 10 on", "12 checks found, all on", "1 check
 *     found, off", or "No checks found". Without `learned` (an older server)
 *     the rule count stands in for the checks found.
 */
export function checksPhrase(doc: Pick<CompanyLibraryDocument, "learned" | "rule_count">): string {
  const learned = asRequirements(doc.learned);
  const found = learned?.checks_found ?? doc.rule_count ?? 0;
  if (!found) return "No checks found";
  const head = `${plural(found, "check")} found`;
  if (!learned) return head;
  const on = Math.max(0, Math.min(found, learned.checks_on));
  if (on === found) return found === 1 ? `${head}, on` : `${head}, all on`;
  if (on === 0) return found === 1 ? `${head}, off` : `${head}, all off`;
  return `${head}, ${on.toLocaleString("en-AU")} on`;
}

/**
 * Say what was read from a past review.
 *
 * Returns:
 *     E.g. "23 comments read from 2 reviewers on 6 sheets", "1 comment read
 *     from Sample Structures (made-up) on 1 sheet", or "No comments found"
 *     when nothing was read. A single reviewer is named; sheets are left out
 *     when none were known (a register).
 */
export function commentsPhrase(doc: Pick<CompanyLibraryDocument, "learned">): string {
  const learned = asPastReview(doc.learned);
  if (!learned || !learned.comments_read) return "No comments found";
  const reviewers = learned.reviewers ?? [];
  const from = reviewers.length === 1 ? ` from ${reviewers[0]}` : reviewers.length > 1 ? ` from ${plural(reviewers.length, "reviewer")}` : "";
  const on = learned.sheets > 0 ? ` on ${plural(learned.sheets, "sheet")}` : "";
  return `${plural(learned.comments_read, "comment")} read${from}${on}`;
}

/**
 * Say how many projects use a company-wide document.
 *
 * Returns:
 *     E.g. "Used in 3 projects" or "Used in no project"; null for a
 *     project-only upload or when the API did not say.
 */
export function usedInPhrase(doc: Pick<CompanyLibraryDocument, "used_by_projects" | "project_id">): string | null {
  if (doc.project_id || typeof doc.used_by_projects !== "number") return null;
  return doc.used_by_projects ? `Used in ${plural(doc.used_by_projects, "project")}` : "Used in no project";
}

/** True when a limit stopped the reading early, so the row says the document was only partly read. */
export function isTruncated(doc: Pick<CompanyLibraryDocument, "extraction">): boolean {
  return !!doc.extraction?.truncated;
}

/**
 * Say what deleting a document removes, for the confirm dialog.
 *
 * Returns:
 *     Two lists of short sentences: what goes and what stays. A requirements
 *     document takes its checks with it; a past review takes its comments
 *     and the recurring problems that only it backs.
 */
export function deleteConsequences(doc: CompanyLibraryDocument): { goes: string[]; stays: string[] } {
  const stays = ["Issues already raised in reviews stay as they are."];
  if (documentGroup(doc) === "past_reviews") {
    const learned = asPastReview(doc.learned);
    return {
      goes: [
        learned?.comments_read ? `The ${plural(learned.comments_read, "comment")} read from it.` : "The comments read from it.",
        "Recurring problems that only it backs, and their checks.",
        "Its text, so search and the agents no longer find it.",
      ],
      stays: ["Recurring problems that other files also back, with their remaining comments.", ...stays],
    };
  }
  const found = asRequirements(doc.learned)?.checks_found ?? doc.rule_count ?? 0;
  return {
    goes: [found ? `Its ${plural(found, "check")}, so reviews stop applying ${found === 1 ? "it" : "them"}.` : "Any checks it gave.", "Its text, so search and the agents no longer find it."],
    stays,
  };
}
