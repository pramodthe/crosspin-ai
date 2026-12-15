import { describe, expect, it } from "vitest";
import { layoutGraph, nodeBox, NODE_H, NODE_W, shortLabel, type GraphLayout } from "../../components/knowledge/graph-layout";
import type { KnowledgeGraph, KnowledgeGraphEdge, KnowledgeGraphNode } from "../../lib/api/types";

const node = (id: string, kind: KnowledgeGraphNode["kind"] = "element", label = id): KnowledgeGraphNode => ({
  id,
  kind,
  label,
  sub_label: null,
  project_id: "p",
  sheet_revision_id: null,
  bbox_pt: null,
  colour: null,
});

const edge = (from: string, to: string, relation = "scheduled_by"): KnowledgeGraphEdge => ({ from, to, relation, basis: null, confidence: 1 });

/** A graph of `count` nodes: a centre, `inner` neighbours, and the rest hanging off those neighbours in turn. */
function starGraph(count: number, inner: number): KnowledgeGraph {
  const nodes = [node("c", "element", "W3")];
  const edges: KnowledgeGraphEdge[] = [];
  for (let i = 0; i < inner; i++) {
    nodes.push(node(`n${i}`, i % 2 ? "sheet" : "element", `A-${500 + i}`));
    edges.push(edge("c", `n${i}`));
  }
  for (let i = 0; nodes.length < count; i++) {
    nodes.push(node(`m${i}`, i % 3 === 0 ? "issue" : "rule", `Issue ${i + 1}`));
    edges.push(edge(`n${i % inner}`, `m${i}`, i % 2 ? "supports" : "evidence"));
  }
  return { center: "c", nodes, edges };
}

function overlappingPairs(layout: GraphLayout): [string, string][] {
  const out: [string, string][] = [];
  for (let i = 0; i < layout.nodes.length; i++) {
    for (let j = i + 1; j < layout.nodes.length; j++) {
      const a = nodeBox(layout.nodes[i]);
      const b = nodeBox(layout.nodes[j]);
      if (a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1) out.push([layout.nodes[i].node.id, layout.nodes[j].node.id]);
    }
  }
  return out;
}

function expectInside(layout: GraphLayout) {
  for (const n of layout.nodes) {
    const b = nodeBox(n);
    expect(b.x0).toBeGreaterThanOrEqual(0);
    expect(b.y0).toBeGreaterThanOrEqual(0);
    expect(b.x1).toBeLessThanOrEqual(layout.width);
    expect(b.y1).toBeLessThanOrEqual(layout.height);
  }
}

