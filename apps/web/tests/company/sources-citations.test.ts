import { describe, expect, it } from "vitest";
import { citationPlace, companyCitation, findingCitation, isCompanyHit, locateLine, splitCitations, type RequirementCitation } from "../../components/company/citation-model";
import { groupSources, sourcesInUse, sourcesSummary, splitSources, withSourceEnabled } from "../../components/company/sources-model";
import { isCompanyRule, ruleStatus, statusLine, type ChecklistRule } from "../../components/panels/checklist";
import type { KnowledgeHit, ProjectCompanySource, RuleOut } from "../../lib/api/types";

const source = (id: string, over: Partial<ProjectCompanySource> = {}): ProjectCompanySource =>
  ({ id, workspace_id: "w1", project_id: null, file_name: `${id}.md`, kind: "standard", status: "ready", enabled: true, ...over }) as ProjectCompanySource;

describe("company sources in a project (opt-out)", () => {
  const list = [source("qa"), source("windows", { kind: "spreadsheet", enabled: false }), source("notes", { status: "reading" }), source("brief", { project_id: "p1" }), source("other", { project_id: "p2" })];

  it("splits company-wide sources from this project's own uploads", () => {
    const { company, ownUploads } = splitSources(list, "p1");
    expect(company.map((s) => s.id)).toEqual(["qa", "windows", "notes"]);
    expect(ownUploads.map((s) => s.id)).toEqual(["brief"]);
    expect(splitSources(undefined, "p1")).toEqual({ company: [], ownUploads: [] });
  });

  it("counts what the agents use: on and ready", () => {
    const { company } = splitSources(list, "p1");
    expect(sourcesInUse(company)).toBe(1);
    expect(sourcesSummary(company)).toBe("Company knowledge in use: 1 source (1 switched off)");
    expect(sourcesSummary([source("a"), source("b")])).toBe("Company knowledge in use: 2 sources");
    expect(sourcesSummary([])).toBe("No company knowledge yet");
  });

  it("groups the switches Requirements and Past reviews", () => {
    const groups = groupSources([source("qa"), source("review", { kind: "past_review", group: "past_reviews" }), source("old-notes", { kind: "past_project" }), source("spec", { kind: "specification" })]);
    expect(groups.requirements.map((s) => s.id)).toEqual(["qa", "spec"]);
    expect(groups.past_reviews.map((s) => s.id)).toEqual(["review", "old-notes"]);
  });

  it("moves the switch at once, leaving the rest alone", () => {
    const before = [source("qa"), source("windows")];
    const after = withSourceEnabled(before, "qa", false);
    expect(after.map((s) => [s.id, s.enabled])).toEqual([
      ["qa", false],
      ["windows", true],
    ]);
    expect(before[0].enabled).toBe(true);
    expect(withSourceEnabled(before, "missing", false)).toBe(before);
  });
});

describe("company rules in the checklist", () => {
  const rule = (over: Partial<RuleOut> = {}): RuleOut =>
    ({ id: "r1", rule_list_id: "l1", key: "company.qa-04", text: "Every window tag appears in the schedule", kind: "lookup", interpretation: "", enabled: true, confirmed: true, dry_run_count: null, source: "company_document", source_document_name: "qa.md", source_page: 1, source_quote: null, ...over }) as RuleOut;

  it("tells a company rule from a project rule, by the rule or its list", () => {
    expect(isCompanyRule(rule({ scope: "company" }))).toBe(true);
    expect(isCompanyRule(rule({ scope: "project" }))).toBe(false);
    expect(isCompanyRule(rule(), { scope: "company" })).toBe(true);
    expect(isCompanyRule(rule())).toBe(false);
  });

  it("shows a company rule whose document is switched off here as off, saying why", () => {
    const r = rule({ scope: "company", source_enabled: false });
    const s = ruleStatus(r, [], []);
    expect(s.status).toBe("off");
    const item = { rule: r, listName: "Office QA", status: s.status, issues: [], openCount: 0, issueCount: 0, reason: s.reason, result: null } as ChecklistRule;
    expect(statusLine(item)).toMatch(/switched off for this project/);
    expect(ruleStatus(rule({ scope: "company", source_enabled: true }), [], []).status).toBe("not_run");
  });
});

