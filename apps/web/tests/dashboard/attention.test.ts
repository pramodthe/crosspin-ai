import { describe, expect, it } from "vitest";
import { attentionGroups, attentionHeadline, noisySentence, type AttentionIssue } from "../../components/dashboard/derive";

function issue(over: Partial<AttentionIssue>): AttentionIssue {
  return {
    id: "f1",
    projectId: "p1",
    projectName: "12 Example Street",
    number: 1,
    title: "D4 has no schedule row",
    authorKind: "agent",
    authorId: "architecture",
    authorName: "Architecture agent",
    colour: "#0891b2",
    sheet: "A-101",
    sheetTitle: "Ground floor plan",
    createdAt: "2025-12-15T09:00:00Z",
    ...over,
  };
}

describe("attentionGroups: open issues by sheet, newest first", () => {
  it("groups by project and sheet, newest issue first within a group", () => {
    const groups = attentionGroups([
      issue({ id: "a", number: 1, createdAt: "2025-12-15T09:00:00Z" }),
      issue({ id: "b", number: 2, createdAt: "2025-12-15T10:00:00Z" }),
      issue({ id: "c", number: 3, sheet: "A-501", createdAt: "2025-12-14T09:00:00Z" }),
    ]);
    expect(groups.map((g) => g.sheet)).toEqual(["A-101", "A-501"]);
    expect(groups[0].issues.map((i) => i.id)).toEqual(["b", "a"]);
  });

  it("orders groups by their newest issue", () => {
    const groups = attentionGroups([issue({ id: "a", sheet: "A-101", createdAt: "2025-12-13T09:00:00Z" }), issue({ id: "b", sheet: "S-101", createdAt: "2025-12-15T09:00:00Z" })]);
    expect(groups.map((g) => g.sheet)).toEqual(["S-101", "A-101"]);
  });

  it("keeps the same sheet number in two projects apart", () => {
    const groups = attentionGroups([issue({ id: "a" }), issue({ id: "b", projectId: "p2", projectName: "4 Hill Rd" })]);
    expect(groups).toHaveLength(2);
    expect(new Set(groups.map((g) => g.projectId))).toEqual(new Set(["p1", "p2"]));
  });

  it("puts issues with nothing to point at last among equals", () => {
    const at = "2025-12-15T09:00:00Z";
    const groups = attentionGroups([issue({ id: "a", sheet: null, sheetTitle: null, createdAt: at }), issue({ id: "b", sheet: "A-101", createdAt: at })]);
    expect(groups.map((g) => g.sheet)).toEqual(["A-101", null]);
  });

  it("returns nothing for no issues", () => {
    expect(attentionGroups([])).toEqual([]);
  });
});

describe("attentionHeadline", () => {
  it("counts issues and sheets", () => {
    const groups = attentionGroups([issue({ id: "a" }), issue({ id: "b" }), issue({ id: "c", sheet: "A-501" })]);
    expect(attentionHeadline(groups)).toBe("3 open issues on 2 sheets");
  });

  it("writes the singular", () => {
    expect(attentionHeadline(attentionGroups([issue({})]))).toBe("1 open issue on 1 sheet");
  });

  it("does not count a missing sheet as a sheet", () => {
    expect(attentionHeadline(attentionGroups([issue({ sheet: null })]))).toBe("1 open issue");
  });

  it("says when nothing is open", () => {
    expect(attentionHeadline([])).toBe("No open issues");
  });
});

describe("noisySentence", () => {
  it("says how often a noisy rule was dismissed", () => {
    expect(noisySentence({ raised: 5, dismissed: 4, thumbs_up: 0, thumbs_down: 0 })).toBe("Dismissed 4 of 5 times");
  });

  it("adds thumbs down", () => {
    expect(noisySentence({ raised: 6, dismissed: 4, thumbs_up: 1, thumbs_down: 3 })).toBe("Dismissed 4 of 6 times, 3 thumbs down");
  });

  it("is null for a rule that is not noisy", () => {
    expect(noisySentence({ raised: 9, dismissed: 1, thumbs_up: 2, thumbs_down: 0 })).toBeNull();
  });
});
