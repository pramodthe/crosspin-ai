import { describe, expect, it } from "vitest";
import {
  bucketLabel,
  bucketSeries,
  dayLabel,
  fillDays,
  formatCount,
  isEmptyDashboard,
  isNoisyRule,
  labelIndexes,
  niceTicks,
  noisyReason,
  plural,
  ruleLabel,
  sortRules,
  splitWidths,
  type RuleQuality,
} from "../../components/dashboard/derive";
import type { Dashboard, DashboardTotals } from "../../lib/api/types";

const rule = (key: string, raised: number, dismissed: number, up = 0, down = 0, resolved = 0): RuleQuality => ({
  rule_key: key,
  rule_text: null,
  agent_id: "architecture",
  raised,
  resolved,
  dismissed,
  thumbs_up: up,
  thumbs_down: down,
});

const totals = (over: Partial<DashboardTotals> = {}): DashboardTotals => ({
  projects: 2,
  sheets: 5,
  sheet_revisions: 7,
  elements: 312,
  links: 40,
  issues_open: 9,
  issues_resolved: 3,
  issues_dismissed: 1,
  reviews: 4,
  knowledge_chunks: 12940,
  lessons: 2,
  company_documents: 1,
  notices_drafted: 1,
  notices_approved: 0,
  ...over,
});

describe("noisy rules", () => {
  it("flags a rule when half or more of what it raised was dismissed", () => {
    expect(noisyReason(rule("a", 6, 4))).toBe("4 of 6 dismissed");
    expect(isNoisyRule(rule("a", 4, 2))).toBe(true);
    expect(isNoisyRule(rule("a", 2, 2))).toBe(true);
  });

  it("does not flag a single dismissal or a small share", () => {
    expect(isNoisyRule(rule("a", 1, 1))).toBe(false);
    expect(isNoisyRule(rule("a", 9, 2))).toBe(false);
    expect(noisyReason(rule("a", 0, 0))).toBeNull();
  });

  it("flags a rule with two or more thumbs down that outnumber thumbs up", () => {
    expect(noisyReason(rule("a", 8, 0, 1, 3))).toBe("3 thumbs down");
    expect(isNoisyRule(rule("a", 8, 0, 3, 3))).toBe(false);
    expect(isNoisyRule(rule("a", 8, 0, 0, 1))).toBe(false);
  });

  it("gives both reasons when both apply", () => {
    expect(noisyReason(rule("a", 6, 4, 0, 2))).toBe("4 of 6 dismissed, 2 thumbs down");
  });

  it("sorts noisy rules first, then by issues raised, without changing the input", () => {
    const input = [rule("quiet-big", 12, 1), rule("noisy-small", 3, 2), rule("quiet-small", 2, 0), rule("noisy-big", 8, 5)];
    expect(sortRules(input).map((r) => r.rule_key)).toEqual(["noisy-big", "noisy-small", "quiet-big", "quiet-small"]);
    expect(input[0].rule_key).toBe("quiet-big");
  });

  it("names a rule by its text, else by its key in words", () => {
    expect(ruleLabel({ rule_key: "k", rule_text: " Every tag has a schedule row. " })).toBe("Every tag has a schedule row.");
    expect(ruleLabel({ rule_key: "tags_have_schedule_rows", rule_text: null })).toBe("Tags have schedule rows");
    expect(ruleLabel({ rule_key: "", rule_text: "" })).toBe("Unnamed rule");
  });
});

