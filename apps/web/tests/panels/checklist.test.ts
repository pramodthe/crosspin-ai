import { describe, expect, it } from "vitest";
import { addedByPerson, buildChecklist, checklistSummary, collectReports, ruleStatus, statusLine } from "../../components/panels/checklist";
import type { AgentOut, FindingOut, RuleListOut, RuleOut, RunReport } from "../../lib/api/types";

function rule(id: string, extra: Partial<RuleOut> = {}): RuleOut {
  return {
    id,
    rule_list_id: "list",
    key: `arch-core.${id}`,
    text: `Rule ${id}`,
    kind: "lookup",
    interpretation: "",
    enabled: true,
    confirmed: true,
    dry_run_count: null,
    source: "built_in",
    source_document_name: null,
    source_page: null,
    source_quote: null,
    ...extra,
  };
}

type ReportRule = NonNullable<RunReport["rules"]>[number];
function line(ruleId: string, status: ReportRule["status"], extra: Partial<ReportRule> = {}): ReportRule {
  return { rule_id: ruleId, rule_key: `arch-core.${ruleId}`, rule_text: null, agent_id: "architecture", kind: "lookup", status, passed: 0, flagged: 0, not_applicable: 0, not_completed: 0, ...extra };
}

function report(runId: string, startedAt: string, rules: ReportRule[], extra: Partial<RunReport> = {}): RunReport {
  return {
    run_id: runId,
    kind: "review",
    status: "finished",
    started_at: startedAt,
    finished_at: startedAt,
    duration_s: 1,
    agents: [],
    models: [],
    not_completed: [],
    not_run: [],
    scope_statement: "",
    rules,
    ...extra,
  };
}

function issue(id: string, n: number, ruleId: string | null, extra: Partial<FindingOut> = {}): FindingOut {
  return { id, number: n, rule_id: ruleId, status: "open", author_kind: "agent", author_id: "architecture", title: `Issue ${n}`, evidence: [], ...extra } as FindingOut;
}

const agents: AgentOut[] = [
  { id: "coordinator", name: "Coordinator", role: "", colour: "#7c3aed", rule_count: 0, kind: "chat" },
  { id: "architecture", name: "Architecture agent", role: "", colour: "#0891b2", rule_count: 3, kind: "reviewer" },
  { id: "cross-discipline", name: "Cross-discipline check", role: "", colour: "#db2777", rule_count: 0, kind: "reviewer" },
];

describe("ruleStatus", () => {
  it("reads the status from the run report", () => {
    const r = report("run1", "2025-12-14T00:00:00Z", [line("a", "passed", { passed: 5 }), line("b", "flagged", { flagged: 2 }), line("c", "not_applicable"), line("d", "not_completed")], {
      not_completed: [{ rule_key: "arch-core.d", sheet_number: "A-101", reason: "model service offline" }],
    });
    expect(ruleStatus(rule("a"), [r], [])).toMatchObject({ status: "passed", reason: null });
    expect(ruleStatus(rule("b"), [r], [])).toMatchObject({ status: "issues" });
    expect(ruleStatus(rule("c"), [r], [])).toMatchObject({ status: "not_applicable" });
    expect(ruleStatus(rule("d"), [r], [])).toMatchObject({ status: "not_completed", reason: "model service offline" });
  });

  it("says not run when no report covers the rule, so nothing unchecked looks clean", () => {
    expect(ruleStatus(rule("a"), [], [])).toEqual({ status: "not_run", reason: null, result: null });
    expect(ruleStatus(rule("a"), [report("run1", "2025-12-14T00:00:00Z", [line("other", "passed")])], [])).toMatchObject({ status: "not_run" });
  });

  it("carries the reason a rule was not run", () => {
    const r = report("run1", "2025-12-14T00:00:00Z", [line("a", "not_run")], { not_run: [{ rule_key: "arch-core.a", reason: "no sheet in scope" }] });
    expect(ruleStatus(rule("a"), [r], [])).toMatchObject({ status: "not_run", reason: "no sheet in scope" });
  });

  it("uses the newest report that covers the rule", () => {
    // The latest run left this reviewer out; the one before it still tells us about the rule.
    const newest = report("run2", "2025-12-15T00:00:00Z", [line("other", "passed")]);
    const older = report("run1", "2025-12-14T00:00:00Z", [line("a", "passed")]);
    expect(ruleStatus(rule("a"), [newest, older], [])).toMatchObject({ status: "passed" });
  });

  it("puts unconfirmed and switched-off rules ahead of any run result", () => {
    const r = report("run1", "2025-12-14T00:00:00Z", [line("a", "passed")]);
    expect(ruleStatus(rule("a", { confirmed: false }), [r], []).status).toBe("unconfirmed");
    expect(ruleStatus(rule("a", { enabled: false }), [r], []).status).toBe("off");
  });

  it("still shows open issues when no report is at hand (after a reload)", () => {
    expect(ruleStatus(rule("a"), [], [issue("f1", 1, "a")]).status).toBe("issues");
    expect(ruleStatus(rule("a"), [], [issue("f1", 1, "a", { status: "resolved" })]).status).toBe("not_run");
  });
});

