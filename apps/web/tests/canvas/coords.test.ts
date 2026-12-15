import { describe, expect, it } from "vitest";
import type { Point, ViewOut } from "../../lib/api/types";
import {
  IDENTITY,
  MM_PER_PT,
  affineScale,
  applyAffine,
  bboxPtToMm,
  fitBox,
  fitBoxInside,
  invertAffine,
  multiplyAffine,
  padBox,
  panBy,
  primaryScale,
  ptToMm,
  ptToScreen,
  ptToWorld,
  screenToPt,
  similarityFromPairs,
  transformBBox,
  viewAt,
  visibleRegion,
  worldToPt,
  zoomAbout,
  type Affine,
  type ScreenView,
} from "../../lib/coords";

function view(partial: Partial<ViewOut>): ViewOut {
  return {
    id: "v",
    name: "Plan",
    bbox_pt: [0, 0, 2384, 1684],
    scale_denominator: 100,
    origin_pt: [0, 0],
    source: "title_block",
    ...partial,
  };
}

describe("sheet to world", () => {
  it("uses the contract formula", () => {
    const v = view({ origin_pt: [100, 50] });
    const mm = ptToWorld(v, [172, 122]) as Point;
    // 72 pt = 1 inch = 25.4 mm on paper, x100 at 1:100
    expect(mm[0]).toBeCloseTo(2540, 9);
    expect(mm[1]).toBeCloseTo(2540, 9);
    expect(MM_PER_PT * 100).toBeCloseTo(35.2777, 3);
  });

  it("round trips within 0.01 mm (design P7)", () => {
    const views = [view({ origin_pt: [123.4, 56.7] }), view({ id: "d", bbox_pt: [1800, 1200, 2300, 1600], scale_denominator: 20, origin_pt: [1800, 1200] })];
    for (let i = 0; i < 500; i++) {
      const pt: Point = [Math.random() * 2384, Math.random() * 1684];
      const v = viewAt(views, pt) as ViewOut;
      const mm = ptToWorld(v, pt) as Point;
      const back = worldToPt(v, mm) as Point;
      const again = ptToWorld(v, back) as Point;
      expect(Math.abs(again[0] - mm[0])).toBeLessThan(0.01);
      expect(Math.abs(again[1] - mm[1])).toBeLessThan(0.01);
      expect(Math.abs(back[0] - pt[0])).toBeLessThan(1e-6);
    }
  });

  it("picks the smallest containing view", () => {
    const plan = view({ id: "plan" });
    const detail = view({ id: "detail", bbox_pt: [1800, 1200, 2300, 1600], scale_denominator: 20 });
    expect(viewAt([plan, detail], [2000, 1300])?.id).toBe("detail");
    expect(viewAt([plan, detail], [100, 100])?.id).toBe("plan");
    expect(viewAt([detail], [100, 100])).toBeNull();
  });

  it("returns null without a scale or outside every view", () => {
    expect(ptToMm([view({ scale_denominator: null })], [10, 10])).toBeNull();
    expect(ptToMm([view({ bbox_pt: [0, 0, 10, 10] })], [50, 50])).toBeNull();
    expect(bboxPtToMm([view({ scale_denominator: null })], [0, 0, 10, 10])).toBeNull();
  });

  it("converts boxes and finds the main scale", () => {
    const views = [view({}), view({ id: "d", bbox_pt: [0, 0, 100, 100], scale_denominator: 20 })];
    const box = bboxPtToMm(views, [200, 200, 272, 272]) as number[];
    expect(box[2] - box[0]).toBeCloseTo(2540, 6);
    expect(primaryScale(views)).toBe(100);
    expect(primaryScale([view({ scale_denominator: null })])).toBeNull();
  });
});

describe("page to screen", () => {
  const v: ScreenView = { centerPt: [1000, 800], zoom: 0.5, widthPx: 1200, heightPx: 800 };

  it("maps the centre to the canvas middle and round trips", () => {
    expect(ptToScreen(v, [1000, 800])).toEqual([600, 400]);
    const p: Point = [1234.5, 456.7];
    const back = screenToPt(v, ptToScreen(v, p));
    expect(back[0]).toBeCloseTo(p[0], 9);
    expect(back[1]).toBeCloseTo(p[1], 9);
  });

  it("reports the visible region", () => {
    expect(visibleRegion(v)).toEqual([-200, 0, 2200, 1600]);
  });

  it("zooms about the cursor", () => {
    const cursor: Point = [100, 700];
    const before = screenToPt(v, cursor);
    const z = zoomAbout(v, cursor, 2, 0.01, 100);
    expect(z.zoom).toBe(1);
    const after = screenToPt(z, cursor);
    expect(after[0]).toBeCloseTo(before[0], 9);
    expect(after[1]).toBeCloseTo(before[1], 9);
    expect(zoomAbout(v, cursor, 1000, 0.01, 4).zoom).toBe(4);
  });

  it("pans so content follows the pointer", () => {
    const moved = panBy(v, 50, -20);
    const p: Point = [900, 900];
    const a = ptToScreen(v, p);
    const b = ptToScreen(moved, p);
    expect(b[0] - a[0]).toBeCloseTo(50, 9);
    expect(b[1] - a[1]).toBeCloseTo(-20, 9);
  });

  it("fits a box with padding", () => {
    const f = fitBox([0, 0, 2384, 1684], 1200, 800, 20);
    expect(f.centerPt).toEqual([1192, 842]);
    expect(f.zoom).toBeCloseTo(Math.min(1160 / 2384, 760 / 1684), 12);
    expect(fitBox([0, 0, 1, 1], 1200, 800, 0, 8).zoom).toBe(8);
    const p = padBox([100, 100, 110, 104], 0.5, 160);
    expect(p[2] - p[0]).toBe(160);
    expect((p[0] + p[2]) / 2).toBe(105);
  });
});

