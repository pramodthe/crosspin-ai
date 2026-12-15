/**
 * Triage of an issue by a person: change its status, assign it, or say
 * whether it was useful. Pure functions plus one async step, so the request
 * bodies and the optimistic update can be tested without React.
 *
 * Every action is one `PATCH /findings/{id}` (`api.patchFinding`). The list
 * the person sees is updated first and put back if the request fails.
 */
import type { FindingOut, FindingStatus } from "@/lib/api/types";

export type TriageAction =
  /** Set the status. `disableRule` also turns the issue's rule off for the project ("Stop checking this rule"). */
  | { type: "status"; status: FindingStatus; disableRule?: boolean }
  /** Assign to someone, e.g. "Structural engineer". An empty string clears the assignee. */
  | { type: "assign"; assignee: string }
  /** Thumbs up or down. Pressing the one already set clears it. */
  | { type: "feedback"; value: "up" | "down" };

export interface TriageBody {
  status?: FindingStatus;
  status_by?: string;
  disable_rule?: boolean;
  assignee?: string;
  feedback?: "up" | "down" | "";
}

/** The assignees offered in the Assign menu, after "Me". */
export const ASSIGNEE_OPTIONS = ["Architect", "Structural engineer", "Builder"] as const;

/**
 * Build the request body for a triage action.
 *
 * Args:
 *     finding: The issue as it is now.
 *     action: What the person did.
 *     displayName: Who did it, e.g. "Sam Drafter"; recorded with a status change.
 *
 * Returns:
 *     The body for `api.patchFinding`, holding only the fields that change.
 */
export function triageBody(finding: Pick<FindingOut, "feedback">, action: TriageAction, displayName: string): TriageBody {
  switch (action.type) {
    case "status":
      return action.disableRule ? { status: action.status, status_by: displayName, disable_rule: true } : { status: action.status, status_by: displayName };
    case "assign":
      return { assignee: action.assignee.trim() };
    case "feedback":
      return { feedback: finding.feedback === action.value ? "" : action.value };
  }
}

/** Return the issue as it will look once the server accepts `body` (the optimistic copy). */
export function applyTriage(finding: FindingOut, body: TriageBody, nowIso: string): FindingOut {
  const next: FindingOut = { ...finding };
  if (body.status) {
    next.status = body.status;
    next.status_by = body.status_by ?? finding.status_by;
    next.status_at = nowIso;
  }
  if (body.assignee !== undefined) next.assignee = body.assignee || null;
  if (body.feedback !== undefined) next.feedback = body.feedback || null;
  return next;
}

export interface TriageDeps {
  patchFinding: (id: string, body: TriageBody) => Promise<FindingOut>;
  /** Replace one issue in the cached list the interface reads. */
  writeFinding: (finding: FindingOut) => void;
  /** The current time as an ISO string; injected in tests. */
  now?: () => string;
}

/**
 * Carry out one triage action: show the result at once, send it, and put the
 * issue back as it was if the server refuses.
 *
 * Args:
 *     finding: The issue as it is now.
 *     action: What the person did.
 *     displayName: Who did it, e.g. "Sam Drafter".
 *     deps: The API call and the cache writer.
 *
 * Returns:
 *     The issue as the server stored it.
 *
 * Raises:
 *     Whatever `patchFinding` throws, after the optimistic change is undone.
 */
export async function runTriage(finding: FindingOut, action: TriageAction, displayName: string, deps: TriageDeps): Promise<FindingOut> {
  const body = triageBody(finding, action, displayName);
  deps.writeFinding(applyTriage(finding, body, (deps.now ?? (() => new Date().toISOString()))()));
  try {
    const saved = await deps.patchFinding(finding.id, body);
    deps.writeFinding(saved);
    return saved;
  } catch (err) {
    deps.writeFinding(finding);
    throw err;
  }
}