describe("formatCount", () => {
  it("writes counts in full below ten thousand", () => {
    expect(formatCount(0)).toBe("0");
    expect(formatCount(999)).toBe("999");
    expect(formatCount(1284)).toBe("1,284");
    expect(formatCount(9999)).toBe("9,999");
  });

  it("goes compact from ten thousand", () => {
    expect(formatCount(10_000)).toBe("10K");
    expect(formatCount(12_940)).toBe("12.9K");
    expect(formatCount(128_400)).toBe("128K");
    expect(formatCount(999_960)).toBe("1M");
    expect(formatCount(4_200_000)).toBe("4.2M");
    expect(formatCount(2_500_000_000)).toBe("2.5B");
  });

  it("treats a missing value as zero", () => {
    expect(formatCount(null)).toBe("0");
    expect(formatCount(undefined)).toBe("0");
    expect(formatCount(Number.NaN)).toBe("0");
  });

  it("picks the right noun", () => {
    expect(plural(1, "issue")).toBe("1 issue");
    expect(plural(0, "issue")).toBe("0 issues");
    expect(plural(12940, "entry", "entries")).toBe("12.9K entries");
  });
});

describe("fillDays", () => {
  it("returns one entry per day, adding zeros for the days the API left out", () => {
    const out = fillDays(
      [
        { date: "2025-12-10", raised: 9, resolved: 0 },
        { date: "2025-12-13", raised: 1, resolved: 3 },
      ],
      7,
      "2025-12-14T03:10:00Z",
    );
    expect(out.map((d) => d.date)).toEqual(["2025-12-08", "2025-12-09", "2025-12-10", "2025-12-11", "2025-12-12", "2025-12-13", "2025-12-14"]);
    expect(out.map((d) => d.raised)).toEqual([0, 0, 9, 0, 0, 1, 0]);
    expect(out.map((d) => d.resolved)).toEqual([0, 0, 0, 0, 0, 3, 0]);
  });

  it("fills an empty series with zeros up to the end day", () => {
    const out = fillDays([], 30, "2025-12-14T00:00:00Z");
    expect(out).toHaveLength(30);
    expect(out[0].date).toBe("2025-11-15");
    expect(out[29]).toEqual({ date: "2025-12-14", raised: 0, resolved: 0 });
  });

  it("crosses month and year ends", () => {
    const out = fillDays([{ date: "2026-01-01", raised: 2, resolved: 0 }], 3, "2026-01-01");
    expect(out.map((d) => d.date)).toEqual(["2025-12-30", "2025-12-31", "2026-01-01"]);
  });

  it("adds up a day listed twice and drops days before the range", () => {
    const out = fillDays(
      [
        { date: "2025-11-01", raised: 50, resolved: 50 },
        { date: "2025-12-14", raised: 1, resolved: 0 },
        { date: "2025-12-14T09:00:00", raised: 2, resolved: 1 },
      ],
      2,
      "2025-12-14",
    );
    expect(out).toEqual([
      { date: "2025-12-13", raised: 0, resolved: 0 },
      { date: "2025-12-14", raised: 3, resolved: 1 },
    ]);
  });

  it("ends on the newest day in the data when that is later than the end given", () => {
    const out = fillDays([{ date: "2025-12-15", raised: 4, resolved: 0 }], 2, "2025-12-14");
    expect(out.map((d) => d.date)).toEqual(["2025-12-14", "2025-12-15"]);
  });

  it("returns nothing for a range of no days or an unreadable end", () => {
    expect(fillDays([], 0, "2025-12-14")).toEqual([]);
    expect(fillDays([], 7, "")).toEqual([]);
  });
});

