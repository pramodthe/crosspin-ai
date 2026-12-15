import { describe, expect, it, vi } from "vitest";
import { applyTriage, runTriage, triageBody } from "../../components/issues/triage";
import { authorKey, filterIssues } from "../../components/issues/issue-filters";
import { describeChange } from "../../components/panels/changes-utils";
import { formatWhen, sheetTitle } from "../../components/panels/project-utils";
import type { ElementChange, FindingOut } from "../../lib/api/types";

function issue(extra: Partial<FindingOut> = {}): FindingOut {
  return {
    id: "f1",
    number: 12,
    title: "D4 has no schedule row",
    status: "open",
    status_by: null,
    status_at: null,
    assignee: null,
    feedback: null,
    author_kind: "agent",
    author_id: "architecture",
    author_name: "Architecture agent",
    rule_id: "r1",
    low_confidence: false,
    evidence: [],
    ...extra,
  } as FindingOut;
}

describe("issue card triage: the request sent to api.patchFinding", () => {
  function deps(patch = vi.fn(async (_id: string, body: object) => ({ ...issue(), ...body }) as FindingOut)) {
    return { patchFinding: patch, writeFinding: vi.fn(), now: () => "2025-12-14T10:42:00.000Z" };
  }

  it("Resolve sends the status with who did it", async () => {
    const d = deps();
    await runTriage(issue(), { type: "status", status: "resolved" }, "Sam Drafter", d);
    expect(d.patchFinding).toHaveBeenCalledWith("f1", { status: "resolved", status_by: "Sam Drafter" });
  });

  it("Dismiss, ignore this one: no rule change", async () => {
    const d = deps();
    await runTriage(issue(), { type: "status", status: "dismissed" }, "Sam Drafter", d);
    expect(d.patchFinding).toHaveBeenCalledWith("f1", { status: "dismissed", status_by: "Sam Drafter" });
  });

  it("Dismiss, stop checking this rule: also disables the rule", async () => {
    const d = deps();
    await runTriage(issue(), { type: "status", status: "dismissed", disableRule: true }, "Sam Drafter", d);
    expect(d.patchFinding).toHaveBeenCalledWith("f1", { status: "dismissed", status_by: "Sam Drafter", disable_rule: true });
  });

  it("Reopen sends open", async () => {
    const d = deps();
    await runTriage(issue({ status: "resolved" }), { type: "status", status: "open" }, "Sam Drafter", d);
    expect(d.patchFinding).toHaveBeenCalledWith("f1", { status: "open", status_by: "Sam Drafter" });
  });

  it("Assign sends only the assignee, trimmed; Clear sends an empty string", async () => {
    const d = deps();
    await runTriage(issue(), { type: "assign", assignee: " Structural engineer " }, "Sam Drafter", d);
    expect(d.patchFinding).toHaveBeenLastCalledWith("f1", { assignee: "Structural engineer" });
    await runTriage(issue({ assignee: "Builder" }), { type: "assign", assignee: "" }, "Sam Drafter", d);
    expect(d.patchFinding).toHaveBeenLastCalledWith("f1", { assignee: "" });
  });

  it("Thumbs send the feedback; pressing the one already set clears it", async () => {
    const d = deps();
    await runTriage(issue(), { type: "feedback", value: "up" }, "Sam Drafter", d);
    expect(d.patchFinding).toHaveBeenLastCalledWith("f1", { feedback: "up" });
    await runTriage(issue({ feedback: "up" }), { type: "feedback", value: "up" }, "Sam Drafter", d);
    expect(d.patchFinding).toHaveBeenLastCalledWith("f1", { feedback: "" });
    await runTriage(issue({ feedback: "up" }), { type: "feedback", value: "down" }, "Sam Drafter", d);
    expect(d.patchFinding).toHaveBeenLastCalledWith("f1", { feedback: "down" });
  });

  it("shows the change at once, then the server's copy", async () => {
    const saved = issue({ status: "resolved", status_by: "Sam Drafter", status_at: "2025-12-14T10:42:03Z" });
    const d = deps(vi.fn(async () => saved));
    const result = await runTriage(issue(), { type: "status", status: "resolved" }, "Sam Drafter", d);
    expect(d.writeFinding.mock.calls.map(([f]) => [f.status, f.status_by, f.status_at])).toEqual([
      ["resolved", "Sam Drafter", "2025-12-14T10:42:00.000Z"],
      ["resolved", "Sam Drafter", "2025-12-14T10:42:03Z"],
    ]);
    expect(result).toBe(saved);
  });

  it("puts the issue back and rethrows when the server refuses", async () => {
    const before = issue();
    const d = deps(
      vi.fn(async () => {
        throw new Error("Finding not found");
      }),
    );
    await expect(runTriage(before, { type: "assign", assignee: "Architect" }, "Sam Drafter", d)).rejects.toThrow("Finding not found");
    expect(d.writeFinding.mock.calls.map(([f]) => f.assignee)).toEqual(["Architect", null]);
    expect(d.writeFinding.mock.calls[1][0]).toBe(before);
  });

  it("builds bodies and optimistic copies without touching other fields", () => {
    expect(triageBody(issue(), { type: "feedback", value: "down" }, "Sam")).toEqual({ feedback: "down" });
    const next = applyTriage(issue({ assignee: "Builder", feedback: "up" }), { assignee: "" }, "now");
    expect([next.assignee, next.feedback, next.status, next.status_at]).toEqual([null, "up", "open", null]);
  });
});

