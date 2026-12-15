/**
 * Geometry and style of markups on the drawing: the red of issue outlines,
 * which outline a change box gets, how far an outline stands off the
 * evidence, and the scalloped "revision cloud" path.
 *
 * Pure numbers and strings (no DOM, no Konva), so it is unit-tested in
 * `tests/canvas/markups.test.ts`. Boxes are [x0, y0, x1, y1] in page points;
 * `zoom` is screen CSS pixels per page point.
 */
import type { BBox, Point } from "@/lib/api/types";

export type MarkupShape = "cloud" | "rect";

/**
 * The red of markups on the drawing (docs/ui-redesign-v3.md, `markup`): every
 * issue's outline is a clean 2 px line in it. The paper is white in both
 * themes, so it does not change with the theme.
 */
export const MARKUP_RED = "#e11d48";
/** An issue outline's width in screen px: at rest, and when the issue is selected. */
export const MARKUP_WIDTH = 2;
export const MARKUP_WIDTH_SELECTED = 3;

/** Boxes longer than this on either side get a rounded rectangle, not a cloud. */
export const CLOUD_MAX_SIDE_PT = 400;
/** Long side over short side at which a box counts as flat (a schedule row). */
export const FLAT_RATIO = 8;
/** How far the outline stands off the evidence box, in page points. */
export const MARKUP_PAD_PT = 6;

const MIN_PAD_PX = 4;
const MIN_WIDTH_PX = 28;
const MIN_HEIGHT_PX = 20;
const CHORD_PT = 12;
const CHORD_MIN_PX = 9;
const CHORD_MAX_PX = 20;
/** Arc radius as a share of the chord: 0.5 would be a half circle; 0.6 is the usual drafting bump. */
const BULGE = 0.6;

/**
 * Choose the outline for a revision-change box (issue evidence is always a
 * clean rectangle; clouds are the drafting mark for what changed).
 *
 * Args:
 *     widthPt: Box width in page points, e.g. 32.
 *     heightPt: Box height in page points, e.g. 14.
 *
 * Returns:
 *     "cloud" for compact boxes (a tag, a note); "rect" for long or very flat
 *     ones (a schedule row), where scallops would read as noise.
 */
export function markupShape(widthPt: number, heightPt: number): MarkupShape {
  const long = Math.max(Math.abs(widthPt), Math.abs(heightPt));
  const short = Math.max(1e-6, Math.min(Math.abs(widthPt), Math.abs(heightPt)));
  if (long > CLOUD_MAX_SIDE_PT) return "rect";
  return long / short >= FLAT_RATIO ? "rect" : "cloud";
}

/**
 * Round a zoom to the nearest quarter octave.
 *
 * Markup outlines are rebuilt only when this value changes, so a smooth zoom
 * does not rebuild paths on every frame.
 */
export function quantizeZoom(zoom: number): number {
  return 2 ** (Math.round(Math.log2(Math.max(zoom, 1e-6)) * 4) / 4);
}

/**
 * Return the outline box around an evidence box.
 *
 * The outline stands off the evidence by about 6 pt, and never shrinks below
 * a size a person can see and click when the sheet is zoomed far out.
 *
 * Args:
 *     bbox: The evidence box in page points.
 *     zoom: Screen pixels per page point, e.g. 0.4 for a whole A1 sheet.
 *
 * Returns:
 *     The padded box in page points, normalised so x0 <= x1 and y0 <= y1.
 */
export function markupOutline(bbox: BBox, zoom: number): BBox {
  const z = Math.max(zoom, 1e-6);
  const x0 = Math.min(bbox[0], bbox[2]);
  const x1 = Math.max(bbox[0], bbox[2]);
  const y0 = Math.min(bbox[1], bbox[3]);
  const y1 = Math.max(bbox[1], bbox[3]);
  const pad = Math.max(MARKUP_PAD_PT, MIN_PAD_PX / z);
  const padX = Math.max(pad, (MIN_WIDTH_PX / z - (x1 - x0)) / 2);
  const padY = Math.max(pad, (MIN_HEIGHT_PX / z - (y1 - y0)) / 2);
  return [x0 - padX, y0 - padY, x1 + padX, y1 + padY];
}

/**
 * Return the scallop length for clouds at a zoom, in page points.
 *
 * About 12 pt on paper, held between 9 and 20 screen pixels so a cloud still
 * reads as a cloud both zoomed out and zoomed in.
 */
export function cloudChord(zoom: number): number {
  const z = Math.max(zoom, 1e-6);
  return Math.min(CHORD_MAX_PX / z, Math.max(CHORD_MIN_PX / z, CHORD_PT));
}

export interface CloudScallops {
  /** Where each arc starts, clockwise from the top-left corner. The last arc ends at the first point. */
  points: Point[];
  /** Radius of the arc that starts at the same index. */
  radii: number[];
}

/**
 * Divide a box's edge into scallops.
 *
 * Each side is split into equal arcs as close to `chord` as fits, at least one
 * per side, so arcs always meet exactly at the corners.
 *
 * Args:
 *     box: The outline box, e.g. from `markupOutline`.
 *     chord: Wanted length of one scallop, in the same unit as the box.
 *
 * Returns:
 *     Arc start points clockwise from the top-left, and each arc's radius.
 */
export function cloudScallops(box: BBox, chord: number): CloudScallops {
  const [x0, y0, x1, y1] = box;
  const w = Math.max(0, x1 - x0);
  const h = Math.max(0, y1 - y0);
  const c = Math.max(chord, 1e-6);
  const sides: { from: Point; dx: number; dy: number; length: number }[] = [
    { from: [x0, y0], dx: 1, dy: 0, length: w },
    { from: [x1, y0], dx: 0, dy: 1, length: h },
    { from: [x1, y1], dx: -1, dy: 0, length: w },
    { from: [x0, y1], dx: 0, dy: -1, length: h },
  ];
  const points: Point[] = [];
  const radii: number[] = [];
  for (const side of sides) {
    const n = Math.max(1, Math.round(side.length / c));
    const step = side.length / n;
    for (let i = 0; i < n; i++) {
      points.push([side.from[0] + side.dx * step * i, side.from[1] + side.dy * step * i]);
      radii.push(step * BULGE);
    }
  }
  return { points, radii };
}

function num(n: number): string {
  return String(Math.round(n * 100) / 100);
}

/**
 * Build the SVG path of a revision cloud around a box.
 *
 * Args:
 *     box: The outline box, e.g. from `markupOutline`.
 *     chord: Wanted length of one scallop, e.g. from `cloudChord`.
 *
 * Returns:
 *     Path data: one move, then one outward arc per scallop, closed. The arcs
 *     start and end on the box's edge and bulge outside it.
 */
export function cloudPath(box: BBox, chord: number): string {
  const { points, radii } = cloudScallops(box, chord);
  if (points.length === 0) return "";
  const parts = [`M${num(points[0][0])} ${num(points[0][1])}`];
  for (let i = 0; i < points.length; i++) {
    const to = points[(i + 1) % points.length];
    const r = num(radii[i]);
    // Sweep flag 1 with a clockwise walk (y down) bulges away from the box.
    parts.push(`A${r} ${r} 0 0 1 ${num(to[0])} ${num(to[1])}`);
  }
  parts.push("Z");
  return parts.join(" ");
}
