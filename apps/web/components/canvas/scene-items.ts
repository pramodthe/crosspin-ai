/**
 * Pure helpers that turn server data and store state into what the canvas draws.
 *
 * Nothing here touches the DOM, Konva or PDF.js, so it is unit-tested in
 * `tests/canvas/scene-items.test.ts`.
 */
import type { BBox, ElementOut, FindingOut, MeasurementOut, Point, ProjectDetail, SheetOut, SheetRevisionOut } from "@/lib/api/types";
// Relative paths for runtime imports keep this module loadable by Vitest without an alias config.
import { PEOPLE_COLOUR, agentIdentity, initials } from "../../lib/agents/identity";
import { applyAffine, transformBBox, type Affine } from "../../lib/coords/affine";
import { formatM2, formatMm } from "../../lib/coords/measure";
import type { ChangeHighlight, Highlight, LiveMeasure } from "@/lib/store/canvas-store";
import type { SceneBox, SceneChange, SceneMarkup, SceneMeasure } from "./canvas-scene";
import { markupShape } from "./markup-geometry";
import { OVERLAY_TINTS, PAPER } from "./palette";
import { presenceKey } from "./presence-playback";

/** Sheet revision id -> transform from that sheet's page pt to the display sheet's page pt. */
export type SheetTransforms = Map<string, Affine>;

export const SELECTION_COLOUR = PAPER.accent;
/** The rubber band of the measure, area and calibrate tools. */
export const TOOL_COLOUR = PAPER.accent;
export const DEFAULT_TINTS: [string, string] = OVERLAY_TINTS;

/** Return every sheet revision in the project, including pages not yet assigned to a sheet. */
export function allRevisions(project: ProjectDetail): SheetRevisionOut[] {
  return [...project.sheets.flatMap((s) => s.revisions), ...project.unassigned_revisions];
}

/** Find a sheet revision by id; null when unknown. */
export function findRevision(project: ProjectDetail, id: string | null | undefined): SheetRevisionOut | null {
  if (!id) return null;
  for (const s of project.sheets) for (const r of s.revisions) if (r.id === id) return r;
  return project.unassigned_revisions.find((r) => r.id === id) ?? null;
}

/** Find the sheet a revision belongs to; null for a page not yet assigned to a sheet. */
export function findSheet(project: ProjectDetail, revisionId: string | null | undefined): SheetOut | null {
  if (!revisionId) return null;
  return project.sheets.find((s) => s.revisions.some((r) => r.id === revisionId)) ?? null;
}

/** Pick the sheet revision to open when none is active: the first sheet's current revision. */
export function defaultRevisionId(project: ProjectDetail): string | null {
  for (const s of project.sheets) {
    const id = s.current_revision_id ?? s.revisions[s.revisions.length - 1]?.id ?? null;
    if (id) return id;
  }
  return null;
}

/** Name a sheet revision for the user, e.g. "A-101 rev B", or "Page 3" before it is read. */
export function revisionLabel(r: SheetRevisionOut | null): string {
  if (!r) return "";
  const name = r.sheet_number ?? `Page ${r.page_index + 1}`;
  return r.revision ? `${name} rev ${r.revision}` : name;
}

/** Tell whether a sheet revision is hidden by the discipline or sheet toggles (R5.3). */
export function isRevisionHidden(r: SheetRevisionOut, hiddenDisciplines: readonly string[], hiddenIds: readonly string[]): boolean {
  return hiddenDisciplines.includes(r.discipline) || hiddenIds.includes(r.id);
}

/**
 * Work out each PDF layer's visibility for rendering.
 *
 * The user's choice wins; a layer with no choice keeps the state the PDF opens
 * with (`layers[].on`). Layers the API did not list are left to the PDF.
 *
 * @returns Layer name -> visible, e.g. {"A-DIMS": false, "A-WALL": true}.
 */
export function revisionLayers(r: SheetRevisionOut, visibility: Record<string, boolean> | undefined): Record<string, boolean> {
  const out: Record<string, boolean> = {};
  for (const l of r.layers) out[l.name] = visibility?.[l.name] ?? l.on;
  return out;
}

