/**
 * Values the dashboards derive from the API's `Dashboard` answer and the
 * projects' issues: which rules are noisy, how counts are written, the open
 * issues grouped for "What needs attention", the day-by-day series with every
 * day present, its weekly buckets for long ranges, and the axis ticks.
 *
 * Everything here is pure, so the charts and tables stay thin and the numbers
 * are tested without a browser.
 */
import type { Dashboard } from "@/lib/api/types";

export type RuleQuality = Dashboard["issues_by_rule"][number];
export type DayCount = Dashboard["issues_over_time"][number];

/** The time ranges the dashboards offer, in days. */
export const RANGES = [7, 30, 90] as const;
export type RangeDays = (typeof RANGES)[number];
export const DEFAULT_RANGE: RangeDays = 30;

// ---------------------------------------------------------------------------
// Rule quality
// ---------------------------------------------------------------------------

/**
 * Say why a rule counts as noisy, or null when it does not.
 *
 * A rule is noisy when people keep rejecting what it raises: at least two of
 * its issues were dismissed and they are half or more of all it raised, or it
 * has at least two thumbs down and more thumbs down than up.
 *
 * Args:
 *     rule: One row of `Dashboard.issues_by_rule`.
 *
 * Returns:
 *     The reason in words, e.g. "4 of 6 dismissed" or "4 of 6 dismissed, 3
 *     thumbs down". Null for a rule that is not noisy.
 */
export function noisyReason(rule: Pick<RuleQuality, "raised" | "dismissed" | "thumbs_up" | "thumbs_down">): string | null {
  const reasons: string[] = [];
  if (rule.dismissed >= 2 && rule.dismissed * 2 >= rule.raised) reasons.push(`${rule.dismissed} of ${rule.raised} dismissed`);
  if (rule.thumbs_down >= 2 && rule.thumbs_down > rule.thumbs_up) reasons.push(`${rule.thumbs_down} thumbs down`);
  return reasons.length ? reasons.join(", ") : null;
}

/** True when a rule's issues are mostly dismissed or thumbed down (see `noisyReason`). */
export function isNoisyRule(rule: Pick<RuleQuality, "raised" | "dismissed" | "thumbs_up" | "thumbs_down">): boolean {
  return noisyReason(rule) !== null;
}

/** Order rules for the quality table: noisy ones first, then most issues raised, then by key. Returns a new array. */
export function sortRules(rules: RuleQuality[]): RuleQuality[] {
  return rules.slice().sort((a, b) => Number(isNoisyRule(b)) - Number(isNoisyRule(a)) || b.raised - a.raised || a.rule_key.localeCompare(b.rule_key));
}

/**
 * Write a rule's name for a table row.
 *
 * Returns:
 *     The rule's text when the API has it, else its key in words, e.g.
 *     "tags_have_schedule_rows" becomes "Tags have schedule rows".
 */
export function ruleLabel(rule: Pick<RuleQuality, "rule_key" | "rule_text">): string {
  if (rule.rule_text && rule.rule_text.trim()) return rule.rule_text.trim();
  const words = rule.rule_key.replace(/[_.-]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Unnamed rule";
}

// ---------------------------------------------------------------------------
// Numbers
// ---------------------------------------------------------------------------

/**
 * Write a count for a tile or a table.
 *
 * Returns:
 *     The number in full below 10,000 ("1,284"), then compact with one
 *     decimal at most ("12.9K", "4.2M"). "0" for anything that is not a
 *     finite number.
 */
export function formatCount(n: number | null | undefined): string {
  if (typeof n !== "number" || !Number.isFinite(n)) return "0";
  const abs = Math.abs(n);
  if (abs < 10_000) return Math.round(n).toLocaleString("en-AU");
  const [div, unit] = abs < 999_950 ? [1_000, "K"] : abs < 999_950_000 ? [1_000_000, "M"] : [1_000_000_000, "B"];
  const v = n / div;
  const text = Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1).replace(/\.0$/, "");
  return `${text}${unit}`;
}

