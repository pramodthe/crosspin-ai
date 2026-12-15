import { describe, expect, it } from "vitest";
import type { BBox } from "../../lib/api/types";
import { CLOUD_MAX_SIDE_PT, cloudChord, cloudPath, cloudScallops, markupOutline, markupShape, quantizeZoom } from "../../components/canvas/markup-geometry";

function onEdge(box: BBox, p: [number, number]): boolean {
  const eps = 1e-6;
  const inX = p[0] >= box[0] - eps && p[0] <= box[2] + eps;
  const inY = p[1] >= box[1] - eps && p[1] <= box[3] + eps;
  const onVertical = Math.abs(p[0] - box[0]) < eps || Math.abs(p[0] - box[2]) < eps;
  const onHorizontal = Math.abs(p[1] - box[1]) < eps || Math.abs(p[1] - box[3]) < eps;
  return (onVertical && inY) || (onHorizontal && inX);
}

describe("markup shape", () => {
  it("draws a cloud around compact boxes", () => {
    expect(markupShape(32, 14)).toBe("cloud");
    expect(markupShape(120, 90)).toBe("cloud");
  });

  it("uses a rounded rectangle for long or very flat boxes", () => {
    expect(markupShape(CLOUD_MAX_SIDE_PT + 1, 200)).toBe("rect");
    expect(markupShape(300, 12)).toBe("rect"); // a schedule row
    expect(markupShape(12, 300)).toBe("rect");
  });
});

describe("markup outline", () => {
  it("pads the evidence by 6 pt when zoomed in", () => {
    expect(markupOutline([100, 100, 160, 140], 2)).toEqual([94, 94, 166, 146]);
  });

  it("accepts a box given back to front", () => {
    expect(markupOutline([160, 140, 100, 100], 2)).toEqual([94, 94, 166, 146]);
  });

  it("keeps a clickable size on screen when zoomed far out", () => {
    const zoom = 0.25;
    const [x0, y0, x1, y1] = markupOutline([100, 100, 110, 104], zoom);
    expect((x1 - x0) * zoom).toBeGreaterThanOrEqual(28 - 1e-9);
    expect((y1 - y0) * zoom).toBeGreaterThanOrEqual(20 - 1e-9);
    // still centred on the evidence
    expect((x0 + x1) / 2).toBeCloseTo(105);
    expect((y0 + y1) / 2).toBeCloseTo(102);
  });
});

describe("cloud path", () => {
  const box: BBox = [10, 20, 70, 44];

  it("splits each side into equal scallops that meet at the corners", () => {
    const { points, radii } = cloudScallops(box, 12);
    // 60 wide -> 5 per long side, 24 tall -> 2 per short side
    expect(points).toHaveLength(14);
    expect(radii).toHaveLength(14);
    expect(points[0]).toEqual([10, 20]);
    expect(points[5]).toEqual([70, 20]);
    expect(points[7]).toEqual([70, 44]);
    expect(points[12]).toEqual([10, 44]);
    for (const p of points) expect(onEdge(box, p)).toBe(true);
  });

  it("keeps every arc drawable: radius at least half its chord", () => {
    const { points, radii } = cloudScallops(box, 12);
    points.forEach((p, i) => {
      const q = points[(i + 1) % points.length];
      const chord = Math.hypot(q[0] - p[0], q[1] - p[1]);
      expect(radii[i]).toBeGreaterThanOrEqual(chord / 2);
      expect(radii[i]).toBeLessThan(chord);
    });
  });

  it("gives a tiny box at least one scallop per side", () => {
    expect(cloudScallops([0, 0, 3, 2], 12).points).toHaveLength(4);
  });

  it("writes a closed path of outward arcs", () => {
    const d = cloudPath(box, 12);
    expect(d.startsWith("M10 20 A")).toBe(true);
    expect(d.endsWith("Z")).toBe(true);
    const arcs = d.match(/A[^AZ]+/g) ?? [];
    expect(arcs).toHaveLength(14);
    // small arc, clockwise sweep: bulges away from the box
    for (const a of arcs) expect(a).toMatch(/^A[\d.]+ [\d.]+ 0 0 1 /);
    // the last arc returns to the start
    expect(arcs[arcs.length - 1].trim().endsWith("10 20")).toBe(true);
  });

  it("uses more scallops for a bigger box and fewer for a bigger chord", () => {
    const small = cloudScallops([0, 0, 60, 30], 12).points.length;
    expect(cloudScallops([0, 0, 120, 60], 12).points.length).toBeGreaterThan(small);
    expect(cloudScallops([0, 0, 60, 30], 30).points.length).toBeLessThan(small);
  });
});

describe("zoom helpers", () => {
  it("holds the scallop between 9 and 20 px on screen", () => {
    expect(cloudChord(1)).toBe(12);
    expect(cloudChord(0.25) * 0.25).toBeCloseTo(9);
    expect(cloudChord(8) * 8).toBeCloseTo(20);
  });

  it("rounds zoom to quarter octaves", () => {
    expect(quantizeZoom(1)).toBe(1);
    expect(quantizeZoom(1.05)).toBe(1);
    expect(quantizeZoom(2 ** 0.25)).toBeCloseTo(2 ** 0.25);
    expect(quantizeZoom(1.95)).toBe(2);
  });
});
