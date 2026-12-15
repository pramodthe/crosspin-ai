import { describe, expect, it } from "vitest";
import { bulkAction, checkPatch, checksCount, withAllChecks, withCheckEnabled } from "../../components/company/checks-model";
import { joinWords, patternSwitch, raisedPhrase, rolesPhrase, shownExamples, sortPatterns, withPatternCheck } from "../../components/company/patterns-model";
import type { RequirementCheck, ReviewCommentOut, ReviewPatternOut } from "../../lib/api/types";

const comment = (id: string, over: Partial<ReviewCommentOut> = {}): ReviewCommentOut => ({
  id,
  document_id: "d1",
  file_name: "certifier-review-3-ridge-lane.pdf",
  number: null,
  page: 1,
  sheet_number: "A-501",
  sheet_title: null,
  project_name: "3 Ridge Lane",
  rect: [10, 10, 50, 30],
  markup_kind: "cloud",
  reviewer: "Sample Building Surveying (made-up)",
  reviewer_role: "certifier",
  text: `Comment ${id}`,
  target_text: null,
  status_in_source: null,
  commented_at: null,
  pattern_id: "p1",
  ...over,
});

const pattern = (id: string, over: Partial<ReviewPatternOut> = {}): ReviewPatternOut => ({
  id,
  title: `Problem ${id}`,
  description: "",
  category: "schedule",
  comment_count: 1,
  project_count: 1,
  reviewer_roles: ["certifier"],
  check: { rule_id: `r-${id}`, kind: "lookup", enabled: true },
  examples: [],
  documents: [],
  ...over,
});

describe("what reviewers keep flagging: order and words", () => {
  it("puts the problems with most comments first, then more projects, then by title", () => {
    const list = [pattern("a", { comment_count: 2, title: "Zeta" }), pattern("b", { comment_count: 6 }), pattern("c", { comment_count: 2, project_count: 3 }), pattern("d", { comment_count: 2, title: "Alpha" })];
    expect(sortPatterns(list).map((p) => p.id)).toEqual(["b", "c", "d", "a"]);
    expect(list[0].id).toBe("a"); // a new array; the given one is left alone
    expect(sortPatterns(undefined)).toEqual([]);
  });

  it("says how often, by whom and on how many projects", () => {
    expect(raisedPhrase({ comment_count: 6, project_count: 3, reviewer_roles: ["certifier", "builder"] })).toBe("Raised 6 times, by the certifier and the builder, on 3 projects");
    expect(raisedPhrase({ comment_count: 1, project_count: 1, reviewer_roles: ["engineer"] })).toBe("Raised once, by the engineer, on one project");
    expect(raisedPhrase({ comment_count: 2, project_count: 0, reviewer_roles: [] })).toBe("Raised twice");
    expect(raisedPhrase({ comment_count: 4, project_count: 2, reviewer_roles: ["certifier", "engineer", "client"] })).toBe("Raised 4 times, by the certifier, the engineer and the client, on 2 projects");
  });

  it("names reviewers it does not know plainly, once each", () => {
    expect(rolesPhrase(["certifier", "certifier", "other"])).toBe("by the certifier and other reviewers");
    expect(rolesPhrase(["other"])).toBe("by a reviewer");
    expect(rolesPhrase(["consultant"])).toBe("by a consultant");
    expect(rolesPhrase(null)).toBe("");
    expect(joinWords(["a", "b", "c"])).toBe("a, b and c");
  });

  it("shows two example comments, from different reviewers when it can", () => {
    const examples = [comment("1"), comment("2"), comment("3", { reviewer: "Sample Builders (made-up)", reviewer_role: "builder" })];
    expect(shownExamples(examples).map((c) => c.id)).toEqual(["1", "3"]);
    expect(shownExamples([comment("1"), comment("2")]).map((c) => c.id)).toEqual(["1", "2"]);
    expect(shownExamples([comment("1")], 2).map((c) => c.id)).toEqual(["1"]);
    expect(shownExamples(undefined)).toEqual([]);
  });
});

describe("Check for this in every review", () => {
  it("runs a lookup check without a model", () => {
    const s = patternSwitch({ rule_id: "r1", kind: "lookup", enabled: true }, false);
    expect(s).toMatchObject({ available: true, on: true, waitsForModel: false });
    expect(s.note).toMatch(/with or without the AI model/);
  });

  it("says a judged check needs the model, plainly when it is not set up", () => {
    const offline = patternSwitch({ rule_id: "r2", kind: "judged", enabled: false }, false);
    expect(offline).toMatchObject({ available: true, on: false, waitsForModel: true });
    expect(offline.note).toMatch(/Needs the AI model, which is not set up here/);
    const online = patternSwitch({ rule_id: "r2", kind: "judged", enabled: true }, true);
    expect(online).toMatchObject({ on: true, waitsForModel: false });
    expect(online.note).toMatch(/runs only when the model is set up/);
    // While /health has not answered, nothing is claimed about the model.
    expect(patternSwitch({ rule_id: "r2", kind: "judged", enabled: false }, null).waitsForModel).toBe(false);
  });

  it("has no switch when no check could be made", () => {
    expect(patternSwitch(null, true)).toMatchObject({ available: false, on: false });
  });

  it("moves a problem's switch at once, leaving the rest alone", () => {
    const list = [pattern("a"), pattern("b", { check: null })];
    const after = withPatternCheck(list, "a", false);
    expect(after[0].check?.enabled).toBe(false);
    expect(list[0].check?.enabled).toBe(true);
    expect(withPatternCheck(list, "b", true)).toBe(list);
    expect(withPatternCheck(list, "missing", true)).toBe(list);
  });
});

describe("the checks of a requirements document", () => {
  const checks: RequirementCheck[] = [
    { rule_id: "r1", title: "Every window tag has a schedule row.", quote: "4.2 All windows shall be scheduled.", page: 2, line: 14, enabled: true },
    { rule_id: "r2", title: "Title blocks show the revision.", quote: "3.1 Revision in every title block.", page: 1, line: 9, enabled: false },
  ];

  it("counts them and how many are on", () => {
    expect(checksCount(checks)).toEqual({ found: 2, on: 1 });
    expect(checksCount(undefined)).toEqual({ found: 0, on: 0 });
  });

  it("moves one switch, or all of them, before the server answers", () => {
    expect(withCheckEnabled(checks, "r2", true).map((c) => c.enabled)).toEqual([true, true]);
    expect(checks[1].enabled).toBe(false);
    expect(withCheckEnabled(checks, "missing", true)).toBe(checks);
    expect(withAllChecks(checks, false).map((c) => c.enabled)).toEqual([false, false]);
  });

  it("confirms a check when it is switched on, since reviews skip unconfirmed rules", () => {
    expect(checkPatch(true)).toEqual({ enabled: true, confirmed: true });
    expect(checkPatch(false)).toEqual({ enabled: false });
  });

  it("offers Switch all on while any is off, Switch all off once all are on", () => {
    expect(bulkAction(checks)).toBe("on");
    expect(bulkAction(withAllChecks(checks, true))).toBe("off");
    expect(bulkAction([])).toBeNull();
  });
});
