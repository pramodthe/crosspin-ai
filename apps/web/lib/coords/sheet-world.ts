/**
 * Sheet (page points) to world (real millimetres) through a sheet's views.
 *
 * A sheet holds one or more views; each view is a rectangle on the page with
 * its own scale and origin (design.md 3, contract B5):
 *
 *     world_mm = (pt - origin_pt) * (25.4 / 72) * scale_denominator
 *
 * A point belongs to the smallest view whose rectangle contains it, so a
 * detail view drawn inside a plan view wins over the plan. A view with no
 * scale gives no world position (null), and so does a point outside every view.
 */
import type { BBox, Point, ViewOut } from "@/lib/api/types";

/** Millimetres of paper per PDF point (1/72 inch). */
export const MM_PER_PT = 25.4 / 72;

function contains(box: BBox, p: Point): boolean {
  return p[0] >= box[0] && p[0] <= box[2] && p[1] >= box[1] && p[1] <= box[3];
}

function area(box: BBox): number {
  return Math.max(0, box[2] - box[0]) * Math.max(0, box[3] - box[1]);
}

/**
 * Find the view that contains a page point.
 *
 * @param views The sheet revision's views.
 * @param pt A page point, e.g. [1200, 800].
 * @returns The smallest view containing the point, or null when none does.
 */
export function viewAt(views: readonly ViewOut[], pt: Point): ViewOut | null {
  let best: ViewOut | null = null;
  for (const v of views) {
    if (!contains(v.bbox_pt, pt)) continue;
    if (!best || area(v.bbox_pt) < area(best.bbox_pt)) best = v;
  }
  return best;
}

/** Return real millimetres per page point in a view, or null when the view has no scale. */
export function mmPerPt(view: ViewOut | null): number | null {
  if (!view || !view.scale_denominator || view.scale_denominator <= 0) return null;
  return MM_PER_PT * view.scale_denominator;
}

/** Convert a page point to world mm in a given view; null when the view has no scale. */
export function ptToWorld(view: ViewOut, pt: Point): Point | null {
  const k = mmPerPt(view);
  if (k === null) return null;
  return [(pt[0] - view.origin_pt[0]) * k, (pt[1] - view.origin_pt[1]) * k];
}

/** Convert world mm in a given view back to a page point; null when the view has no scale. */
export function worldToPt(view: ViewOut, mm: Point): Point | null {
  const k = mmPerPt(view);
  if (k === null) return null;
  return [mm[0] / k + view.origin_pt[0], mm[1] / k + view.origin_pt[1]];
}

/**
 * Convert a page point to world mm through the view that contains it.
 *
 * @returns World mm, or null when no view contains the point or that view has no scale.
 */
export function ptToMm(views: readonly ViewOut[], pt: Point): Point | null {
  const v = viewAt(views, pt);
  return v ? ptToWorld(v, pt) : null;
}

/**
 * Convert a page box to world mm, using the view that contains the box centre.
 *
 * @returns The box in mm (x0 <= x1, y0 <= y1), or null when there is no scale there.
 */
export function bboxPtToMm(views: readonly ViewOut[], box: BBox): BBox | null {
  const v = viewAt(views, [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2]);
  if (!v) return null;
  const a = ptToWorld(v, [box[0], box[1]]);
  const b = ptToWorld(v, [box[2], box[3]]);
  if (!a || !b) return null;
  return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
}

/**
 * Return the sheet's main scale: the scale of its largest view that has one.
 *
 * @returns The scale denominator, e.g. 100 for 1:100; null when no view has a scale.
 */
export function primaryScale(views: readonly ViewOut[]): number | null {
  let best: ViewOut | null = null;
  for (const v of views) {
    if (!v.scale_denominator) continue;
    if (!best || area(v.bbox_pt) > area(best.bbox_pt)) best = v;
  }
  return best?.scale_denominator ?? null;
}

/** Return the distinct scales used on the sheet, largest view first, e.g. [100, 20]. */
export function distinctScales(views: readonly ViewOut[]): number[] {
  const sorted = [...views].filter((v) => v.scale_denominator).sort((a, b) => area(b.bbox_pt) - area(a.bbox_pt));
  const out: number[] = [];
  for (const v of sorted) if (!out.includes(v.scale_denominator as number)) out.push(v.scale_denominator as number);
  return out;
}
