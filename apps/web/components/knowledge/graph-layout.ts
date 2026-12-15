/**
 * Where the nodes and edges of a knowledge graph go on screen.
 *
 * The layout is radial: the centre node in the middle, what it links to on a
 * first ring, what those link to on a second, and anything not connected to
 * the centre on an outer ring. Rings are ellipses, wider than tall, because a
 * node with its label is wider than tall; that packs about thirty nodes into
 * a landscape panel without any two touching. Nothing here draws: the result
 * is plain numbers for `GraphView` to render, so the layout can be tested.
 */
import type { KnowledgeGraph, KnowledgeGraphEdge, KnowledgeGraphNode } from "@/lib/api/types";
import { relationLabel } from "./knowledge-utils";

/** The box one node needs, label included, in pixels. */
export const NODE_W = 88;
export const NODE_H = 50;
/** The node's shape sits above its label: its centre is this far above the box's centre. */
export const SHAPE_DY = -8;
export const SHAPE_R = 13;
export const CENTER_R = 17;
/** The label's vertical centre, measured from the box's centre. */
export const LABEL_DY = 17;
/** Labels longer than this many characters are cut with an ellipsis; the full text stays in the tooltip. */
export const LABEL_MAX_CHARS = 13;

const PADDING = 14;
const RING_1 = 1.8; // the first ring's size, in node boxes
const RING_STEP = 1.6; // at least this much more for each ring further out
const EDGE_LABEL_H = 14;

export interface PlacedNode {
  node: KnowledgeGraphNode;
  /** Centre of the node's box. */
  x: number;
  y: number;
  /** 0 for the centre, 1 and 2 for the rings around it; the last ring also holds nodes not connected to the centre. */
  ring: number;
  /** True for the node the graph was built around (`KnowledgeGraph.center`). */
  isCenter: boolean;
  /** False when no path of edges joins it to the middle node. */
  linked: boolean;
}

export interface PlacedEdge {
  edge: KnowledgeGraphEdge;
  key: string;
  /** SVG path from the source's shape to the target's shape. */
  d: string;
  label: string;
  labelX: number;
  labelY: number;
  labelW: number;
  /** False when the label would sit on a node or another label; show it on hover instead. */
  labelShown: boolean;
}

export interface GraphLayout {
  width: number;
  height: number;
  nodes: PlacedNode[];
  edges: PlacedEdge[];
}