describe("fitting clear of the floating chrome", () => {
  const sheet: [number, number, number, number] = [0, 0, 2384, 1684];

  it("matches a plain fit when the insets are equal on every side", () => {
    const a = fitBoxInside(sheet, 1200, 800, { top: 20, right: 20, bottom: 20, left: 20 });
    const b = fitBox(sheet, 1200, 800, 20);
    expect(a.zoom).toBeCloseTo(b.zoom);
    expect(a.centerPt[0]).toBeCloseTo(b.centerPt[0]);
    expect(a.centerPt[1]).toBeCloseTo(b.centerPt[1]);
  });

  it("puts the box in the middle of the free area", () => {
    const insets = { top: 68, right: 400, bottom: 68, left: 24 };
    const f = fitBoxInside(sheet, 1200, 800, insets);
    const v = { centerPt: f.centerPt, zoom: f.zoom, widthPx: 1200, heightPx: 800 };
    const [x0, y0] = ptToScreen(v, [0, 0]);
    const [x1, y1] = ptToScreen(v, [2384, 1684]);
    // inside the free area
    expect(x0).toBeGreaterThanOrEqual(24 - 1e-6);
    expect(x1).toBeLessThanOrEqual(1200 - 400 + 1e-6);
    expect(y0).toBeGreaterThanOrEqual(68 - 1e-6);
    expect(y1).toBeLessThanOrEqual(800 - 68 + 1e-6);
    // and centred in it
    expect((x0 + x1) / 2).toBeCloseTo((24 + 800) / 2);
    expect((y0 + y1) / 2).toBeCloseTo(400);
  });

  it("respects the zoom limit and survives insets larger than the canvas", () => {
    expect(fitBoxInside([0, 0, 1, 1], 1200, 800, { top: 0, right: 0, bottom: 0, left: 0 }, 8).zoom).toBe(8);
    const f = fitBoxInside(sheet, 100, 100, { top: 80, right: 80, bottom: 80, left: 80 });
    expect(Number.isFinite(f.zoom) && f.zoom > 0).toBe(true);
  });
});

describe("affine transforms", () => {
  const t: Affine = [0.8, 0.6, -0.6, 0.8, 120, -40]; // rotation with scale 1 and a move

  it("applies canvas order", () => {
    expect(applyAffine([2, 0, 0, 3, 10, 20], [1, 1])).toEqual([12, 23]);
    expect(applyAffine([1, 0, 1, 1, 0, 0], [1, 2])).toEqual([3, 2]); // x' = x + y
  });

  it("inverts and composes", () => {
    const inv = invertAffine(t);
    const p: Point = [33, -7];
    const back = applyAffine(inv, applyAffine(t, p));
    expect(back[0]).toBeCloseTo(p[0], 9);
    expect(back[1]).toBeCloseTo(p[1], 9);
    const both = multiplyAffine(t, inv);
    both.forEach((n, i) => expect(n).toBeCloseTo(IDENTITY[i], 9));
    const s: Affine = [2, 0, 0, 2, 5, 5];
    const ts = multiplyAffine(t, s); // t first, then s
    const q = applyAffine(ts, p);
    const expected = applyAffine(s, applyAffine(t, p));
    expect(q[0]).toBeCloseTo(expected[0], 9);
    expect(q[1]).toBeCloseTo(expected[1], 9);
    expect(() => invertAffine([1, 2, 2, 4, 0, 0])).toThrow();
  });

  it("measures scale and maps boxes", () => {
    expect(affineScale(t)).toBeCloseTo(1, 12);
    expect(affineScale([2, 0, 0, 2, 0, 0])).toBe(2);
    expect(transformBBox([1, 0, 0, 1, 10, 20], [0, 0, 5, 5])).toEqual([10, 20, 15, 25]);
    const rotated = transformBBox([0, 1, -1, 0, 0, 0], [0, 0, 10, 20]); // 90 degrees
    expect(rotated).toEqual([-20, 0, 0, 10]);
  });

  it("solves a similarity from two point pairs", () => {
    const from: [Point, Point] = [
      [100, 100],
      [500, 400],
    ];
    const to: [Point, Point] = [applyAffine(t, from[0]), applyAffine(t, from[1])];
    const s = similarityFromPairs(from, to);
    s.forEach((n, i) => expect(n).toBeCloseTo(t[i], 9));
    expect(() => similarityFromPairs([from[0], from[0]], to)).toThrow();
  });
});
