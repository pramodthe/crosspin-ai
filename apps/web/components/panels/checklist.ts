/**
 * The checklist: every rule the reviewers check, grouped by agent, with what
 * the latest run found for it. Pure functions, so the status of a rule can
 * be tested without React.
 *
 * A rule's status comes from run reports (`RunReport.rules`): the newest
 * report that covers the rule wins, because the latest run may have included
 * only some of the reviewers. A rule no report covers is "not run", so
 * nothing unchecked looks clean (R19.7).
 */
import type { AgentOut, FindingOut, RuleListOut, RuleOut, RunReport } from "@/lib/api/types";

export type ChecklistStatus =
  /** A person has not confirmed the rule yet; reviews skip it. */
  | "unconfirmed"
  /** Switched off for this project. */
  | "off"
  /** The run flagged it: issues were raised. */
  | "issues"
  | "passed"
  /** The check could not finish, e.g. it needs a model and none is set. */
  | "not_completed"
  /** Nothing in the set for the rule to apply to. */
  | "not_applicable"
  /** No run has covered this rule. */
  | "not_run";

type ReportRule = NonNullable<RunReport["rules"]>[number];

/**
 * Tell whether a person added this rule in plain words (rather than it
 * shipping with the app or coming from a company document).
 *
 * The API reports a rule's source as its list's source, so a rule a person
 * added to a built-in list still says "built_in"; such rules are keyed
 * "<list>.user-<n>", e.g. "arch-core.user-11". They can be removed.
 */
export function addedByPerson(rule: Pick<RuleOut, "source" | "key">): boolean {
  return rule.source === "user" || /\.user-\d+$/.test(rule.key);
}

export interface ChecklistRule {
  rule: RuleOut;
  /** The list the rule belongs to, e.g. "Architecture core checks". */
  listName: string;
  status: ChecklistStatus;
  /** The issues raised under this rule, lowest number first; any status. */
  issues: FindingOut[];
  /** How many of them are still open. */
  openCount: number;
  /** How many issues to show on the badge: the listed issues, or the run's flagged count before the list loads. */
  issueCount: number;
  /** Why it was not completed or not run, e.g. "model service offline"; null when there is nothing to add. */
  reason: string | null;
  /** The rule's line in the run report that decided the status; null when no run covered it. */
  result: ReportRule | null;
}

export interface ChecklistGroup {
  agentId: string;
  name: string;
  colour: string | null;
  rules: ChecklistRule[];
  /** Issues this agent raised that belong to none of its listed rules (e.g. a cross-discipline mismatch). */
  otherIssues: FindingOut[];
  /** What the newest report says was not run for this agent beyond its listed rules, e.g. "no sheet in scope has a newer revision". */
  notes: string[];
}

export interface ChecklistSummary {
  total: number;
  passed: number;
  issues: number;
  notCompleted: number;
  notApplicable: number;
  notRun: number;
  off: number;
  unconfirmed: number;
}

function byNumber(a: FindingOut, b: FindingOut): number {
  return (a.number ?? Number.MAX_SAFE_INTEGER) - (b.number ?? Number.MAX_SAFE_INTEGER);
}

/**
 * Decide one rule's status.
 *
 * Args:
 *     rule: The rule.
 *     reports: Run reports, newest first.
 *     issues: The issues raised under this rule.
 *
 * Returns:
 *     The status, the reason when the check was not completed or not run, and
 *     the report line that decided it (null when no report covers the rule).
 */
export function ruleStatus(rule: RuleOut, reports: RunReport[], issues: FindingOut[]): { status: ChecklistStatus; reason: string | null; result: ReportRule | null } {
  if (!rule.confirmed) return { status: "unconfirmed", reason: null, result: null };
  if (!rule.enabled) return { status: "off", reason: null, result: null };
  // A company rule whose document this project switched off is not run here.
  if (rule.source_enabled === false) return { status: "off", reason: "source_off", result: null };
  for (const report of reports) {
    const result = report.rules?.find((r) => r.rule_id === rule.id);
    if (!result) continue;
    switch (result.status) {
      case "flagged":
        return { status: "issues", reason: null, result };
      case "passed":
        return { status: "passed", reason: null, result };
      case "not_applicable":
        return { status: "not_applicable", reason: null, result };
      case "not_completed":
        return { status: "not_completed", reason: report.not_completed.find((n) => n.rule_key === result.rule_key)?.reason ?? null, result };
      case "not_run":
        return { status: "not_run", reason: report.not_run.find((n) => n.rule_key === result.rule_key)?.reason ?? null, result };
    }
  }
  // No report covers it (a reload, or the latest run left this reviewer out): open issues still show.
  if (issues.some((f) => f.status === "open")) return { status: "issues", reason: null, result: null };
  return { status: "not_run", reason: null, result: null };
}

/**
 * Build the checklist.
 *
 * Args:
 *     ruleLists: The project's rule lists.
 *     agents: The project's agents; the reviewers give the groups their order, names and colours.
 *     reports: Run reports, newest first (this session's and the latest stored one).
 *     findings: The project's issues.
 *
 * Returns:
 *     One group per reviewer, in the agents' order, then one per agent that
 *     only appears in a rule list. A reviewer with no rules still gets a
 *     group (it may have issues or notes). Empty when there are no reviewers
 *     and no rule lists.
 */