describe("company citations", () => {
  const base: KnowledgeHit = { chunk_id: "c", source_kind: "company_document", source_id: "doc1", title: "qa.md, line 5", text: "qa.md, line 5: Every window tag shall appear in the window schedule.", score: 0.9, via: "hybrid", path: [], project_id: null, project_name: null, sheet_revision_id: null, sheet_number: null, bbox_pt: null, meta: { file_name: "qa.md", page: 1, line: 5 } };

  it("reads a requirement passage: file, page, line and the quote without the index's prefix", () => {
    expect(companyCitation(base)).toEqual({ kind: "requirement", documentId: "doc1", fileName: "qa.md", page: 1, line: 5, quote: "Every window tag shall appear in the window schedule.", title: null, label: null });
  });

  it("reads an index entry as a requirement with its name, and nothing about confirmation", () => {
    const hit: KnowledgeHit = {
      ...base,
      chunk_id: "entity:e9",
      source_kind: "company_entity",
      source_id: "e9",
      title: "Window tags in schedule (requirement)",
      text: "Every window tag shall appear in the window schedule.",
      via: "graph",
      meta: { document_id: "qa", file_name: "office-qa-checklist.md", page: 1, line: 7, entity_type: "requirement", status: "proposed", confirmed: false },
    };
    const c = companyCitation(hit)!;
    expect(c).toEqual({ kind: "requirement", documentId: "qa", fileName: "office-qa-checklist.md", page: 1, line: 7, quote: "Every window tag shall appear in the window schedule.", title: "Window tags in schedule", label: null });
    expect(c).not.toHaveProperty("unconfirmed");
  });

  it("reads a past review comment from the search as Raised before", () => {
    const hit: KnowledgeHit = {
      ...base,
      chunk_id: "rc1",
      source_kind: "review_comment",
      source_id: "c7",
      title: "Certifier comment on A-501",
      text: "W5 not shown in window schedule. Provide schedule entry.",
      meta: { comment_id: "c7", document_id: "d9", file_name: "certifier-review-3-ridge-lane.pdf", page: 3, sheet_number: "A-501", project_name: "3 Ridge Lane", reviewer: "Sample Building Surveying (made-up)", reviewer_role: "certifier", pattern_id: "p1" },
    };
    expect(companyCitation(hit)).toEqual({
      kind: "review_comment",
      commentId: "c7",
      documentId: "d9",
      fileName: "certifier-review-3-ridge-lane.pdf",
      page: 3,
      sheetNumber: "A-501",
      projectName: "3 Ridge Lane",
      reviewer: "Sample Building Surveying (made-up)",
      reviewerRole: "certifier",
      text: "W5 not shown in window schedule. Provide schedule entry.",
      patternId: "p1",
      patternTitle: null,
    });
    // Without a comment id in meta, the hit's own id is the comment.
    expect(companyCitation({ ...hit, meta: { ...hit.meta, comment_id: undefined } })).toMatchObject({ commentId: "c7" });
  });

  it("ignores hits that are not from company knowledge", () => {
    expect(isCompanyHit({ source_kind: "element" })).toBe(false);
    expect(isCompanyHit({ source_kind: "review_comment" })).toBe(true);
    expect(companyCitation({ ...base, source_kind: "lesson" })).toBeNull();
  });

  it("reads both kinds stored with an issue and splits them", () => {
    const requirement = findingCitation({ source_kind: "company_entity", entity_id: "e1", entity_type: "requirement", name: "Window tags in schedule", document_id: "qa", document: "office-qa-checklist.md", page: 1, line: 7, quote: "Every window tag shall appear in the window schedule." });
    expect(requirement).toMatchObject({ kind: "requirement", title: "Window tags in schedule", fileName: "office-qa-checklist.md", line: 7 });
    expect(citationPlace(requirement as RequirementCitation)).toBe("office-qa-checklist.md, page 1, line 7");
    expect(citationPlace({ fileName: "certifier-requirements.pdf", page: 2, line: 4, label: "Certifier requirements, item 4.2" })).toBe("Certifier requirements, item 4.2");

    const raised = findingCitation({ source_kind: "review_comment", comment_id: "c7", document_id: "d9", file_name: "certifier-review-3-ridge-lane.pdf", page: 3, sheet_number: "A-501", project_name: "3 Ridge Lane", reviewer: "Sample Building Surveying (made-up)", reviewer_role: "certifier", text: "W5 not shown in window schedule.", pattern_id: "p1", pattern_title: "Tags missing from the schedule" });
    expect(raised).toMatchObject({ kind: "review_comment", commentId: "c7", sheetNumber: "A-501", reviewerRole: "certifier", patternTitle: "Tags missing from the schedule" });

    const empty = findingCitation({ source_kind: "review_comment", comment_id: "c8" });
    const { raisedBefore, requirements } = splitCitations([raised, requirement, empty, findingCitation({})]);
    expect(raisedBefore).toEqual([raised]);
    expect(requirements).toEqual([requirement]);
  });

  it("finds the cited line on the page, by number or by the quote", () => {
    const lines = ["# QA", "1. Every sheet shall show the date.", "2. Every window tag shall appear in the window schedule."];
    expect(locateLine(lines, 3, "Every window tag shall appear")).toBe(2);
    expect(locateLine(lines, 1, "Every window tag shall appear")).toBe(2);
    expect(locateLine(lines, 2, null)).toBe(1);
    expect(locateLine(lines, null, "every SHEET shall show")).toBe(1);
    expect(locateLine(lines, 9, "nowhere")).toBe(-1);
  });
});
