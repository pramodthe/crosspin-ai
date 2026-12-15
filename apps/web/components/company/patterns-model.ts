/**
 * "What reviewers keep flagging", worked out without React so it can be
 * tested: the order of the recurring problems, the sentence under each one's
 * title, which example comments it shows, and what its "Check for this in
 * every review" switch says.
 */
import type { ReviewCommentOut, ReviewPatternOut } from "../../lib/api/types";

/**
 * Order recurring problems: most comments first, then seen on more
 * projects, then by title. Returns a new array.
 */
export function sortPatterns<T extends Pick<ReviewPatternOut, "comment_count" | "project_count" | "title">>(patterns: T[] | null | undefined): T[] {
  return (patterns ?? []).slice().sort((a, b) => b.comment_count - a.comment_count || b.project_count - a.project_count || a.title.localeCompare(b.title));
}

const ROLE_NOUN: Record<string, string> = {
  certifier: "the certifier",
  council: "the council",
  engineer: "the engineer",
  builder: "the builder",
  client: "the client",
  consultant: "a consultant",
};

/** Join words as a person would: "a", "a and b", "a, b and c". */
export function joinWords(words: string[]): string {
  if (words.length <= 1) return words[0] ?? "";
  return `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`;
}

/**
 * Say who raised a problem.
 *
 * Returns:
 *     E.g. "by the certifier and the builder"; roles the app does not know
 *     become "other reviewers" (or "a reviewer" alone). Empty when no role is
 *     known.
 */
export function rolesPhrase(roles: string[] | null | undefined): string {
  const seen: string[] = [];
  let others = false;
  for (const r of roles ?? []) {
    const noun = ROLE_NOUN[r];
    if (noun) {
      if (!seen.includes(noun)) seen.push(noun);
    } else others = true;
  }
  if (others) seen.push(seen.length ? "other reviewers" : "a reviewer");
  return seen.length ? `by ${joinWords(seen)}` : "";
}

function times(n: number): string {
  if (n === 1) return "once";
  if (n === 2) return "twice";
  return `${n.toLocaleString("en-AU")} times`;
}

/**
 * The sentence under a problem's title.
 *
 * Returns:
 *     E.g. "Raised 6 times, by the certifier and the builder, on 3
 *     projects"; "Raised once, by the engineer, on one project". Parts that
 *     are not known (no role, no project) are left out.
 */
export function raisedPhrase(p: Pick<ReviewPatternOut, "comment_count" | "project_count" | "reviewer_roles">): string {
  const parts = [`Raised ${times(Math.max(1, p.comment_count))}`];
  const by = rolesPhrase(p.reviewer_roles);
  if (by) parts.push(by);
  if (p.project_count > 0) parts.push(p.project_count === 1 ? "on one project" : `on ${p.project_count.toLocaleString("en-AU")} projects`);
  return parts.join(", ");
}

/**
 * The example comments a problem shows: up to `n`, different reviewers first,
 * keeping the API's order otherwise.
 */
export function shownExamples(examples: ReviewCommentOut[] | null | undefined, n = 2): ReviewCommentOut[] {
  const list = examples ?? [];
  const out: ReviewCommentOut[] = [];
  const reviewers = new Set<string>();
  for (const e of list) {
    if (out.length >= n) break;
    const who = `${e.reviewer_role}|${e.reviewer}`;
    if (reviewers.has(who)) continue;
    reviewers.add(who);
    out.push(e);
  }
  for (const e of list) {
    if (out.length >= n) break;
    if (!out.includes(e)) out.push(e);
  }
  return out;
}

/** What a problem's switch shows: whether it can be used, whether it is on, and the line under it. */
export interface PatternSwitch {
  /** False when the problem has no check to switch. */
  available: boolean;
  on: boolean;
  /** The line under "Check for this in every review". */
  note: string;
  /** True for a judged check while the model is not set up: on does nothing until it is. */
  waitsForModel: boolean;
}

/**
 * Work out what a problem's "Check for this in every review" switch says.
 *
 * Args:
 *     check: The problem's check; null when none could be made.
 *     modelReady: True when the API has a model set up; null while unknown.
 *
 * Returns:
 *     The switch's state and a note: a lookup check runs without a model; a
 *     judged check needs the model, and says so plainly when it is not set up.
 */
export function patternSwitch(check: ReviewPatternOut["check"], modelReady: boolean | null): PatternSwitch {
  if (!check) return { available: false, on: false, note: "No check could be made from these comments yet. The Company agent still knows them and cites them.", waitsForModel: false };
  if (check.kind === "lookup") return { available: true, on: check.enabled, note: "An exact lookup on the drawings. It runs in every review, with or without the AI model.", waitsForModel: false };
  if (modelReady === false) return { available: true, on: check.enabled, note: "Needs the AI model, which is not set up here. Reviews skip this check until it is, so it starts off.", waitsForModel: true };
  return { available: true, on: check.enabled, note: "Judged by the AI model on each sheet, so it runs only when the model is set up. It starts off.", waitsForModel: false };
}

/**
 * A problem with its check switched, before the server answers (so the switch moves at once).
 *
 * Returns:
 *     A new list; the same list when the problem is missing or has no check.
 */
export function withPatternCheck<T extends Pick<ReviewPatternOut, "id" | "check">>(patterns: T[], patternId: string, enabled: boolean): T[] {
  if (!patterns.some((p) => p.id === patternId && p.check)) return patterns;
  return patterns.map((p) => (p.id === patternId && p.check ? { ...p, check: { ...p.check, enabled } } : p));
}