export function buildChecklist(ruleLists: RuleListOut[], agents: AgentOut[], reports: RunReport[], findings: FindingOut[]): ChecklistGroup[] {
  const groups = new Map<string, ChecklistGroup>();
  for (const a of agents) if (a.kind === "reviewer") groups.set(a.id, { agentId: a.id, name: a.name, colour: a.colour, rules: [], otherIssues: [], notes: [] });

  const byRule = new Map<string, FindingOut[]>();
  for (const f of findings) {
    if (!f.rule_id) continue;
    const list = byRule.get(f.rule_id);
    if (list) list.push(f);
    else byRule.set(f.rule_id, [f]);
  }

  const listed = new Set<string>();
  const ruleKeys = new Set<string>();
  for (const list of ruleLists) {
    let group = groups.get(list.agent_id);
    if (!group) {
      group = { agentId: list.agent_id, name: list.agent_id, colour: null, rules: [], otherIssues: [], notes: [] };
      groups.set(list.agent_id, group);
    }
    for (const rule of list.rules) {
      const issues = (byRule.get(rule.id) ?? []).slice().sort(byNumber);
      const { status, reason, result } = ruleStatus(rule, reports, issues);
      listed.add(rule.id);
      ruleKeys.add(rule.key);
      group.rules.push({
        rule,
        listName: list.name,
        status,
        issues,
        openCount: issues.filter((f) => f.status === "open").length,
        issueCount: issues.length || (status === "issues" ? (result?.flagged ?? 0) : 0),
        reason,
        result,
      });
    }
  }

  for (const f of findings) {
    if (f.author_kind !== "agent" || (f.rule_id && listed.has(f.rule_id))) continue;
    groups.get(f.author_id)?.otherIssues.push(f);
  }
  const newest = reports[0];
  for (const group of groups.values()) {
    group.otherIssues.sort(byNumber);
    for (const n of newest?.not_run ?? []) {
      if (n.rule_key.startsWith(`${group.agentId}.`) && !ruleKeys.has(n.rule_key)) group.notes.push(n.reason);
    }
  }
  return Array.from(groups.values());
}

/** Count the checklist's rules by status. */
export function checklistSummary(groups: ChecklistGroup[]): ChecklistSummary {
  const s: ChecklistSummary = { total: 0, passed: 0, issues: 0, notCompleted: 0, notApplicable: 0, notRun: 0, off: 0, unconfirmed: 0 };
  const key: Record<ChecklistStatus, keyof ChecklistSummary> = {
    passed: "passed",
    issues: "issues",
    not_completed: "notCompleted",
    not_applicable: "notApplicable",
    not_run: "notRun",
    off: "off",
    unconfirmed: "unconfirmed",
  };
  for (const g of groups) {
    for (const r of g.rules) {
      s.total += 1;
      s[key[r.status]] += 1;
    }
  }
  return s;
}

/**
 * Write the line under a rule saying what the latest run found.
 *
 * Returns:
 *     E.g. "Passed", "2 open issues", "Not completed: needs a model",
 *     "Not applicable to this set", "Not run yet", "Off".
 */
export function statusLine(r: ChecklistRule): string {
  switch (r.status) {
    case "unconfirmed":
      return "Confirm this rule before reviews use it";
    case "off":
      return r.reason === "source_off" ? "Off here: its company document is switched off for this project" : "Off: reviews skip this rule";
    case "passed":
      return r.result && r.result.passed > 1 ? `Passed, ${r.result.passed} checks` : "Passed";
    case "issues": {
      const n = r.issueCount;
      if (r.issues.length && r.openCount === 0) return `${n} ${n === 1 ? "issue" : "issues"}, none open`;
      if (r.issues.length && r.openCount < n) return `${n} ${n === 1 ? "issue" : "issues"}, ${r.openCount} open`;
      return `${n} ${n === 1 ? "issue" : "issues"}`;
    }
    case "not_completed":
      return !r.reason ? "Not completed" : /offline|no model/i.test(r.reason) ? "Not completed: needs a model" : `Not completed: ${r.reason}`;
    case "not_applicable":
      return "Not applicable to this set";
    case "not_run":
      return r.reason ? `Not run: ${r.reason}` : "Not run yet";
  }
}

/**
 * Collect the run reports to read rule statuses from.
 *
 * Returns:
 *     This session's reports (from the chat) and the latest stored one,
 *     without repeats, newest first.
 */
export function collectReports(sessionReports: RunReport[], latest: RunReport | null | undefined): RunReport[] {
  const byId = new Map<string, RunReport>();
  for (const r of [...sessionReports, ...(latest ? [latest] : [])]) {
    const seen = byId.get(r.run_id);
    // The stored copy and the streamed copy of one run: keep the one that lists its rules.
    if (!seen || (!seen.rules && r.rules)) byId.set(r.run_id, r);
  }
  return Array.from(byId.values()).sort((a, b) => (b.started_at ?? "").localeCompare(a.started_at ?? ""));
}

/**
 * Tell whether a rule comes from the workspace's company library (shared by
 * every project, so confirming or switching it changes it everywhere) rather
 * than from this project.
 *
 * Args:
 *     rule: The rule, with the `scope` the API sends.
 *     list: Its list, whose `scope` counts when the rule has none.
 */
export function isCompanyRule(rule: Pick<RuleOut, "scope">, list?: Pick<RuleListOut, "scope"> | null): boolean {
  return (rule.scope ?? list?.scope) === "company";
}
