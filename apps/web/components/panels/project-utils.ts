/**
 * Small pure helpers over `ProjectDetail` shared by the panels and the chat.
 */
import type { Discipline, ProjectDetail, SheetOut, SheetRevisionOut } from "@/lib/api/types";

export interface RevisionRef {
  revision: SheetRevisionOut;
  sheet: SheetOut | null;
}

/** Return every sheet revision of the project: sheets' revisions, then pages not yet read. */
export function allRevisions(project: ProjectDetail): SheetRevisionOut[] {
  return [...project.sheets.flatMap((s) => s.revisions), ...project.unassigned_revisions];
}

/** Index sheet revisions by id, each with its sheet (null for pages not yet read). */
export function revisionIndex(project: ProjectDetail): Map<string, RevisionRef> {
  const map = new Map<string, RevisionRef>();
  for (const sheet of project.sheets) for (const revision of sheet.revisions) map.set(revision.id, { revision, sheet });
  for (const revision of project.unassigned_revisions) map.set(revision.id, { revision, sheet: null });
  return map;
}

/** Return the sheet's current revision, or its latest when none is marked current. */
export function currentRevision(sheet: SheetOut): SheetRevisionOut | null {
  return sheet.revisions.find((r) => r.id === sheet.current_revision_id) ?? sheet.revisions[sheet.revisions.length - 1] ?? null;
}

/**
 * Label a sheet revision for people, e.g. "A-101" or "A-101 rev A".
 *
 * The revision letter is added only when it is not the sheet's current one,
 * so most lines stay short. Pages not yet read are named by page number.
 */
export function labelFor(ref: RevisionRef | undefined): string | null {
  if (!ref) return null;
  const { revision, sheet } = ref;
  if (!revision.sheet_number) return `page ${revision.page_index + 1}`;
  const isCurrent = sheet ? sheet.current_revision_id === revision.id : revision.is_current;
  return isCurrent || !revision.revision ? revision.sheet_number : `${revision.sheet_number} rev ${revision.revision}`;
}

const SMALL_WORDS = new Set(["AND", "OF", "THE", "FOR", "TO", "AT", "IN", "ON", "BY", "OR"]);

/**
 * Write a drawing title for the interface in sentence case.
 *
 * Title blocks are lettered in capitals ("GROUND FLOOR PLAN"); in a list that
 * reads as shouting. A title that already has lower-case letters is left as
 * written. Short capital words that are not common words (e.g. "RCP") are
 * kept, since they are usually abbreviations.
 *
 * Returns:
 *     E.g. "Ground floor plan". Empty for a missing title.
 */