function contains(b: BBox, p: Point, tol: number): boolean {
  return p[0] >= Math.min(b[0], b[2]) - tol && p[0] <= Math.max(b[0], b[2]) + tol && p[1] >= Math.min(b[1], b[3]) - tol && p[1] <= Math.max(b[1], b[3]) + tol;
}

function area(b: BBox): number {
  return Math.abs(b[2] - b[0]) * Math.abs(b[3] - b[1]);
}

const PRIORITY_TYPES = new Set(["tag", "schedule_row"]);
const NEVER_PICKED = new Set(["change_region"]);

/**
 * Find the element under a page point for the select tool.
 *
 * Tags and schedule rows win over other elements; among the same group the
 * smallest box wins, so clicking a row picks the row, not the whole schedule.
 *
 * @param elements The sheet's elements.
 * @param pt The click in page points.
 * @param tolPt Extra slack around each box in page points, e.g. 3 px / zoom.
 * @returns The element, or null when nothing is under the point.
 */
export function pickElement(elements: readonly ElementOut[] | undefined, pt: Point, tolPt: number): ElementOut | null {
  if (!elements) return null;
  let best: ElementOut | null = null;
  let bestRank = Infinity;
  let bestArea = Infinity;
  for (const e of elements) {
    if (NEVER_PICKED.has(e.type) || !contains(e.bbox_pt, pt, tolPt)) continue;
    const rank = PRIORITY_TYPES.has(e.type) ? 0 : 1;
    const a = area(e.bbox_pt);
    if (rank < bestRank || (rank === bestRank && a < bestArea)) {
      best = e;
      bestRank = rank;
      bestArea = a;
    }
  }
  return best;
}

/** Return the selection-outline boxes for the selected elements found on this sheet. */
export function selectionBoxes(elements: readonly ElementOut[] | undefined, selectedIds: readonly string[]): SceneBox[] {
  if (!elements || !selectedIds.length) return [];
  const ids = new Set(selectedIds);
  return elements
    .filter((e) => ids.has(e.id))
    .map((e) => ({ id: `sel:${e.id}`, bbox: e.bbox_pt, colour: SELECTION_COLOUR, label: e.tag ?? null }));
}

export interface MarkupOptions {
  /** The overlay toggle for issue markups; the selected issue is drawn even when it is off. */
  showMarkups: boolean;
  showLowConfidence: boolean;
  selectedFindingId: string | null;
  selectedIndex: number;
  /**
   * Issues whose author's cursor is still on its way to them (see
   * `presenceKey`): their markups wait until the cursor arrives. Leave it out
   * to draw every markup at once.
   */
  notYetReached?: ReadonlySet<string>;
  /** Ids of issues that were on the sheet before: these never wait, e.g. when a review is run again. */
  alreadyKnown?: ReadonlySet<string>;
}

/**
 * Tell whether an issue's markups should wait for its author's cursor.
 *
 * Args:
 *     f: The issue.
 *     o: The waiting keys and the ids of issues seen before.
 *
 * Returns:
 *     True when the cursor that announced this issue has not reached it yet
 *     and the issue is new. False when nothing is waiting.
 */
export function waitsForCursor(f: Pick<FindingOut, "id" | "author_id" | "evidence">, o: Pick<MarkupOptions, "notYetReached" | "alreadyKnown">): boolean {
  const first = f.evidence[0];
  if (!first || !o.notYetReached?.size || o.alreadyKnown?.has(f.id)) return false;
  return o.notYetReached.has(presenceKey(f.author_id, first.sheet_revision_id, first.bbox_pt));
}

/**
 * Write the hover text of an issue's markup.
 *
 * Returns:
 *     E.g. "Issue 12 · Architecture agent · D4 has no schedule row"; the
 *     number is left out while the issue has none.
 */
export function markupTooltip(f: Pick<FindingOut, "number" | "author_name" | "title">): string {
  return [f.number !== null && f.number !== undefined ? `Issue ${f.number}` : null, f.author_name, f.title].filter(Boolean).join(" · ");
}

