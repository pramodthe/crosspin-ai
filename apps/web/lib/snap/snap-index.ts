/**
 * Snap search over a sheet's stored line geometry (design.md 6.3, R8).
 *
 * Build one `SnapIndex` per sheet revision from `GET /sheet-revisions/{id}/snap`
 * segments (page points), then call `find` on pointer move. Candidates are
 * line ends, midpoints and intersections of two lines near the cursor.
 *
 * Ranking: end point, then intersection, then midpoint, and the nearest within
 * a kind. A lower-ranked candidate still wins when it is clearly nearer: its
 * distance is compared after adding a handicap of 30 % (intersection) or 50 %
 * (midpoint) of the snap radius. Without that, at low zoom a wall corner a
 * couple of pixels away beats the grid intersection right under the cursor.
 *
 * Positions come from the stored geometry, never from the pointer, so a
 * measurement between two snapped points is exact (R8.4).
 */
import RBush from "rbush";
import type { Point } from "@/lib/api/types";

export type Segment = [number, number, number, number];
export type SnapKind = "endpoint" | "intersection" | "midpoint";

export interface SnapCandidate {
  kind: SnapKind;
  /** Snapped page point, from the stored geometry. */
  pt: Point;
  /** Distance from the cursor in page points. */
  distance: number;
}

/** Snap radius in screen pixels (design.md 3 tolerances). */
export const SNAP_RADIUS_PX = 10;

/** Rank of each kind: lower wins. */
export const SNAP_RANK: Record<SnapKind, number> = { endpoint: 0, intersection: 1, midpoint: 2 };

/** Handicap per kind, as a share of the snap radius, added to the distance when ranking. */
export const SNAP_HANDICAP: Record<SnapKind, number> = { endpoint: 0, intersection: 0.3, midpoint: 0.5 };

interface Item {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
  seg: Segment;
}

// Most segments considered for pairwise intersections; keeps dense hatching cheap.
const MAX_PAIR_SEGMENTS = 48;

function distToSegment(p: Point, s: Segment): number {
  const [x0, y0, x1, y1] = s;
  const vx = x1 - x0;
  const vy = y1 - y0;
  const len2 = vx * vx + vy * vy;
  let t = len2 > 0 ? ((p[0] - x0) * vx + (p[1] - y0) * vy) / len2 : 0;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(p[0] - (x0 + t * vx), p[1] - (y0 + t * vy));
}

/**
 * Return where two segments cross, or null when they do not.
 *
 * Parallel and collinear segments return null (their shared ends are already
 * end-point candidates).
 */
export function segmentIntersection(a: Segment, b: Segment): Point | null {
  const [x1, y1, x2, y2] = a;
  const [x3, y3, x4, y4] = b;
  const rx = x2 - x1;
  const ry = y2 - y1;
  const sx = x4 - x3;
  const sy = y4 - y3;
  const denom = rx * sy - ry * sx;
  const scale = Math.hypot(rx, ry) * Math.hypot(sx, sy);
  if (scale === 0 || Math.abs(denom) < 1e-9 * scale) return null;
  const qx = x3 - x1;
  const qy = y3 - y1;
  const t = (qx * sy - qy * sx) / denom;
  const u = (qx * ry - qy * rx) / denom;
  const eps = 1e-9;
  if (t < -eps || t > 1 + eps || u < -eps || u > 1 + eps) return null;
  return [x1 + t * rx, y1 + t * ry];
}

export class SnapIndex {
  private tree = new RBush<Item>();
  /** Number of segments indexed. */
  readonly size: number;

  /**
   * Index the given segments.
   *
   * @param segments Lines in page points, each [x0, y0, x1, y1].
   */
  constructor(segments: readonly Segment[]) {
    const items: Item[] = [];
    for (const s of segments) {
      if (!s || s.length < 4 || s.some((n) => !Number.isFinite(n))) continue;
      items.push({
        minX: Math.min(s[0], s[2]),
        minY: Math.min(s[1], s[3]),
        maxX: Math.max(s[0], s[2]),
        maxY: Math.max(s[1], s[3]),
        seg: [s[0], s[1], s[2], s[3]],
      });
    }
    this.tree.load(items);
    this.size = items.length;
  }

  /**
   * List every snap candidate within a radius, best first.
   *
   * @param pt The cursor in page points.
   * @param radiusPt Search radius in page points (screen radius / zoom).
   * @returns Candidates best first (kind rank with the distance handicap above,
   *   ties broken by rank). Empty if nothing is near.
   */
  candidates(pt: Point, radiusPt: number): SnapCandidate[] {
    if (radiusPt <= 0 || this.size === 0) return [];
    const near = this.tree.search({
      minX: pt[0] - radiusPt,
      minY: pt[1] - radiusPt,
      maxX: pt[0] + radiusPt,
      maxY: pt[1] + radiusPt,
    });
    const out: SnapCandidate[] = [];
    const push = (kind: SnapKind, p: Point) => {
      const d = Math.hypot(p[0] - pt[0], p[1] - pt[1]);
      if (d <= radiusPt) out.push({ kind, pt: p, distance: d });
    };
    const passing: { seg: Segment; d: number }[] = [];
    for (const { seg } of near) {
      push("endpoint", [seg[0], seg[1]]);
      push("endpoint", [seg[2], seg[3]]);
      push("midpoint", [(seg[0] + seg[2]) / 2, (seg[1] + seg[3]) / 2]);
      const d = distToSegment(pt, seg);
      if (d <= radiusPt) passing.push({ seg, d });
    }
    // Only segments passing within the radius can cross inside it.
    passing.sort((a, b) => a.d - b.d);
    const pairs = passing.slice(0, MAX_PAIR_SEGMENTS);
    for (let i = 0; i < pairs.length; i++) {
      for (let j = i + 1; j < pairs.length; j++) {
        const x = segmentIntersection(pairs[i].seg, pairs[j].seg);
        if (x) push("intersection", x);
      }
    }
    const score = (c: SnapCandidate) => c.distance + SNAP_HANDICAP[c.kind] * radiusPt;
    out.sort((a, b) => score(a) - score(b) || SNAP_RANK[a.kind] - SNAP_RANK[b.kind]);
    return out;
  }

  /**
   * Find the best snap point near the cursor.
   *
   * @param pt The cursor in page points.
   * @param radiusPt Search radius in page points, e.g. SNAP_RADIUS_PX / zoom.
   * @returns The winning candidate, or null when nothing is within the radius.
   */
  find(pt: Point, radiusPt: number): SnapCandidate | null {
    return this.candidates(pt, radiusPt)[0] ?? null;
  }
}