export function sheetTitle(title: string | null | undefined): string {
  const t = (title ?? "").trim();
  if (!t || /[a-z]/.test(t)) return t;
  const words = t.split(/\s+/).map((w, i) => {
    if (i > 0 && w.length <= 3 && /^[A-Z]+$/.test(w) && !SMALL_WORDS.has(w)) return w;
    return /^[A-Z][A-Z'’]*$/.test(w) ? w.toLowerCase() : w;
  });
  const out = words.join(" ");
  return out.charAt(0).toUpperCase() + out.slice(1);
}

/** Compare sheet numbers naturally, so A-101 comes before A-1001 and A-20 before A-101. */
export function compareSheetNumbers(a: string, b: string): number {
  return a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
}

export const DISCIPLINE_LABEL: Record<Discipline, string> = { architectural: "Architectural", structural: "Structural" };

/** Group sheets by discipline (architectural first), each sorted by sheet number. */
export function groupSheets(sheets: SheetOut[]): { discipline: Discipline; sheets: SheetOut[] }[] {
  const order: Discipline[] = ["architectural", "structural"];
  return order
    .map((discipline) => ({
      discipline,
      sheets: sheets.filter((s) => s.discipline === discipline).sort((a, b) => compareSheetNumbers(a.sheet_number, b.sheet_number)),
    }))
    .filter((g) => g.sheets.length > 0);
}

const COUNT_NAMES: Record<string, [string, string]> = {
  tag: ["tag", "tags"],
  schedule: ["schedule", "schedules"],
  schedule_row: ["schedule row", "schedule rows"],
  gridline: ["gridline", "gridlines"],
  grid_intersection: ["grid intersection", "grid intersections"],
  dimension: ["dimension", "dimensions"],
  reference: ["reference", "references"],
  title_field: ["title field", "title fields"],
  note: ["note", "notes"],
  sheet_list_entry: ["sheet list entry", "sheet list entries"],
  change_region: ["change region", "change regions"],
};
const COUNT_ORDER = ["tag", "schedule_row", "gridline", "dimension", "reference", "schedule", "title_field", "note", "sheet_list_entry"];

/**
 * Summarise element counts in words, most useful first.
 *
 * Returns:
 *     E.g. "14 tags, 9 schedule rows, 7 gridlines". Empty when nothing was found.
 */
export function elementCountSummary(counts: Record<string, number>, max = 4): string {
  const keys = Object.keys(counts).filter((k) => counts[k] > 0);
  keys.sort((a, b) => {
    const ia = COUNT_ORDER.indexOf(a);
    const ib = COUNT_ORDER.indexOf(b);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  });
  return keys
    .slice(0, max)
    .map((k) => {
      const [one, many] = COUNT_NAMES[k] ?? [k.replace(/_/g, " "), k.replace(/_/g, " ")];
      return `${counts[k]} ${counts[k] === 1 ? one : many}`;
    })
    .join(", ");
}

/** Return the PDF layer names of a sheet revision; empty when it has none. */
export function layerNamesFor(project: ProjectDetail | undefined, sheetRevisionId: string | null): string[] {
  if (!project || !sheetRevisionId) return [];
  return revisionIndex(project).get(sheetRevisionId)?.revision.layers.map((l) => l.name) ?? [];
}

/** Pick the sheet to open first: the first ready architectural sheet, else any ready sheet. */
export function firstSheetToOpen(project: ProjectDetail): string | null {
  for (const group of groupSheets(project.sheets)) {
    for (const sheet of group.sheets) {
      const rev = currentRevision(sheet);
      if (rev && rev.status === "ready") return rev.id;
    }
  }
  return project.sheets.map(currentRevision).find(Boolean)?.id ?? null;
}

/**
 * Find uploaded revisions that replaced an older revision of the same sheet.
 *
 * Args:
 *     ingested: The revisions just read from the new document.
 *     before: The project as it was before the upload; null if unknown.
 *
 * Returns:
 *     Labels like "A-101 rev B", in sheet-number order. Revisions held back
 *     for confirmation (same or earlier revision, R10.6) are left out.
 */
export function replacedRevisions(ingested: SheetRevisionOut[], before: ProjectDetail | null | undefined): string[] {
  if (!before) return [];
  const existing = new Map(before.sheets.map((s) => [s.sheet_number, s]));
  return ingested
    .filter((r) => r.status === "ready" && r.sheet_number && !r.revision_conflict && existing.has(r.sheet_number))
    .filter((r) => !existing.get(r.sheet_number as string)!.revisions.some((old) => old.id === r.id))
    .sort((a, b) => compareSheetNumbers(a.sheet_number as string, b.sheet_number as string))
    .map((r) => `${r.sheet_number}${r.revision ? ` rev ${r.revision}` : ""}`);
}

/** Build the chat message sent after a new revision replaced an older one (contract 8). */
export function revisionEventMessage(labels: string[]): string {
  return `[event] Revision uploaded: ${labels.join(", ")}`;
}

/** Format a byte count for people, e.g. "4.2 MB". */
export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** Format an ISO time as a short local date and time, e.g. "14 Nov, 10:42 am". Empty for a missing or bad date. */
export function formatWhen(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const date = d.toLocaleDateString("en-AU", { day: "numeric", month: "short" });
  const time = d.toLocaleTimeString("en-AU", { hour: "numeric", minute: "2-digit", hour12: true }).replace(/\s?(AM|PM)$/i, (m) => ` ${m.trim().toLowerCase()}`);
  return `${date}, ${time}`;
}

/** Format an ISO time as a date only, e.g. "12 Mar 2025". Empty for a missing or bad date. */
export function formatDay(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-AU", { day: "numeric", month: "short", year: "numeric" });
}
