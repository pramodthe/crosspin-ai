/**
 * Measuring on a sheet: distances in mm and areas in square metres.
 *
 * The scale comes from the view containing the FIRST picked point, so a
 * measurement that crosses into another view still uses one scale. When that
 * view has no scale the result is null and the caller explains why (R7.4).
 */
import type { Point, ViewOut } from "@/lib/api/types";
import { mmPerPt, viewAt } from "./sheet-world";

export interface LengthResult {
  /** Straight-line distance in real mm. */
  distanceMm: number;
  /** Horizontal component in mm (always positive). */
  dxMm: number;
  /** Vertical component in mm (always positive). */
  dyMm: number;
}

/**
 * Measure the real distance between two page points.
 *
 * @param views The sheet revision's views.
 * @param p1 First picked point (decides the scale), page pt.
 * @param p2 Second picked point, page pt.
 * @returns Distance and components in mm, or null when the first point's view has no scale.
 */
export function measureLength(views: readonly ViewOut[], p1: Point, p2: Point): LengthResult | null {
  const k = mmPerPt(viewAt(views, p1));
  if (k === null) return null;
  const dx = Math.abs(p2[0] - p1[0]) * k;
  const dy = Math.abs(p2[1] - p1[1]) * k;
  return { distanceMm: Math.hypot(dx, dy), dxMm: dx, dyMm: dy };
}

/** Return the area of a polygon in square page points (shoelace formula); 0 for fewer than 3 points. */
export function polygonAreaPt2(points: readonly Point[]): number {
  if (points.length < 3) return 0;
  let sum = 0;
  for (let i = 0; i < points.length; i++) {
    const [x1, y1] = points[i];
    const [x2, y2] = points[(i + 1) % points.length];
    sum += x1 * y2 - x2 * y1;
  }
  return Math.abs(sum) / 2;
}

/**
 * Measure the real area enclosed by picked points.
 *
 * @param views The sheet revision's views.
 * @param points Three or more page points, in order around the shape.
 * @returns Area in square metres, or null when there is no scale at the first point or fewer than 3 points.
 */
export function measureAreaM2(views: readonly ViewOut[], points: readonly Point[]): number | null {
  if (points.length < 3) return null;
  const k = mmPerPt(viewAt(views, points[0]));
  if (k === null) return null;
  return (polygonAreaPt2(points) * k * k) / 1e6;
}

/** Return the centroid of a polygon (falls back to the mean of the points for a degenerate shape). */
export function polygonCentroid(points: readonly Point[]): Point {
  let a = 0;
  let cx = 0;
  let cy = 0;
  for (let i = 0; i < points.length; i++) {
    const [x1, y1] = points[i];
    const [x2, y2] = points[(i + 1) % points.length];
    const cross = x1 * y2 - x2 * y1;
    a += cross;
    cx += (x1 + x2) * cross;
    cy += (y1 + y2) * cross;
  }
  if (Math.abs(a) < 1e-9) {
    const n = Math.max(1, points.length);
    return [points.reduce((s, p) => s + p[0], 0) / n, points.reduce((s, p) => s + p[1], 0) / n];
  }
  return [cx / (3 * a), cy / (3 * a)];
}

const intFormat = new Intl.NumberFormat("en-AU", { maximumFractionDigits: 0 });
const areaFormat = new Intl.NumberFormat("en-AU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Format millimetres for a label, e.g. 12345.6 -> "12,346 mm". */
export function formatMm(mm: number): string {
  return `${intFormat.format(Math.round(mm))} mm`;
}

/** Format square metres for a label, e.g. 12.345 -> "12.35 m²". */
export function formatM2(m2: number): string {
  return `${areaFormat.format(m2)} m²`;
}