describe("filterIssues", () => {
  const all = [
    issue({ id: "a", number: 3 }),
    issue({ id: "b", number: 1, status: "resolved" }),
    issue({ id: "c", number: 2, low_confidence: true }),
    issue({ id: "d", number: null, author_kind: "user", author_id: "v1", author_name: "Sam Drafter" }),
  ];

  it("filters by status and hides low confidence unless asked, lowest number first", () => {
    expect(filterIssues(all, { status: "open", authors: [], showLowConfidence: false }).map((f) => f.id)).toEqual(["a", "d"]);
    expect(filterIssues(all, { status: "open", authors: [], showLowConfidence: true }).map((f) => f.id)).toEqual(["c", "a", "d"]);
    expect(filterIssues(all, { status: "all", authors: [], showLowConfidence: false }).map((f) => f.id)).toEqual(["b", "a", "d"]);
  });

  it("filters by who raised the issue", () => {
    expect(authorKey(all[3])).toBe("person:Sam Drafter");
    expect(filterIssues(all, { status: "all", authors: ["person:Sam Drafter"], showLowConfidence: true }).map((f) => f.id)).toEqual(["d"]);
    expect(filterIssues(all, { status: "all", authors: ["agent:architecture"], showLowConfidence: true }).map((f) => f.id)).toEqual(["b", "c", "a"]);
  });

  it("keeps the selected issue in the list after it stops matching", () => {
    expect(filterIssues(all, { status: "open", authors: [], showLowConfidence: false, keepId: "b" }).map((f) => f.id)).toEqual(["b", "a", "d"]);
  });
});

describe("wording helpers", () => {
  const change = (extra: Partial<ElementChange>): ElementChange => ({ kind: "changed", element_type: "dimension", tag: null, new_element_id: null, old_element_id: null, changed_attributes: {}, bbox_pt: [0, 0, 1, 1], description: "", related_tag: null, ...extra });

  it("splits a change into what changed and its old and new values", () => {
    expect(describeChange(change({ description: "Dimension of W3: 1200 -> 1800", changed_attributes: { value_mm: [1200, 1800] } }))).toEqual({ what: "Dimension of W3", values: [["1200", "1800"]] });
    expect(describeChange(change({ description: "W3 width_mm 1200 -> 1800", element_type: "schedule_row", tag: "W3", changed_attributes: { width_mm: [1200, 1800] } }))).toEqual({ what: "W3 width", values: [["1200", "1800"]] });
    expect(describeChange(change({ description: "", element_type: "schedule_row", tag: "D2", changed_attributes: { width_mm: [820, null] } }))).toEqual({ what: "D2 width", values: [["820", "none"]] });
    expect(describeChange(change({ kind: "removed", description: "", element_type: "tag", tag: null }))).toEqual({ what: "Tag", values: [] });
  });

  it("writes drawing titles in sentence case and leaves mixed case alone", () => {
    expect(sheetTitle("GROUND FLOOR PLAN")).toBe("Ground floor plan");
    expect(sheetTitle("WINDOW AND DOOR SCHEDULE")).toBe("Window and door schedule");
    expect(sheetTitle("LEVEL 2 RCP")).toBe("Level 2 RCP");
    expect(sheetTitle("Site plan")).toBe("Site plan");
    expect(sheetTitle(null)).toBe("");
  });

  it("formats times as 14 Nov, 10:42 am", () => {
    expect(formatWhen("2025-11-14T10:42:00")).toBe("14 Nov, 10:42 am");
    expect(formatWhen("2025-11-14T15:05:00")).toBe("14 Nov, 3:05 pm");
    expect(formatWhen("not a date")).toBe("");
    expect(formatWhen(null)).toBe("");
  });
});
