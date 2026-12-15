/**
 * Filtering and ordering of the issue list, kept free of React so it can be
 * tested on its own.
 */
import type { FindingOut, FindingStatus } from "@/lib/api/types";

export type StatusFilter = FindingStatus | "all";

/** The key that identifies who raised an issue: an agent id, or a person's name. */
export function authorKey(f: Pick<FindingOut, "author_kind" | "author_id" | "author_name">): string {
  return f.author_kind === "agent" ? `agent:${f.author_id}` : `person:${f.author_name}`;
}

/**
 * Filter and order the issue list.
 *
 * Args:
 *     findings: Every issue of the project.
 *     opts.status: The status to keep, or "all".
 *     opts.authors: Author keys to keep (see `authorKey`); empty keeps everyone.
 *     opts.showLowConfidence: Whether low-confidence issues are listed.
 *     opts.keepId: An issue to keep whatever the filters say (the selected one).
 *
 * Returns:
 *     The matching issues, lowest number first; issues without a number last.
 */
export function filterIssues(findings: FindingOut[], opts: { status: StatusFilter; authors: string[]; showLowConfidence: boolean; keepId?: string | null }): FindingOut[] {
  return findings
    .filter((f) => {
      if (opts.keepId && f.id === opts.keepId) return true;
      if (!opts.showLowConfidence && f.low_confidence) return false;
      if (opts.status !== "all" && f.status !== opts.status) return false;
      return opts.authors.length === 0 || opts.authors.includes(authorKey(f));
    })
    .sort((a, b) => (a.number ?? Number.MAX_SAFE_INTEGER) - (b.number ?? Number.MAX_SAFE_INTEGER));
}