/**
 * Build one markup per evidence item on the shown sheets.
 *
 * Dismissed issues, hidden low-confidence issues, new issues an agent's
 * cursor has not reached yet, and everything while the markup overlay is off
 * are left out, except the selected issue, which is always drawn so its card has
 * something to point at. Agents' issues get a
 * cloud or, for long and flat boxes, a rounded rectangle; a person's issue
 * gets a drop pin.
 *
 * Args:
 *     findings: All issues in the project.
 *     transforms: Shown sheets and how their points map onto the display sheet.
 *     o: Overlay toggles and the current selection.
 *
 * Returns:
 *     Markups in display-sheet points, in the order of the issues. Empty when
 *     nothing is on these sheets.
 */
export function buildMarkups(findings: readonly FindingOut[] | undefined, transforms: SheetTransforms, o: MarkupOptions): SceneMarkup[] {
  if (!findings) return [];
  const out: SceneMarkup[] = [];
  for (const f of findings) {
    const isSelected = f.id === o.selectedFindingId;
    if (!isSelected && (!o.showMarkups || f.status === "dismissed" || (f.low_confidence && !o.showLowConfidence))) continue;
    if (!isSelected && waitsForCursor(f, o)) continue;
    const byPerson = f.author_kind === "user";
    const who = byPerson ? null : agentIdentity(f.author_id, { name: f.author_name, colour: f.colour });
    f.evidence.forEach((ev, i) => {
      const t = transforms.get(ev.sheet_revision_id);
      if (!t) return;
      const bbox = transformBBox(t, ev.bbox_pt);
      out.push({
        id: `${f.id}:${i}`,
        findingId: f.id,
        evidenceIndex: i,
        shape: byPerson ? "pin" : markupShape(bbox[2] - bbox[0], bbox[3] - bbox[1]),
        bbox,
        colour: who ? who.colour : PEOPLE_COLOUR,
        status: f.status,
        lowConfidence: f.low_confidence,
        selected: isSelected && i === o.selectedIndex,
        number: f.number ?? null,
        glyph: who ? who.glyph : null,
        initials: byPerson ? initials(f.author_name) : null,
        tooltip: markupTooltip(f),
      });
    });
  }
  return out;
}

/**
 * Build the highlight boxes an agent asked for (the `canvas_highlight` tool).
 *
 * Args:
 *     highlights: The store's highlights.
 *     transforms: Shown sheets and how their points map onto the display sheet.
 *     show: The overlay toggle for highlights.
 *
 * Returns:
 *     Boxes in display-sheet points. Empty when the toggle is off or none is on these sheets.
 */
export function buildHighlights(highlights: readonly Highlight[], transforms: SheetTransforms, show: boolean): SceneBox[] {
  const out: SceneBox[] = [];
  if (!show) return out;
  for (const h of highlights) {
    const t = transforms.get(h.sheetRevisionId);
    if (t) out.push({ id: `hl:${h.id}`, bbox: transformBBox(t, h.bboxPt), colour: h.colour, label: h.label });
  }
  return out;
}

/**
 * Build the revision-change boxes for the shown sheets, in the order given.
 *
 * Args:
 *     changes: The store's change highlights.
 *     transforms: Shown sheets and how their points map onto the display sheet.
 *     pageWidthPt: Width of the displayed page, e.g. 2384. A change in the
 *         right-hand part of the page gets its label right-aligned, so the
 *         label runs towards the middle of the sheet, not off its edge.
 *
 * Returns:
 *     Boxes in display-sheet points with their kind and label ("->" shown as
 *     an arrow). Empty when no change is on these sheets.
 */
export function buildChanges(changes: readonly ChangeHighlight[], transforms: SheetTransforms, pageWidthPt?: number): SceneChange[] {
  const out: SceneChange[] = [];
  changes.forEach((c, i) => {
    const t = transforms.get(c.sheetRevisionId);
    if (!t) return;
    const bbox = transformBBox(t, c.bboxPt);
    const onRight = pageWidthPt !== undefined && (bbox[0] + bbox[2]) / 2 > pageWidthPt * 0.6;
    out.push({ id: `chg:${i}`, bbox, kind: c.kind, label: c.label ? c.label.replace(/\s*->\s*/g, " → ") : null, labelSide: onRight ? "end" : "start" });
  });
  return out;
}