describe("buildChecklist", () => {
  const lists: RuleListOut[] = [{ id: "list", key: "arch-core", name: "Architecture core checks", agent_id: "architecture", source: "built_in", rules: [rule("a"), rule("b"), rule("c", { kind: "judged" })] }];
  const run1 = report("run1", "2025-12-14T00:00:00Z", [line("a", "passed", { passed: 5 }), line("b", "flagged", { flagged: 2 }), line("c", "not_completed", { not_completed: 3 })], {
    not_completed: [{ rule_key: "arch-core.c", sheet_number: "A-101", reason: "model service offline" }],
    not_run: [{ rule_key: "cross-discipline.compare", reason: "no sheet in scope has a newer revision" }],
  });
  const findings = [issue("f2", 2, "b", { status: "resolved" }), issue("f1", 1, "b"), issue("f9", 9, null, { author_id: "cross-discipline" }), issue("p1", 3, null, { author_kind: "user", author_id: "v1" })];

  it("groups rules by reviewer, nests each rule's issues by number, and keeps rule-less issues with their agent", () => {
    const groups = buildChecklist(lists, agents, [run1], findings);
    expect(groups.map((g) => [g.agentId, g.name, g.rules.length])).toEqual([
      ["architecture", "Architecture agent", 3],
      ["cross-discipline", "Cross-discipline check", 0],
    ]);
    const [a, b, c] = groups[0].rules;
    expect([a.status, b.status, c.status]).toEqual(["passed", "issues", "not_completed"]);
    expect(b.issues.map((f) => f.id)).toEqual(["f1", "f2"]);
    expect([b.issueCount, b.openCount]).toEqual([2, 1]);
    expect(groups[1].otherIssues.map((f) => f.id)).toEqual(["f9"]);
    expect(groups[1].notes).toEqual(["no sheet in scope has a newer revision"]);
  });

  it("falls back to the run's flagged count before the issues have loaded", () => {
    const b = buildChecklist(lists, agents, [run1], [])[0].rules[1];
    expect([b.status, b.issueCount, b.openCount]).toEqual(["issues", 2, 0]);
  });

  it("summarises and words each status", () => {
    const groups = buildChecklist(lists, agents, [run1], findings);
    expect(checklistSummary(groups)).toMatchObject({ total: 3, passed: 1, issues: 1, notCompleted: 1, notRun: 0 });
    expect(groups[0].rules.map(statusLine)).toEqual(["Passed, 5 checks", "2 issues, 1 open", "Not completed: needs a model"]);
    const fresh = buildChecklist(lists, agents, [], []);
    expect(fresh[0].rules.map(statusLine)).toEqual(["Not run yet", "Not run yet", "Not run yet"]);
    expect(checklistSummary(fresh).notRun).toBe(3);
  });

  it("lists a rule list whose agent is not among the reviewers", () => {
    const groups = buildChecklist([{ ...lists[0], agent_id: "mystery" }], agents, [], []);
    expect(groups.map((g) => g.agentId)).toEqual(["architecture", "cross-discipline", "mystery"]);
  });
});

describe("collectReports", () => {
  it("merges this session's reports with the stored one, newest first, once each", () => {
    const a = report("run1", "2025-12-14T00:00:00Z", []);
    const b = report("run2", "2025-12-15T00:00:00Z", []);
    expect(collectReports([a, b], b).map((r) => r.run_id)).toEqual(["run2", "run1"]);
    expect(collectReports([], null)).toEqual([]);
  });

  it("prefers the copy of a run that lists its rules", () => {
    const streamed = { ...report("run1", "2025-12-14T00:00:00Z", []), rules: undefined };
    const stored = report("run1", "2025-12-14T00:00:00Z", [line("a", "passed")]);
    expect(collectReports([streamed], stored)[0].rules).toHaveLength(1);
  });
});

describe("addedByPerson", () => {
  it("spots a rule a person added, even in a built-in list", () => {
    // The API reports the list's source, so the key tells them apart.
    expect(addedByPerson(rule("x", { key: "arch-core.user-11", source: "built_in" }))).toBe(true);
    expect(addedByPerson(rule("x", { key: "mine.1", source: "user" }))).toBe(true);
    expect(addedByPerson(rule("x", { key: "arch-core.title-scale", source: "built_in" }))).toBe(false);
    expect(addedByPerson(rule("x", { key: "company-f0c29023.3", source: "company_document" }))).toBe(false);
  });
});
