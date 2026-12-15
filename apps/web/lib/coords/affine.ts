/**
 * 2D affine transforms in canvas order `[a, b, c, d, e, f]`:
 *
 *     x' = a * x + c * y + e
 *     y' = b * x + d * y + f
 *
 * The overlay alignment (`Alignment.transform`) uses this order and maps a
 * point on the OTHER sheet's page (points) to the BASE sheet's page (points).
 * The same numbers can be passed straight to `CanvasRenderingContext2D.transform`.
 */
import type { BBox, Point } from "@/lib/api/types";

export type Affine = [number, number, number, number, number, number];

export const IDENTITY: Affine = [1, 0, 0, 1, 0, 0];

/** Apply a transform to one point. */
export function applyAffine(t: Affine, p: Point): Point {
  return [t[0] * p[0] + t[2] * p[1] + t[4], t[1] * p[0] + t[3] * p[1] + t[5]];
}

/**
 * Compose two transforms: the result applies `second` after `first`.
 *
 * `multiplyAffine(first, second)(p) == second(first(p))`.
 */
export function multiplyAffine(first: Affine, second: Affine): Affine {
  const [a1, b1, c1, d1, e1, f1] = first;
  const [a2, b2, c2, d2, e2, f2] = second;
  return [
    a2 * a1 + c2 * b1,
    b2 * a1 + d2 * b1,
    a2 * c1 + c2 * d1,
    b2 * c1 + d2 * d1,
    a2 * e1 + c2 * f1 + e2,
    b2 * e1 + d2 * f1 + f2,
  ];
}

/**
 * Return the inverse transform.
 *
 * @throws Error when the transform is singular (it squashes the plane to a line).
 */
export function invertAffine(t: Affine): Affine {
  const [a, b, c, d, e, f] = t;
  const det = a * d - b * c;
  if (Math.abs(det) < 1e-12) throw new Error("Transform cannot be inverted");
  const ia = d / det;
  const ib = -b / det;
  const ic = -c / det;
  const id = a / det;
  return [ia, ib, ic, id, -(ia * e + ic * f), -(ib * e + id * f)];
}

/** Return the uniform scale of a transform (square root of |determinant|), e.g. 1.0 for a pure move. */
export function affineScale(t: Affine): number {
  return Math.sqrt(Math.abs(t[0] * t[3] - t[1] * t[2]));
}

/** Return the bounding box of a transformed box (all four corners are mapped). */
export function transformBBox(t: Affine, box: BBox): BBox {
  const corners: Point[] = [
    [box[0], box[1]],
    [box[2], box[1]],
    [box[2], box[3]],
    [box[0], box[3]],
  ].map((p) => applyAffine(t, p as Point));
  const xs = corners.map((p) => p[0]);
  const ys = corners.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/**
 * Find the similarity transform (move, rotation, uniform scale) that maps two points onto two others.
 *
 * Used to preview a manual alignment; the server computes the stored one.
 *
 * @param from Two points in the source space, e.g. picked on the other sheet.
 * @param to The matching two points in the target space, e.g. on the base sheet.
 * @returns The transform with `to[i] == applyAffine(t, from[i])`.
 * @throws Error when the two source points coincide.
 */
export function similarityFromPairs(from: [Point, Point], to: [Point, Point]): Affine {
  const [p1, p2] = from;
  const [q1, q2] = to;
  const vx = p2[0] - p1[0];
  const vy = p2[1] - p1[1];
  const wx = q2[0] - q1[0];
  const wy = q2[1] - q1[1];
  const len2 = vx * vx + vy * vy;
  if (len2 < 1e-12) throw new Error("The two points must be different");
  // Complex division w / v gives scale * (cos, sin).
  const a = (wx * vx + wy * vy) / len2;
  const b = (wy * vx - wx * vy) / len2;
  // x' = a x - b y + e ; y' = b x + a y + f  ->  canvas order [a, b, -b, a, e, f]
  const e = q1[0] - (a * p1[0] - b * p1[1]);
  const f = q1[1] - (b * p1[0] + a * p1[1]);
  return [a, b, -b, a, e, f];
}
