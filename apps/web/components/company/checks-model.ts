/**
 * The checks of a requirements document, worked out without React so it can
 * be tested: how many are on, the list after a switch (so it moves before
 * the server answers), and what each switch sends.
 *
 * A check is a company rule; it is switched with the same rule endpoint the
 * Checklist uses (`PATCH /rules/{id}`). A rule proposed from a document
 * waits to be confirmed, and reviews skip unconfirmed rules, so switching a
 * check on also confirms it: a person turning it on has read it.
 */
import type { RequirementCheck } from "../../lib/api/types";

/** How many checks there are and how many are on. */
export function checksCount(checks: Pick<RequirementCheck, "enabled">[] | null | undefined): { found: number; on: number } {
  const list = checks ?? [];
  return { found: list.length, on: list.filter((c) => c.enabled).length };
}

/**
 * The checks after one switch.
 *
 * Returns:
 *     A new list with that rule's `enabled` changed; the same list when the
 *     rule is not in it.
 */
export function withCheckEnabled<T extends Pick<RequirementCheck, "rule_id" | "enabled">>(checks: T[], ruleId: string, enabled: boolean): T[] {
  if (!checks.some((c) => c.rule_id === ruleId)) return checks;
  return checks.map((c) => (c.rule_id === ruleId ? { ...c, enabled } : c));
}

/** The checks after "Switch all on" (or off): every one set to `enabled`. Returns a new list. */
export function withAllChecks<T extends Pick<RequirementCheck, "enabled">>(checks: T[], enabled: boolean): T[] {
  return checks.map((c) => ({ ...c, enabled }));
}

/**
 * What switching one check sends to `PATCH /rules/{id}`.
 *
 * Returns:
 *     `{enabled: true, confirmed: true}` to switch it on (reviews skip a rule
 *     nobody confirmed); `{enabled: false}` to switch it off.
 */
export function checkPatch(enabled: boolean): { enabled: boolean; confirmed?: boolean } {
  return enabled ? { enabled: true, confirmed: true } : { enabled: false };
}

/**
 * Which bulk switch the list offers.
 *
 * Returns:
 *     "on" ("Switch all on") while any check is off; "off" ("Switch all
 *     off") once all are on; null for an empty list.
 */
export function bulkAction(checks: Pick<RequirementCheck, "enabled">[] | null | undefined): "on" | "off" | null {
  const { found, on } = checksCount(checks);
  if (!found) return null;
  return on < found ? "on" : "off";
}
