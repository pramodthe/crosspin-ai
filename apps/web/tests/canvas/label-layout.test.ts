import { describe, expect, it } from "vitest";
import { layoutLabels, type LabelSpec } from "../../components/canvas/label-layout";

function label(id: string, at: [number, number], priority: number, extra: Partial<LabelSpec> = {}): LabelSpec {
  return { id, size: [80, 18], candidates: [{ anchor: at, offset: [0, -22] }], priority, ...extra };
}

function rect(l: LabelSpec, placed: { anchor: [number, number]; offset: [number, number] }, zoom: number) {
  const x = placed.anchor[0] * zoom + placed.offset[0];
  const y = placed.anchor[1] * zoom + placed.offset[1];
  return [x, y, x + l.size[0], y + l.size[1]];
}

describe("label collision avoidance", () => {
  it("leaves labels that are apart where they asked to be", () => {
    const out = layoutLabels([label("a", [0, 0], 1), label("b", [200, 0], 1)], 1);
    expect(out.get("a")?.candidate).toBe(0);
    expect(out.get("b")?.candidate).toBe(0);
  });

  it("hides the lower-priority label on a collision", () => {
    const out = layoutLabels([label("low", [0, 0], 1), label("high", [40, 0], 3)], 1);
    expect(out.get("high")).not.toBeNull();
    expect(out.get("low")).toBeNull();
  });

  it("moves a label to its next place before hiding it", () => {
    const low = label("low", [40, 0], 1, {
      candidates: [
        { anchor: [40, 0], offset: [0, -22] },
        { anchor: [40, 30], offset: [0, 4] },
      ],
    });
    const out = layoutLabels([label("high", [0, 0], 2), low], 1);
    expect(out.get("low")?.candidate).toBe(1);
    expect(out.get("low")?.offset).toEqual([0, 4]);
  });

  it("depends on the zoom: labels that collide zoomed out are free zoomed in", () => {
    const labels = [label("a", [0, 0], 2), label("b", [50, 0], 1)];
    expect(layoutLabels(labels, 1).get("b")).toBeNull(); // 50 px apart, 80 px wide
    expect(layoutLabels(labels, 2).get("b")).not.toBeNull(); // 100 px apart
  });

  it("keeps a gap between neighbours", () => {
    const labels = [label("a", [0, 0], 2), label("b", [81, 0], 1)];
    expect(layoutLabels(labels, 1, 3).get("b")).toBeNull(); // 1 px apart, 3 wanted
    expect(layoutLabels(labels, 1, 0).get("b")).not.toBeNull();
  });

  it("never hides a required label", () => {
    const out = layoutLabels([label("a", [0, 0], 2), label("b", [0, 0], 1, { required: true })], 1);
    expect(out.get("b")?.candidate).toBe(0);
  });

  it("fans required labels on one spot out along their candidates", () => {
    const fan = (id: string): LabelSpec => ({
      id,
      size: [34, 20],
      priority: 0,
      required: true,
      candidates: [0, 1, 2].map((k) => ({ anchor: [100, 100] as [number, number], offset: [-10 + k * 37, -10] as [number, number] })),
    });
    const specs = [fan("a"), fan("b"), fan("c")];
    const out = layoutLabels(specs, 1);
    expect([out.get("a")?.candidate, out.get("b")?.candidate, out.get("c")?.candidate]).toEqual([0, 1, 2]);
    // and no two of the placed rectangles overlap
    const rects = specs.map((s) => rect(s, out.get(s.id)!, 1));
    for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) expect(rects[i][2] <= rects[j][0] || rects[j][2] <= rects[i][0]).toBe(true);
  });

  it("keeps labels off obstacles, except a label's own box", () => {
    // the label sits just above its own box [0,0,100,40]; another box lies where it wants to go
    const own = { id: "a", box: [0, 0, 100, 40] as [number, number, number, number] };
    const other = { id: "b", box: [20, -30, 60, -5] as [number, number, number, number] };
    const spec = label("a", [0, 0], 1, {
      candidates: [
        { anchor: [0, 0], offset: [0, -22] },
        { anchor: [0, 40], offset: [0, 4] },
      ],
    });
    expect(layoutLabels([spec], 1, 3, [own]).get("a")?.candidate).toBe(0); // its own box never blocks it
    expect(layoutLabels([spec], 1, 3, [own, other]).get("a")?.candidate).toBe(1); // moved below
    // with nowhere left it is hidden
    const everywhere = { box: [-500, -500, 500, 500] as [number, number, number, number] };
    expect(layoutLabels([spec], 1, 3, [everywhere]).get("a")).toBeNull();
  });

  it("scales obstacles with the zoom", () => {
    const other = { box: [150, -22, 200, 0] as [number, number, number, number] };
    const spec = label("a", [0, 0], 1); // 80 px wide at x 0..80
    expect(layoutLabels([spec], 1, 3, [other]).get("a")).not.toBeNull(); // obstacle starts at 150 px
    expect(layoutLabels([spec], 0.4, 3, [other]).get("a")).toBeNull(); // obstacle now starts at 60 px
  });

  it("places equal priorities in input order and reports every id", () => {
    const out = layoutLabels([label("first", [0, 0], 1), label("second", [10, 0], 1), { id: "empty", size: [10, 10], candidates: [], priority: 9 }], 1);
    expect(out.get("first")).not.toBeNull();
    expect(out.get("second")).toBeNull();
    expect(out.has("empty")).toBe(true);
    expect(out.get("empty")).toBeNull();
  });
});