describe("layoutGraph", () => {
  it("places a 30-node graph with no two nodes overlapping", () => {
    const layout = layoutGraph(starGraph(30, 9));
    expect(layout.nodes).toHaveLength(30);
    expect(overlappingPairs(layout)).toEqual([]);
    expectInside(layout);
  });

  it("stays overlap-free for other shapes of graph", () => {
    const shapes: KnowledgeGraph[] = [
      starGraph(30, 2), // two hubs with fourteen children each
      starGraph(30, 29), // everything one link from the centre
      starGraph(12, 5),
      starGraph(45, 6),
      // a chain: every node on a ring of its own
      { center: "a0", nodes: Array.from({ length: 8 }, (_, i) => node(`a${i}`)), edges: Array.from({ length: 7 }, (_, i) => edge(`a${i}`, `a${i + 1}`)) },
      // nothing linked at all
      { center: null, nodes: Array.from({ length: 30 }, (_, i) => node(`x${i}`)), edges: [] },
    ];
    for (const graph of shapes) {
      const layout = layoutGraph(graph);
      expect(layout.nodes).toHaveLength(graph.nodes.length);
      expect(overlappingPairs(layout)).toEqual([]);
      expectInside(layout);
    }
  });

  it("keeps a 30-node graph within a landscape panel", () => {
    const layout = layoutGraph(starGraph(30, 9));
    expect(layout.width).toBeLessThanOrEqual(1100);
    expect(layout.height).toBeLessThanOrEqual(640);
    expect(layout.width).toBeGreaterThan(layout.height);
  });

  it("puts the centre in the middle and rings by distance from it", () => {
    const layout = layoutGraph(starGraph(30, 9));
    const centre = layout.nodes.find((n) => n.node.id === "c")!;
    expect(centre.isCenter).toBe(true);
    expect(centre.ring).toBe(0);
    expect(Math.abs(centre.x - layout.width / 2)).toBeLessThan(NODE_W);
    expect(Math.abs(centre.y - layout.height / 2)).toBeLessThan(NODE_H);
    expect(layout.nodes.filter((n) => n.ring === 1).map((n) => n.node.id).sort()).toEqual(Array.from({ length: 9 }, (_, i) => `n${i}`).sort());
    expect(layout.nodes.filter((n) => n.ring === 2)).toHaveLength(20);
    expect(layout.nodes.filter((n) => n.isCenter)).toHaveLength(1);
  });

  it("places children near their parent", () => {
    const layout = layoutGraph(starGraph(30, 9));
    const at = new Map(layout.nodes.map((n) => [n.node.id, n]));
    const ring1 = layout.nodes.filter((n) => n.ring === 1);
    let nearest = 0;
    const children = layout.nodes.filter((n) => n.ring === 2);
    for (const child of children) {
      const parentId = `n${Number(child.node.id.slice(1)) % 9}`;
      const dist = (o: { x: number; y: number }) => Math.hypot(o.x - child.x, o.y - child.y);
      const closest = ring1.reduce((best, n) => (dist(n) < dist(best) ? n : best), ring1[0]);
      if (closest.node.id === parentId || dist(at.get(parentId)!) < dist(closest) * 1.6) nearest += 1;
    }
    expect(nearest / children.length).toBeGreaterThan(0.8);
  });

  it("is the same every time for the same graph", () => {
    expect(layoutGraph(starGraph(30, 9))).toEqual(layoutGraph(starGraph(30, 9)));
  });

  it("stays small for a small graph", () => {
    const layout = layoutGraph(starGraph(5, 4));
    expect(layout.width).toBeLessThan(520);
    expect(layout.height).toBeLessThan(320);
    expect(layout.edges.every((e) => e.labelShown)).toBe(true);
  });

  it("uses the most linked node as the middle when no centre is named, without flagging it", () => {
    const layout = layoutGraph({ center: null, nodes: [node("a"), node("hub"), node("b"), node("c")], edges: [edge("a", "hub"), edge("hub", "b"), edge("c", "hub")] });
    expect(layout.nodes.find((n) => n.node.id === "hub")!.ring).toBe(0);
    expect(layout.nodes.some((n) => n.isCenter)).toBe(false);
  });

  it("puts nodes the centre does not reach on an outer ring, marked as not linked", () => {
    const layout = layoutGraph({ center: "c", nodes: [node("c"), node("n"), node("far1"), node("far2")], edges: [edge("c", "n"), edge("far1", "far2")] });
    const far = layout.nodes.filter((n) => !n.linked).map((n) => n.node.id);
    expect(far.sort()).toEqual(["far1", "far2"]);
    expect(layout.nodes.find((n) => n.node.id === "far1")!.ring).toBe(2);
    expect(layout.edges).toHaveLength(2);
    expect(overlappingPairs(layout)).toEqual([]);
  });

  it("drops duplicate nodes and edges that name a missing node or loop back", () => {
    const layout = layoutGraph({
      center: "a",
      nodes: [node("a"), node("b"), node("a")],
      edges: [edge("a", "b"), edge("a", "b"), edge("a", "ghost"), edge("b", "b"), edge("b", "a", "supports")],
    });
    expect(layout.nodes.map((n) => n.node.id)).toEqual(["a", "b"]);
    expect(layout.edges.map((e) => e.key)).toEqual(["a|b|scheduled_by", "b|a|supports"]);
  });

  it("writes relations in words and never lets two shown edge labels overlap", () => {
    const layout = layoutGraph(starGraph(30, 9));
    expect(layout.edges[0].label).toBe("scheduled by");
    const shown = layout.edges.filter((e) => e.labelShown);
    expect(shown.length).toBeGreaterThan(0);
    for (let i = 0; i < shown.length; i++) {
      for (let j = i + 1; j < shown.length; j++) {
        const a = shown[i];
        const b = shown[j];
        const apart = Math.abs(a.labelX - b.labelX) >= (a.labelW + b.labelW) / 2 || Math.abs(a.labelY - b.labelY) >= 14;
        expect(apart).toBe(true);
      }
    }
  });

  it("returns an empty drawing for an empty or missing graph", () => {
    expect(layoutGraph({ center: null, nodes: [], edges: [] })).toEqual({ width: 0, height: 0, nodes: [], edges: [] });
    expect(layoutGraph(null)).toEqual({ width: 0, height: 0, nodes: [], edges: [] });
  });

  it("places a single node on its own", () => {
    const layout = layoutGraph({ center: "only", nodes: [node("only")], edges: [] });
    expect(layout.nodes).toHaveLength(1);
    expect(layout.width).toBeGreaterThanOrEqual(NODE_W);
    expectInside(layout);
  });
});

describe("shortLabel", () => {
  it("cuts long labels and leaves short ones", () => {
    expect(shortLabel("W3")).toBe("W3");
    expect(shortLabel("Window schedule row")).toBe("Window sched…");
    expect(shortLabel("Window schedule row").length).toBeLessThanOrEqual(13);
  });
});
