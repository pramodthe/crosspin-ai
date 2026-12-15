import { describe, expect, it } from "vitest";
import type { ViewOut } from "../../lib/api/types";
import { measureLength } from "../../lib/coords";
import { SnapIndex, segmentIntersection, type Segment } from "../../lib/snap";

describe("segment intersection", () => {
  it("finds crossings and ignores misses and parallels", () => {
    expect(segmentIntersection([0, 0, 10, 10], [0, 10, 10, 0])).toEqual([5, 5]);
    expect(segmentIntersection([0, 0, 10, 0], [0, 5, 10, 5])).toBeNull();
    expect(segmentIntersection([0, 0, 4, 4], [6, 0, 10, -4])).toBeNull();
    expect(segmentIntersection([0, 0, 0, 0], [0, 0, 1, 1])).toBeNull();
  });
});

describe("snap search", () => {
  // A cross: horizontal line 0..100 at y=50, vertical line 0..100 at x=50,
  // plus a separate short line ending at (90, 90).
  const segments: Segment[] = [
    [0, 50, 100, 50],
    [50, 0, 50, 100],
    [70, 90, 90, 90],
  ];
  const index = new SnapIndex(segments);

  it("snaps to the nearest line end", () => {
    const c = index.find([88, 91], 5);
    expect(c?.kind).toBe("endpoint");
    expect(c?.pt).toEqual([90, 90]);
  });

  it("ranks end point over intersection over midpoint", () => {
    // Near (50, 50): the intersection and both midpoints coincide there; no end nearby.
    const c = index.candidates([51, 49], 5);
    expect(c[0].kind).toBe("intersection");
    expect(c[0].pt).toEqual([50, 50]);
    expect(c.some((x) => x.kind === "midpoint")).toBe(true);
    // An end point inside the radius beats a closer midpoint.
    const ends = new SnapIndex([
      [0, 0, 20, 0], // midpoint (10, 0)
      [12, 3, 12, 30], // end (12, 3)
    ]);
    const best = ends.find([10.5, 0.5], 5);
    expect(best?.kind).toBe("endpoint");
    expect(best?.pt).toEqual([12, 3]);
  });

  it("lets a clearly nearer intersection beat a line end", () => {
    // Cross at (0, 0); a separate short line ends at distance d from the cursor.
    const cross: Segment[] = [
      [-50, 0, 50, 0],
      [0, -50, 0, 50],
    ];
    const near = new SnapIndex([...cross, [2, 0.0001, 2, 30]]);
    expect(near.find([0, 0], 10)?.kind).toBe("endpoint"); // 2 away: within the 3 (30 %) handicap
    const far = new SnapIndex([...cross, [4, 0.0001, 4, 30]]);
    const best = far.find([0, 0], 10);
    expect(best?.kind).toBe("intersection"); // 4 away: the intersection under the cursor wins
    expect(best?.pt).toEqual([0, 0]);
  });

  it("snaps to midpoints when nothing better is near", () => {
    const c = index.find([80, 89], 3);
    expect(c?.kind).toBe("midpoint");
    expect(c?.pt).toEqual([80, 90]);
  });

  it("returns nothing outside the radius", () => {
    expect(index.find([20, 20], 5)).toBeNull();
    expect(new SnapIndex([]).find([0, 0], 10)).toBeNull();
  });

  it("measures exactly between two snapped points (R8.4, P8)", () => {
    const plan: ViewOut = {
      id: "v",
      name: "Plan",
      bbox_pt: [0, 0, 1000, 1000],
      scale_denominator: 100,
      origin_pt: [0, 0],
      source: "title_block",
    };
    const wall = new SnapIndex([[100.25, 200.5, 372.75, 200.5]]);
    const a = wall.find([101.9, 202.2], 10 / 0.5);
    const b = wall.find([371.1, 199.0], 10 / 0.5);
    expect(a && b).toBeTruthy();
    const measured = measureLength([plan], a!.pt, b!.pt)!.distanceMm;
    const stored = (372.75 - 100.25) * (25.4 / 72) * 100;
    expect(Math.abs(measured - stored)).toBeLessThan(0.5);
  });

  it("skips malformed segments", () => {
    const i = new SnapIndex([[0, 0, Number.NaN, 1] as Segment, [0, 0, 1, 1]]);
    expect(i.size).toBe(1);
  });
});
