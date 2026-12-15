/**
 * What a page inside the app shows while its session is checked. Kept apart
 * from the React component so it can be tested on its own.
 */

/** The session states of `useSession()` in lib/auth/session.ts. */
export type GateStatus = "loading" | "signed-in" | "signed-out" | "error";

/**
 * Decide what a guarded page renders.
 *
 * Args:
 *     status: The session's status, e.g. "signed-out".
 *
 * Returns:
 *     "page" only when signed in; "wait" while loading or while a signed-out
 *     person is being sent to the log-in page (the page itself never shows);
 *     "retry" when the API could not be reached.
 */
export function gateView(status: GateStatus): "page" | "wait" | "retry" {
  if (status === "signed-in") return "page";
  if (status === "error") return "retry";
  return "wait";
}