interface Box {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

function boxAround(cx: number, cy: number, w: number, h: number): Box {
  return { x0: cx - w / 2, y0: cy - h / 2, x1: cx + w / 2, y1: cy + h / 2 };
}

function boxesTouch(a: Box, b: Box, gap = 0): boolean {
  return a.x0 < b.x1 + gap && b.x0 < a.x1 + gap && a.y0 < b.y1 + gap && b.y0 < a.y1 + gap;
}

/** The box a placed node occupies, label included: `NODE_W` by `NODE_H` around its centre. */
export function nodeBox(n: Pick<PlacedNode, "x" | "y">): Box {
  return boxAround(n.x, n.y, NODE_W, NODE_H);
}

/** Cut a node label to what fits under its shape, e.g. "Window schedule" becomes "Window sched…". */
export function shortLabel(label: string): string {
  const text = (label ?? "").trim();
  return text.length > LABEL_MAX_CHARS ? `${text.slice(0, LABEL_MAX_CHARS - 1).trimEnd()}…` : text;
}

/** How big a ring must be (in node boxes) to hold `n` nodes without two of them touching. */
function ringNeed(n: number): number {
  return n <= 1 ? 0 : ((Math.SQRT2 * n) / (2 * Math.PI)) * 1.06;
}

function circularMean(angles: number[]): number {
  let s = 0;
  let c = 0;
  for (const a of angles) {
    s += Math.sin(a);
    c += Math.cos(a);
  }
  return Math.atan2(s, c);
}

function estimateTextWidth(text: string, charPx: number): number {
  return Math.ceil(text.length * charPx) + 8;
}

/**
 * Lay a knowledge graph out for drawing.
 *
 * Nodes listed twice are kept once; edges that name a missing node, or join a
 * node to itself, are dropped. When the graph names no centre, the node with
 * the most links takes the middle (and is not flagged as the centre).
 *
 * Args:
 *     graph: The nodes and edges, e.g. `KnowledgeAnswer.graph` or the answer
 *         of the graph endpoint.
 *
 * Returns:
 *     The size of the drawing and every node and edge placed inside it. No
 *     two node boxes overlap. Edge labels that would cover a node or another
 *     label are flagged `labelShown: false`. A graph with no nodes gives a
 *     0 by 0 drawing with empty lists.
 */
export function layoutGraph(graph: KnowledgeGraph | null | undefined): GraphLayout {
  const byId = new Map<string, KnowledgeGraphNode>();
  for (const n of graph?.nodes ?? []) if (n && n.id && !byId.has(n.id)) byId.set(n.id, n);
  if (!byId.size) return { width: 0, height: 0, nodes: [], edges: [] };

  const edges: KnowledgeGraphEdge[] = [];
  const seenEdges = new Set<string>();
  for (const e of graph?.edges ?? []) {
    if (!e || e.from === e.to || !byId.has(e.from) || !byId.has(e.to)) continue;
    const key = `${e.from}|${e.to}|${e.relation}`;
    if (seenEdges.has(key)) continue;
    seenEdges.add(key);
    edges.push(e);
  }

  const neighbours = new Map<string, string[]>();
  for (const id of byId.keys()) neighbours.set(id, []);
  for (const e of edges) {
    if (!neighbours.get(e.from)!.includes(e.to)) neighbours.get(e.from)!.push(e.to);
    if (!neighbours.get(e.to)!.includes(e.from)) neighbours.get(e.to)!.push(e.from);
  }

  const ids = Array.from(byId.keys());
  const namedCenter = graph?.center && byId.has(graph.center) ? graph.center : null;
  const root = namedCenter ?? ids.reduce((best, id) => (neighbours.get(id)!.length > neighbours.get(best)!.length ? id : best), ids[0]);

  // Breadth-first from the middle: each node's ring is its distance in links.
  const ringOf = new Map<string, number>([[root, 0]]);
  const parentOf = new Map<string, string>();
  const rings: string[][] = [[root]];
  let frontier = [root];
  while (frontier.length) {
    const next: string[] = [];
    for (const id of frontier) {
      for (const other of neighbours.get(id)!) {
        if (ringOf.has(other)) continue;
        ringOf.set(other, ringOf.get(id)! + 1);
        parentOf.set(other, id);
        next.push(other);
      }
    }
    if (next.length) rings.push(next);
    frontier = next;
  }
  // Whatever the middle does not reach goes on one more ring, each connected group kept together.
  const linkedIds = new Set(ringOf.keys());
  const outer: string[] = [];
  for (const start of ids) {
    if (ringOf.has(start)) continue;
    const group = [start];
    ringOf.set(start, rings.length);
    for (let i = 0; i < group.length; i++) {
      for (const other of neighbours.get(group[i])!) {
        if (ringOf.has(other)) continue;
        ringOf.set(other, rings.length);
        group.push(other);
      }
    }
    outer.push(...group);
  }
  if (outer.length) rings.push(outer);

  // Each ring's size in node boxes: big enough for its nodes, and a clear step out from the ring inside it.
  const ringScale: number[] = [0];
  for (let r = 1; r < rings.length; r++) ringScale[r] = Math.max(r === 1 ? RING_1 : ringScale[r - 1] + RING_STEP, ringNeed(rings[r].length));

  const place = (grow: number): Map<string, { x: number; y: number }> => {
    const points = new Map<string, { x: number; y: number }>([[root, { x: 0, y: 0 }]]);
    const angleOf = new Map<string, number>();
    for (let r = 1; r < rings.length; r++) {
      const ring = rings[r];
      const scale = ringScale[r] * grow;
      const step = (2 * Math.PI) / ring.length;
      // Children sit near their parent's angle: order by it, then spread evenly around the ring.
      const order = ring
        .map((id, i) => ({ id, i, wanted: parentOf.has(id) ? angleOf.get(parentOf.get(id)!) : undefined }))
        .sort((a, b) => (a.wanted ?? Infinity) - (b.wanted ?? Infinity) || a.i - b.i);
      const offsets = order.flatMap((o, i) => (o.wanted === undefined ? [] : [o.wanted - i * step]));
      const start = offsets.length ? circularMean(offsets) : -Math.PI / 2;
      order.forEach((o, i) => {
        const angle = start + i * step;
        angleOf.set(o.id, angle);
        points.set(o.id, { x: Math.cos(angle) * scale * NODE_W, y: Math.sin(angle) * scale * NODE_H });
      });
    }
    return points;
  };

  // The ring sizes come from a close estimate; check the real boxes and grow until none touch.
  let placed = place(1);
  for (let attempt = 0, grow = 1; attempt < 16; attempt++) {
    const list = Array.from(placed.values());
    let touching = false;
    for (let i = 0; i < list.length && !touching; i++) {
      for (let j = i + 1; j < list.length; j++) {
        if (boxesTouch(nodeBox(list[i]), nodeBox(list[j]), 2)) {
          touching = true;
          break;
        }
      }
    }
    if (!touching) break;
    grow *= 1.08;
    placed = place(grow);
  }

  const xs = Array.from(placed.values());
  const minX = Math.min(...xs.map((p) => p.x)) - NODE_W / 2 - PADDING;
  const maxX = Math.max(...xs.map((p) => p.x)) + NODE_W / 2 + PADDING;
  const minY = Math.min(...xs.map((p) => p.y)) - NODE_H / 2 - PADDING;
  const maxY = Math.max(...xs.map((p) => p.y)) + NODE_H / 2 + PADDING;
  const round = (v: number) => Math.round(v * 10) / 10;

  const nodes: PlacedNode[] = ids.map((id) => {
    const p = placed.get(id)!;
    return { node: byId.get(id)!, x: round(p.x - minX), y: round(p.y - minY), ring: ringOf.get(id)!, isCenter: id === namedCenter, linked: linkedIds.has(id) };
  });
  const at = new Map(nodes.map((n) => [n.node.id, n]));
  const middle = at.get(root)!;

  // Things an edge label must not cover: every node's shape and its label.
  const taken: Box[] = [];
  for (const n of nodes) {
    const r = n.isCenter ? CENTER_R : SHAPE_R;
    taken.push(boxAround(n.x, n.y + SHAPE_DY, r * 2 + 4, r * 2 + 4));
    taken.push(boxAround(n.x, n.y + LABEL_DY, estimateTextWidth(shortLabel(n.node.label), 6.4), 16));
  }

  // Edges at the middle get first pick of label positions.
  const ordered = edges.slice().sort((a, b) => Math.min(ringOf.get(a.from)!, ringOf.get(a.to)!) - Math.min(ringOf.get(b.from)!, ringOf.get(b.to)!));
  const placedEdges = new Map<KnowledgeGraphEdge, PlacedEdge>();
  for (const e of ordered) {
    const a = at.get(e.from)!;
    const b = at.get(e.to)!;
    const ax = a.x;
    const ay = a.y + SHAPE_DY;
    const bx = b.x;
    const by = b.y + SHAPE_DY;
    const mx = (ax + bx) / 2;
    const my = (ay + by) / 2;
    const chord = Math.hypot(bx - ax, by - ay) || 1;
    // Two nodes on the same ring: bow the line away from the middle so it does not cut through the rings inside.
    let cx = mx;
    let cy = my;
    if (a.ring === b.ring && a.ring > 0) {
      let ox = mx - middle.x;
      let oy = my - (middle.y + SHAPE_DY);
      const len = Math.hypot(ox, oy);
      if (len < 1) {
        ox = -(by - ay) / chord;
        oy = (bx - ax) / chord;
      } else {
        ox /= len;
        oy /= len;
      }
      const bow = Math.min(chord * 0.3, 70);
      cx = mx + ox * bow;
      cy = my + oy * bow;
    }
    const trim = (fromX: number, fromY: number, r: number) => {
      const dx = cx - fromX || bx - ax;
      const dy = cy - fromY || by - ay;
      const len = Math.hypot(dx, dy) || 1;
      return { x: fromX + (dx / len) * r, y: fromY + (dy / len) * r };
    };
    const startPt = trim(ax, ay, (a.isCenter ? CENTER_R : SHAPE_R) + 3);
    const endPt = trim(bx, by, (b.isCenter ? CENTER_R : SHAPE_R) + 6);
    const pointAt = (t: number) => ({
      x: (1 - t) * (1 - t) * startPt.x + 2 * (1 - t) * t * cx + t * t * endPt.x,
      y: (1 - t) * (1 - t) * startPt.y + 2 * (1 - t) * t * cy + t * t * endPt.y,
    });

    const label = relationLabel(e.relation);
    const labelW = estimateTextWidth(label, 5.6);
    let chosen = pointAt(0.5);
    let shown = false;
    for (const t of [0.5, 0.4, 0.6, 0.32, 0.68]) {
      const p = pointAt(t);
      const box = boxAround(p.x, p.y, labelW, EDGE_LABEL_H);
      if (taken.some((other) => boxesTouch(box, other, 1))) continue;
      chosen = p;
      shown = true;
      taken.push(box);
      break;
    }
    placedEdges.set(e, {
      edge: e,
      key: `${e.from}|${e.to}|${e.relation}`,
      d: `M${round(startPt.x)} ${round(startPt.y)} Q${round(cx)} ${round(cy)} ${round(endPt.x)} ${round(endPt.y)}`,
      label,
      labelX: round(chosen.x),
      labelY: round(chosen.y),
      labelW,
      labelShown: shown,
    });
  }

  return { width: Math.ceil(maxX - minX), height: Math.ceil(maxY - minY), nodes, edges: edges.map((e) => placedEdges.get(e)!) };
}