/** Label text for a length: main line and the dx / dy line. */
export function lengthLabels(distanceMm: number, dxMm: number | null, dyMm: number | null): { label: string; sublabel: string | null } {
  const sub = dxMm !== null && dyMm !== null ? `dx ${formatMm(dxMm)} · dy ${formatMm(dyMm)}` : null;
  return { label: formatMm(distanceMm), sublabel: sub };
}

/** Build the measurement drawings: kept ones (if shown) and the live one. */
export function buildMeasurements(
  kept: readonly MeasurementOut[] | undefined,
  live: LiveMeasure | null,
  transforms: SheetTransforms,
  showKept: boolean,
): SceneMeasure[] {
  const out: SceneMeasure[] = [];
  if (showKept && kept) {
    for (const m of kept) {
      const t = transforms.get(m.sheet_revision_id);
      if (!t || m.points_pt.length < 2) continue;
      const points = m.points_pt.map((p) => applyAffine(t, p));
      if (m.kind === "area") out.push({ id: `m:${m.id}`, kind: "area", points, label: formatM2(m.value), live: false });
      else out.push({ id: `m:${m.id}`, kind: "length", points, ...lengthLabels(m.value, m.dx_mm, m.dy_mm), live: false });
    }
  }
  if (live) {
    const t = transforms.get(live.sheetRevisionId);
    if (t && live.pointsPt.length >= 2) {
      const points = live.pointsPt.map((p) => applyAffine(t, p));
      if (live.areaM2 !== undefined && live.areaM2 !== null && live.pointsPt.length >= 3) {
        out.push({ id: "live", kind: "area", points, label: formatM2(live.areaM2), live: true });
      } else if (live.distanceMm !== null) {
        out.push({ id: "live", kind: "length", points, ...lengthLabels(live.distanceMm, live.dxMm, live.dyMm), live: true });
      } else {
        out.push({ id: "live", kind: "length", points, label: "Scale not set", live: true });
      }
    }
  }
  return out;
}

/** Return the distance in px from a point to a polyline (closed when `closed`). */
export function distanceToPolyline(p: Point, pts: readonly Point[], closed: boolean): number {
  let best = Infinity;
  const n = pts.length;
  const last = closed ? n : n - 1;
  for (let i = 0; i < last; i++) {
    const a = pts[i];
    const b = pts[(i + 1) % n];
    const vx = b[0] - a[0];
    const vy = b[1] - a[1];
    const len2 = vx * vx + vy * vy;
    let t = len2 > 0 ? ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / len2 : 0;
    t = Math.max(0, Math.min(1, t));
    best = Math.min(best, Math.hypot(p[0] - (a[0] + t * vx), p[1] - (a[1] + t * vy)));
  }
  return best;
}

/**
 * Read the person's display name (R1.7), stored by the web shell.
 *
 * @returns The stored name, or "Reviewer" when none is stored or storage is blocked.
 */
export function readDisplayName(): string {
  try {
    const v = typeof window !== "undefined" ? window.localStorage.getItem("drc.displayName") : null;
    return v && v.trim() ? v.trim() : "Reviewer";
  } catch {
    return "Reviewer";
  }
}

/**
 * Read a typed real distance for calibration.
 *
 * @param text What the person typed, e.g. "4500", "4,500 mm", "4.5 m".
 * @returns Millimetres, or null when it is not a positive number.
 */
export function parseDistanceMm(text: string): number | null {
  const m = /^\s*([0-9][0-9,]*(?:\.[0-9]+)?|\.[0-9]+)\s*(mm|cm|m)?\s*$/i.exec(text);
  if (!m) return null;
  const n = Number(m[1].replace(/,/g, ""));
  if (!Number.isFinite(n) || n <= 0) return null;
  const unit = (m[2] ?? "mm").toLowerCase();
  return unit === "m" ? n * 1000 : unit === "cm" ? n * 10 : n;
}

/** Format a scale denominator for display, e.g. 100 -> "1:100", 98.66 -> "1:98.7". */
export function formatScale(denominator: number): string {
  const rounded = Math.abs(denominator - Math.round(denominator)) < 0.05 ? String(Math.round(denominator)) : denominator.toFixed(1);
  return `1:${rounded}`;
}
