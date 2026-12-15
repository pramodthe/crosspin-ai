import { describe, expect, it } from "vitest";
import type { ViewOut } from "../../lib/api/types";
import { formatM2, formatMm, measureAreaM2, measureLength, polygonAreaPt2, polygonCentroid } from "../../lib/coords";

const plan: ViewOut = {
  id: "plan",
  name: "Plan",
  bbox_pt: [0, 0, 2384, 1684],
  scale_denominator: 100,
  origin_pt: [0, 0],
  source: "title_block",
};
const unscaled: ViewOut = { ...plan, id: "nts", scale_denominator: null };

describe("measure length", () => {
  it("gives distance and components in mm", () => {
    // 72 pt across and 0 down at 1:100 = 2540 mm
    const r = measureLength([plan], [100, 100], [172, 100]);
    expect(r?.distanceMm).toBeCloseTo(2540, 6);
    expect(r?.dxMm).toBeCloseTo(2540, 6);
    expect(r?.dyMm).toBe(0);
    // 3-4-5 triangle, components always positive
    const k = (25.4 / 72) * 100;
    const t = measureLength([plan], [400, 400], [400 - 30, 400 + 40]);
    expect(t?.distanceMm).toBeCloseTo(50 * k, 6);
    expect(t?.dxMm).toBeCloseTo(30 * k, 6);
    expect(t?.dyMm).toBeCloseTo(40 * k, 6);
  });

  it("is unavailable without a scale (R7.4)", () => {
    expect(measureLength([unscaled], [0, 0], [10, 10])).toBeNull();
    expect(measureLength([], [0, 0], [10, 10])).toBeNull();
  });

  it("uses the view of the first point", () => {
    const detail: ViewOut = { ...plan, id: "detail", bbox_pt: [0, 0, 200, 200], scale_denominator: 20 };
    const r = measureLength([plan, detail], [100, 100], [172, 100]);
    expect(r?.distanceMm).toBeCloseTo(508, 6);
  });
});

describe("measure area", () => {
  it("uses the shoelace formula", () => {
    expect(polygonAreaPt2([[0, 0], [10, 0], [10, 10], [0, 10]])).toBe(100);
    expect(polygonAreaPt2([[0, 0], [0, 10], [10, 10], [10, 0]])).toBe(100); // either winding
    expect(polygonAreaPt2([[0, 0], [10, 0]])).toBe(0);
  });

  it("converts to square metres", () => {
    // 72 x 72 pt square at 1:100 = 2.54 m x 2.54 m
    const a = measureAreaM2([plan], [[0, 0], [72, 0], [72, 72], [0, 72]]);
    expect(a).toBeCloseTo(2.54 * 2.54, 9);
    expect(measureAreaM2([unscaled], [[0, 0], [72, 0], [72, 72]])).toBeNull();
    expect(measureAreaM2([plan], [[0, 0], [72, 0]])).toBeNull();
  });

  it("finds a centroid for the label", () => {
    expect(polygonCentroid([[0, 0], [10, 0], [10, 10], [0, 10]])).toEqual([5, 5]);
    expect(polygonCentroid([[0, 0], [10, 0], [20, 0]])).toEqual([10, 0]);
  });
});

describe("labels", () => {
  it("formats mm and m2", () => {
    expect(formatMm(12345.6)).toBe("12,346 mm");
    expect(formatMm(900)).toBe("900 mm");
    expect(formatM2(12.345)).toBe("12.35 m²");
  });
});