describe("bucketSeries", () => {
  it("keeps one bar a day for short ranges", () => {
    const filled = fillDays([{ date: "2025-12-14", raised: 2, resolved: 1 }], 30, "2025-12-14");
    const buckets = bucketSeries(filled);
    expect(buckets).toHaveLength(30);
    expect(buckets[29]).toEqual({ start: "2025-12-14", end: "2025-12-14", raised: 2, resolved: 1 });
  });

  it("groups ninety days into weeks counted back from the last day, keeping the totals", () => {
    const filled = fillDays(
      [
        { date: "2025-12-14", raised: 2, resolved: 1 },
        { date: "2025-12-08", raised: 5, resolved: 0 },
        { date: "2025-12-07", raised: 7, resolved: 4 },
      ],
      90,
      "2025-12-14",
    );
    const buckets = bucketSeries(filled);
    expect(buckets).toHaveLength(13);
    expect(buckets[12]).toEqual({ start: "2025-12-08", end: "2025-12-14", raised: 7, resolved: 1 });
    expect(buckets[11]).toMatchObject({ start: "2025-12-01", end: "2025-12-07", raised: 7, resolved: 4 });
    expect(buckets[0].start).toBe(filled[0].date);
    expect(buckets.reduce((n, b) => n + b.raised, 0)).toBe(14);
  });

  it("labels days and weeks", () => {
    expect(dayLabel("2025-11-14")).toBe("14 Nov");
    expect(dayLabel("nope")).toBe("");
    expect(bucketLabel({ start: "2025-11-14", end: "2025-11-14" })).toBe("14 Nov");
    expect(bucketLabel({ start: "2025-11-08", end: "2025-11-14" })).toBe("8 to 14 Nov");
    expect(bucketLabel({ start: "2025-10-29", end: "2025-11-05" })).toBe("29 Oct to 5 Nov");
  });
});

describe("axis helpers", () => {
  it("picks round ticks that cover the largest value", () => {
    expect(niceTicks(13)).toEqual([0, 5, 10, 15]);
    expect(niceTicks(3)).toEqual([0, 1, 2, 3]);
    expect(niceTicks(4)).toEqual([0, 1, 2, 3, 4]);
    expect(niceTicks(40)).toEqual([0, 10, 20, 30, 40]);
    expect(niceTicks(87)).toEqual([0, 50, 100]);
    expect(niceTicks(1)).toEqual([0, 1]);
  });

  it("still gives a scale when there is nothing to show", () => {
    expect(niceTicks(0)).toEqual([0, 1]);
  });

  it("only uses whole numbers", () => {
    for (const max of [1, 2, 3, 7, 9, 11, 26, 99, 140]) {
      const ticks = niceTicks(max);
      expect(ticks.every(Number.isInteger)).toBe(true);
      expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(max);
      expect(new Set(ticks).size).toBe(ticks.length);
    }
  });

  it("labels the newest bar and steps back evenly", () => {
    expect(labelIndexes(7, 7)).toEqual([0, 1, 2, 3, 4, 5, 6]);
    expect(labelIndexes(30, 6)).toEqual([4, 9, 14, 19, 24, 29]);
    expect(labelIndexes(13, 6)).toEqual([0, 3, 6, 9, 12]);
    expect(labelIndexes(0, 6)).toEqual([]);
  });
});

describe("splits", () => {
  it("sizes a bar against the largest row and shares it between its parts", () => {
    expect(splitWidths({ open: 5, resolved: 3, dismissed: 2 }, 20)).toEqual({ open: 25, resolved: 15, dismissed: 10 });
    expect(splitWidths({ open: 10, resolved: 0, dismissed: 0 }, 10)).toEqual({ open: 100, resolved: 0, dismissed: 0 });
  });

  it("draws nothing for an empty row", () => {
    expect(splitWidths({ open: 0, resolved: 0, dismissed: 0 }, 20)).toEqual({ open: 0, resolved: 0, dismissed: 0 });
    expect(splitWidths({ open: 1, resolved: 0, dismissed: 0 }, 0)).toEqual({ open: 0, resolved: 0, dismissed: 0 });
  });
});

describe("isEmptyDashboard", () => {
  const base = { scope: "workspace", generated_at: "", days: 30, issues_by_agent: [], issues_by_sheet: [], issues_by_rule: [], issues_over_time: [], reviews: [], model_usage: [] } as const;
  it("is empty with no issues, reviews or activity", () => {
    const d = { ...base, totals: totals({ issues_open: 0, issues_resolved: 0, issues_dismissed: 0, reviews: 0 }), activity: [] } as unknown as Dashboard;
    expect(isEmptyDashboard(d)).toBe(true);
  });
  it("is not empty once anything happened", () => {
    expect(isEmptyDashboard({ ...base, totals: totals(), activity: [] } as unknown as Dashboard)).toBe(false);
  });
});