/** Write "1 issue" or "3 issues": the count (see `formatCount`) with the right noun. */
export function plural(n: number, one: string, many = `${one}s`): string {
  return `${formatCount(n)} ${n === 1 ? one : many}`;
}

// ---------------------------------------------------------------------------
// Time series
// ---------------------------------------------------------------------------

const DAY_MS = 86_400_000;

function dayKey(value: string): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(value ?? "");
  return m ? `${m[1]}-${m[2]}-${m[3]}` : null;
}

function dayToUtc(key: string): number {
  return Date.UTC(Number(key.slice(0, 4)), Number(key.slice(5, 7)) - 1, Number(key.slice(8, 10)));
}

function utcToDay(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

/**
 * Return one entry for every day of the range, adding zeros for days the API left out.
 *
 * Args:
 *     series: `Dashboard.issues_over_time`; dates are "YYYY-MM-DD" (a time after the date is ignored).
 *     days: How many days the range covers, e.g. 30.
 *     end: The last day of the range, e.g. `Dashboard.generated_at`. A later
 *         date in `series` wins, so no data is cut off.
 *
 * Returns:
 *     Exactly `days` entries, oldest first, ending on the last day. Days
 *     listed twice are added up; entries before the range are dropped. Empty
 *     when `days` is less than 1 or no end day can be worked out.
 */
export function fillDays(series: DayCount[], days: number, end: string): DayCount[] {
  if (!(days >= 1)) return [];
  const byDay = new Map<string, { raised: number; resolved: number }>();
  for (const entry of series ?? []) {
    const key = dayKey(entry.date);
    if (!key) continue;
    const sum = byDay.get(key) ?? { raised: 0, resolved: 0 };
    sum.raised += entry.raised || 0;
    sum.resolved += entry.resolved || 0;
    byDay.set(key, sum);
  }
  let last = dayKey(end);
  for (const key of byDay.keys()) if (!last || key > last) last = key;
  if (!last) return [];
  const lastMs = dayToUtc(last);
  const out: DayCount[] = [];
  for (let i = Math.floor(days) - 1; i >= 0; i--) {
    const date = utcToDay(lastMs - i * DAY_MS);
    const sum = byDay.get(date);
    out.push({ date, raised: sum?.raised ?? 0, resolved: sum?.resolved ?? 0 });
  }
  return out;
}

export interface Bucket {
  /** First and last day in the bucket, "YYYY-MM-DD"; equal for a one-day bucket. */
  start: string;
  end: string;
  raised: number;
  resolved: number;
}

/**
 * Group a filled day series into at most about `maxBars` bars.
 *
 * Up to `maxBars` days stay one bar a day; longer ranges become weeks (seven
 * days each, counted back from the last day so the newest week is whole).
 *
 * Args:
 *     filled: The output of `fillDays`.
 *     maxBars: The most daily bars that still read well, e.g. 31.
 *
 * Returns:
 *     The buckets, oldest first, with what was raised and resolved in each.
 *     Empty for an empty series.
 */
export function bucketSeries(filled: DayCount[], maxBars = 31): Bucket[] {
  if (filled.length <= maxBars) return filled.map((d) => ({ start: d.date, end: d.date, raised: d.raised, resolved: d.resolved }));
  const out: Bucket[] = [];
  for (let endIndex = filled.length - 1; endIndex >= 0; endIndex -= 7) {
    const slice = filled.slice(Math.max(0, endIndex - 6), endIndex + 1);
    out.unshift({
      start: slice[0].date,
      end: slice[slice.length - 1].date,
      raised: slice.reduce((n, d) => n + d.raised, 0),
      resolved: slice.reduce((n, d) => n + d.resolved, 0),
    });
  }
  return out;
}

/** Write a day for an axis or a tooltip, e.g. "14 Nov". Empty for a bad date. */
export function dayLabel(date: string): string {
  const key = dayKey(date);
  if (!key) return "";
  return new Date(dayToUtc(key)).toLocaleDateString("en-AU", { day: "numeric", month: "short", timeZone: "UTC" });
}

/** Write a bucket's span, e.g. "14 Nov" for a day or "8 to 14 Nov" / "29 Oct to 4 Nov" for a week. */
export function bucketLabel(bucket: Pick<Bucket, "start" | "end">): string {
  if (bucket.start === bucket.end) return dayLabel(bucket.start);
  const sameMonth = bucket.start.slice(0, 7) === bucket.end.slice(0, 7);
  return `${sameMonth ? String(Number(bucket.start.slice(8, 10))) : dayLabel(bucket.start)} to ${dayLabel(bucket.end)}`;
}

/**
 * Pick round axis ticks for whole-number counts.
 *
 * Args:
 *     max: The largest value to show, e.g. 13.
 *     target: About how many steps above zero to aim for, e.g. 4.
 *
 * Returns:
 *     Ticks from 0 up to the first round value at or above `max`, in steps of
 *     1, 2 or 5 times a power of ten: 13 gives [0, 5, 10, 15]. [0, 1] when
 *     `max` is 0 or less, so an empty chart still has a scale.
 */
export function niceTicks(max: number, target = 4): number[] {
  if (!(max > 0)) return [0, 1];
  const rough = max / target;
  const pow = Math.pow(10, Math.floor(Math.log10(rough)));
  const step = Math.max(1, [1, 2, 5, 10].map((m) => m * pow).find((s) => s >= rough) ?? 10 * pow);
  const top = Math.ceil(max / step) * step;
  const ticks: number[] = [];
  for (let v = 0; v <= top + step / 2; v += step) ticks.push(Math.round(v));
  return ticks;
}

/**
 * Choose which bars get a date under them so the labels never touch.
 *
 * Args:
 *     count: How many bars there are.
 *     maxLabels: The most labels that fit, e.g. 6.
 *
 * Returns:
 *     Bar indexes, always including the last (the newest day reads best),
 *     evenly stepped back from it.
 */
export function labelIndexes(count: number, maxLabels: number): number[] {
  if (count <= 0) return [];
  const step = Math.max(1, Math.ceil(count / Math.max(1, maxLabels)));
  const out: number[] = [];
  for (let i = count - 1; i >= 0; i -= step) out.unshift(i);
  return out;
}

// ---------------------------------------------------------------------------
// Issue splits (by agent, by sheet)
// ---------------------------------------------------------------------------

export interface Split {
  open: number;
  resolved: number;
  dismissed: number;
}

/** Add up a split: open plus resolved plus dismissed. */
export function splitTotal(s: Split): number {
  return s.open + s.resolved + s.dismissed;
}

/**
 * Work out the widths of one split bar as percentages of the track.
 *
 * The whole bar is as long as the row's total against the largest total, so
 * rows compare with each other; its three parts share that length.
 *
 * Returns:
 *     Percentages for open, resolved and dismissed (0 to 100). All zero when
 *     the row or the largest total is zero.
 */
export function splitWidths(s: Split, largestTotal: number): Split {
  const total = splitTotal(s);
  if (!(total > 0) || !(largestTotal > 0)) return { open: 0, resolved: 0, dismissed: 0 };
  const pct = (v: number) => (v / largestTotal) * 100;
  return { open: pct(s.open), resolved: pct(s.resolved), dismissed: pct(s.dismissed) };
}

/** True when a dashboard has nothing to chart yet: no issues, reviews or activity. */
export function isEmptyDashboard(d: Dashboard): boolean {
  const t = d.totals;
  return t.issues_open + t.issues_resolved + t.issues_dismissed + t.reviews === 0 && d.activity.length === 0;
}

// ---------------------------------------------------------------------------
// The three questions (docs/ui-redesign-v3.md section 3)
// ---------------------------------------------------------------------------

/** One open issue, as the "What needs attention" list shows it. */
export interface AttentionIssue {
  id: string;
  projectId: string;
  projectName: string;
  /** The issue number within its project; null before it has one. */
  number: number | null;
  title: string;
  authorKind: "agent" | "user";
  authorId: string;
  authorName: string;
  colour: string;
  /** The sheet of its first evidence, e.g. "A-101"; null for an issue with nothing to point at. */
  sheet: string | null;
  /** The sheet's title in sentence case, e.g. "Ground floor plan"; null when unknown. */
  sheetTitle: string | null;
  createdAt: string;
}

/** Open issues on one sheet of one project, newest first. */
export interface AttentionGroup {
  key: string;
  projectId: string;
  projectName: string;
  sheet: string | null;
  sheetTitle: string | null;
  issues: AttentionIssue[];
}

/**
 * Group open issues by project and sheet for "What needs attention".
 *
 * Args:
 *     issues: The open issues, in any order.
 *
 * Returns:
 *     One group per project and sheet; issues newest first within a group,
 *     and groups ordered by their newest issue (ties by sheet number). Issues
 *     with no sheet form a group of their own, last among equals. Empty when
 *     there are no issues.
 */
export function attentionGroups(issues: AttentionIssue[]): AttentionGroup[] {
  const groups = new Map<string, AttentionGroup>();
  for (const issue of issues) {
    const key = `${issue.projectId}:${issue.sheet ?? ""}`;
    let group = groups.get(key);
    if (!group) {
      group = { key, projectId: issue.projectId, projectName: issue.projectName, sheet: issue.sheet, sheetTitle: issue.sheetTitle, issues: [] };
      groups.set(key, group);
    }
    group.issues.push(issue);
  }
  const newest = (g: AttentionGroup) => g.issues[0]?.createdAt ?? "";
  for (const g of groups.values()) g.issues.sort((a, b) => b.createdAt.localeCompare(a.createdAt) || (b.number ?? 0) - (a.number ?? 0));
  return Array.from(groups.values()).sort(
    (a, b) => newest(b).localeCompare(newest(a)) || Number(a.sheet === null) - Number(b.sheet === null) || (a.sheet ?? "").localeCompare(b.sheet ?? "", undefined, { numeric: true }),
  );
}

/**
 * Write the top line of "What needs attention".
 *
 * Returns:
 *     E.g. "9 open issues on 4 sheets", "1 open issue on 1 sheet", or
 *     "No open issues" when the groups are empty. Issues with no sheet count
 *     as issues but not as a sheet.
 */
export function attentionHeadline(groups: AttentionGroup[]): string {
  const issues = groups.reduce((n, g) => n + g.issues.length, 0);
  if (!issues) return "No open issues";
  const sheets = groups.filter((g) => g.sheet !== null).length;
  return sheets ? `${plural(issues, "open issue")} on ${plural(sheets, "sheet")}` : plural(issues, "open issue");
}

/**
 * Say in a sentence why a rule looks noisy, for "What the agents learned".
 *
 * Returns:
 *     E.g. "Dismissed 4 of 5 times", "3 thumbs down" or "Dismissed 4 of 6
 *     times, 3 thumbs down". Null for a rule that is not noisy (see
 *     `noisyReason`).
 */
export function noisySentence(rule: Pick<RuleQuality, "raised" | "dismissed" | "thumbs_up" | "thumbs_down">): string | null {
  if (!isNoisyRule(rule)) return null;
  const parts: string[] = [];
  if (rule.dismissed >= 2 && rule.dismissed * 2 >= rule.raised) parts.push(`Dismissed ${rule.dismissed} of ${rule.raised} times`);
  if (rule.thumbs_down >= 2 && rule.thumbs_down > rule.thumbs_up) parts.push(`${rule.thumbs_down} thumbs down`);
  return parts.join(", ");
}
