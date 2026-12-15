/**
 * The vector layers drawn over the sheet bitmap, with Konva.
 *
 * Layers, bottom to top: highlights, changes, measurements, issue markups,
 * tool (selection outlines, rubber band, picked points, snap marker). They
 * are groups in ONE Konva layer (one canvas): several full-screen canvases
 * cost a dropped frame per pan step on a laptop at devicePixelRatio 2.
 * Agent cursors are not here; they are DOM nodes (`AgentCursors.tsx`) so they
 * can animate without redrawing this canvas.
 *
 * Everything is placed in display-sheet page points under one "world" group
 * whose transform is the view, so a pan or zoom only updates a few numbers
 * (`setView`) and never re-renders React. Lines keep a constant screen width
 * (`strokeScaleEnabled: false`); badges, labels and markers keep a constant
 * screen size by counter-scaling their own small groups. Markup outlines and
 * label positions depend on the zoom, so they are rebuilt when the zoom
 * crosses a quarter octave (`quantizeZoom`), not on every frame.
 *
 * Konva hit testing is off (`listening: false`); `hitMarkup` tests markups in
 * screen pixels and the canvas component tests measurements itself.
 */
import Konva from "konva";
import type { AgentGlyph } from "@/lib/agents/identity";
import type { BBox, Point } from "@/lib/api/types";
import { polygonCentroid } from "@/lib/coords/measure";
import { ptToScreen, type ScreenView } from "@/lib/coords/screen";
import type { SnapKind } from "@/lib/snap/snap-index";
import { layoutLabels, type LabelObstacle, type LabelSpec } from "./label-layout";
import { cloudChord, cloudPath, MARKUP_RED, MARKUP_WIDTH, MARKUP_WIDTH_SELECTED, markupOutline, markupShape, quantizeZoom } from "./markup-geometry";
import { PAPER } from "./palette";

export interface SceneBox {
  id: string;
  bbox: BBox;
  colour: string;
  label?: string | null;
  dashed?: boolean;
  /** Fill opacity, 0..1; default 0.1. */
  fill?: number;
  /** Line width in screen px; default 1.75. */
  width?: number;
  /** Where the label sits: under the box (default) or above it. */
  labelAt?: "below" | "above";
}

export type ChangeKind = "added" | "removed" | "changed" | "moved";

export interface SceneChange {
  id: string;
  bbox: BBox;
  kind: ChangeKind;
  label: string | null;
  /** Which edge of the box the label lines up with first: "start" (left, the default) or "end" (right). */
  labelSide?: "start" | "end";
}

/** One evidence item of one issue, as drawn on the sheet. */
export interface SceneMarkup {
  /** `${findingId}:${evidenceIndex}` */
  id: string;
  findingId: string;
  evidenceIndex: number;
  /** A person's drop pin, or ("cloud" or "rect") an outline, drawn as a clean red rectangle. */
  shape: "cloud" | "rect" | "pin";
  /** The evidence box in display-sheet page points. */
  bbox: BBox;
  /** The author's colour: shown only in the number badge (and a person's pin). */
  colour: string;
  /** Dismissed issues are only drawn while selected. */
  status: "open" | "resolved" | "dismissed";
  lowConfidence: boolean;
  selected: boolean;
  /** The issue number shown in the badge; null when the issue has none yet. */
  number: number | null;
  /** The agent's glyph; null for a person. The badge shows only the number, so it is not drawn. */
  glyph: AgentGlyph | null;
  /** A person's initials for the pin head; null for an agent. */
  initials: string | null;
  /** Hover text, e.g. "Issue 12 · Architecture agent · D4 has no schedule row". */
  tooltip: string;
}

export interface SceneMeasure {
  id: string;
  kind: "length" | "area";
  points: Point[];
  label: string;
  sublabel?: string | null;
  /** True for the measurement being taken now; false for one kept on the sheet. */
  live: boolean;
}

export interface SceneTool {
  selection: SceneBox[];
  hover: SceneBox | null;
  /** Points picked so far (measure, area, calibrate). */
  path: Point[];
  /** Live end of the rubber band, already snapped. */
  cursor: Point | null;
  /** Draw the path as a closed shape (area tool). */
  closed: boolean;
  colour: string;
  /** Numbered markers, e.g. alignment picks. */
  picks: { pt: Point; label: string; colour: string }[];
  snap: { kind: SnapKind; pt: Point } | null;
}

export const EMPTY_TOOL: SceneTool = { selection: [], hover: null, path: [], cursor: null, closed: false, colour: PAPER.accent, picks: [], snap: null };

/** Where a markup is on the sheet, for placing the issue card next to it. */
export interface MarkupBounds {
  /** The outline in display-sheet page points (a single point for a pin). */
  outline: BBox;
  /** The badge or pin head: a page point plus a rectangle in screen px relative to it. */
  extra: { anchor: Point; rect: BBox } | null;
}

type LayerName = "highlights" | "changes" | "measurements" | "markups" | "tool";
const ORDER: LayerName[] = ["highlights", "changes", "measurements", "markups", "tool"];

interface LayerSlot {
  root: Konva.Group;
  fixed: Konva.Node[];
}

interface MarkupRecord {
  item: SceneMarkup;
  outline: BBox;
  node: Konva.Shape | null;
  fillColour: string;
  restAlpha: number;
  hoverAlpha: number;
  extra: { anchor: Point; rect: BBox } | null;
}

const FALLBACK_FONT = "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', sans-serif";
const CHANGE_COLOUR: Record<ChangeKind, string> = { added: PAPER.ok, removed: PAPER.danger, changed: PAPER.warn, moved: PAPER.warn };
/** Which change label wins a collision: a changed value says more than added or removed line work. */
const CHANGE_PRIORITY: Record<ChangeKind, number> = { changed: 4, moved: 3, added: 2, removed: 1 };
const BADGE_H = 18;
const BADGE_GAP = 3;
/** How far a badge reaches back over its outline's top-right corner, in px. */
const BADGE_OVERLAP = 6;
const TICK_BADGE = 16;
const TICK_PATH = "M4.6 8.3 l2.3 2.3 l4.5 -5";
/** A drop pin with its tip at (0, 0) and a head of radius 11 centred at (0, -23). */
const PIN_PATH = "M0 0 C-2.6 -6.4 -11 -12.6 -11 -23 a11 11 0 1 1 22 0 C11 -12.6 2.6 -6.4 0 0 z";
const PIN_HEAD_Y = -23;
const PIN_HEAD_R = 11;

/** Convert "#rrggbb" (or "#rgb") to an rgba() string with the given alpha; other colours pass through. */
export function withAlpha(colour: string, alpha: number): string {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(colour.trim());
  if (!m) return colour;
  let hex = m[1];
  if (hex.length === 3) hex = hex.split("").map((c) => c + c).join("");
  const n = parseInt(hex, 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

function normalise(b: BBox): BBox {
  return [Math.min(b[0], b[2]), Math.min(b[1], b[3]), Math.max(b[0], b[2]), Math.max(b[1], b[3])];
}

export class CanvasScene {
  private readonly stage: Konva.Stage;
  private readonly layer: Konva.Layer;
  private readonly world: Konva.Group;
  private readonly slots: Record<LayerName, LayerSlot>;
  private font = FALLBACK_FONT;
  private view: ScreenView = { centerPt: [0, 0], zoom: 1, widthPx: 1, heightPx: 1 };
  /** The zoom the markups and labels were last laid out for. */
  private bucket = 1;
  private highlights: SceneBox[] = [];
  private changes: SceneChange[] = [];
  private measurements: SceneMeasure[] = [];
  private markups: SceneMarkup[] = [];
  private tool: SceneTool = EMPTY_TOOL;
  private records = new Map<string, MarkupRecord>();
  private drawOrder: string[] = [];
  private hoverId: string | null = null;

  /**
   * Create the Konva stage inside a container element.
   *
   * Args:
   *     container: An empty div covering the canvas area.
   */
  constructor(container: HTMLDivElement) {
    this.stage = new Konva.Stage({ container, width: Math.max(1, container.clientWidth), height: Math.max(1, container.clientHeight), listening: false });
    this.layer = new Konva.Layer({ listening: false });
    this.world = new Konva.Group();
    this.layer.add(this.world);
    this.stage.add(this.layer);
    const slots = {} as Record<LayerName, LayerSlot>;
    for (const name of ORDER) {
      const root = new Konva.Group();
      this.world.add(root);
      slots[name] = { root, fixed: [] };
    }
    this.slots = slots;
    if (typeof window !== "undefined") {
      // Canvas text uses the page's own font (Figtree), so labels match the chrome.
      this.font = window.getComputedStyle(document.body).fontFamily || FALLBACK_FONT;
    }
  }

  /** Resize the stage to the canvas size in CSS px. */
  resize(widthPx: number, heightPx: number) {
    this.stage.size({ width: Math.max(1, widthPx), height: Math.max(1, heightPx) });
    this.layer.batchDraw();
  }

  /** Apply a new view to every layer. Cheap; call on every pan or zoom frame. */
  setView(v: ScreenView) {
    this.view = v;
    const x = v.widthPx / 2 - v.centerPt[0] * v.zoom;
    const y = v.heightPx / 2 - v.centerPt[1] * v.zoom;
    this.world.setAttrs({ x, y, scaleX: v.zoom, scaleY: v.zoom });
    const bucket = quantizeZoom(v.zoom);
    if (bucket !== this.bucket) {
      this.bucket = bucket;
      this.renderChanges();
      this.renderMarkups();
    }
    const inv = 1 / v.zoom;
    for (const name of ORDER) for (const n of this.slots[name].fixed) n.scale({ x: inv, y: inv });
    this.layer.batchDraw();
  }

  /** Draw everything again, e.g. after the web font has loaded and text widths changed. */
  refresh() {
    if (typeof window !== "undefined") this.font = window.getComputedStyle(document.body).fontFamily || FALLBACK_FONT;
    this.setHighlights(this.highlights);
    this.renderChanges();
    this.setMeasurements(this.measurements);
    this.renderMarkups();
    this.setTool(this.tool);
  }

  /** Remove the stage and its canvases. */
  destroy() {
    this.stage.destroy();
  }

  // ------------------------------------------------------------- helpers

  private reset(name: LayerName): LayerSlot {
    const slot = this.slots[name];
    slot.root.destroyChildren();
    slot.fixed = [];
    return slot;
  }

  /** A group at a page point whose children are sized in screen px. */
  private fixedGroup(slot: LayerSlot, pt: Point): Konva.Group {
    const g = new Konva.Group({ x: pt[0], y: pt[1], scaleX: 1 / this.view.zoom, scaleY: 1 / this.view.zoom });
    slot.root.add(g);
    slot.fixed.push(g);
    return g;
  }

  /** Build a pill label (not yet added to anything) and report its size in px. */
  private pill(
    text: string,
    o: { fill: string; ink: string; border?: string; maxWidth?: number; weight?: string; sub?: string | null },
  ): { node: Konva.Group; width: number; height: number } {
    const padX = 7;
    const node = new Konva.Group();
    const main = new Konva.Text({ text, fontFamily: this.font, fontSize: 11, fontStyle: o.weight ?? "500", fill: o.ink, wrap: "none", ellipsis: true, lineHeight: 1 });
    let textW = main.width();
    if (o.maxWidth && textW > o.maxWidth) {
      main.width(o.maxWidth);
      textW = o.maxWidth;
    }
    let sub: Konva.Text | null = null;
    if (o.sub) {
      sub = new Konva.Text({ text: o.sub, fontFamily: this.font, fontSize: 10, fontStyle: "400", fill: o.ink, opacity: 0.85, wrap: "none", lineHeight: 1 });
      textW = Math.max(textW, sub.width());
    }
    const width = Math.ceil(textW) + padX * 2;
    const height = sub ? 32 : 18;
    node.add(new Konva.Rect({ width, height, cornerRadius: sub ? 8 : 9, fill: o.fill, stroke: o.border, strokeWidth: o.border ? 1 : 0 }));
    main.position({ x: padX, y: sub ? 5 : 3.5 });
    node.add(main);
    if (sub) {
      sub.position({ x: padX, y: 18 });
      node.add(sub);
    }
    return { node, width, height };
  }

  private box(slot: LayerSlot, b: SceneBox) {
    const [x0, y0, x1, y1] = normalise(b.bbox);
    const w = x1 - x0;
    const h = y1 - y0;
    slot.root.add(
      new Konva.Rect({
        x: x0,
        y: y0,
        width: w,
        height: h,
        cornerRadius: Math.min(3 / this.bucket, w / 2, h / 2),
        stroke: b.colour,
        strokeWidth: b.width ?? 1.75,
        strokeScaleEnabled: false,
        dash: b.dashed ? [5, 4] : undefined,
        fill: withAlpha(b.colour, b.fill ?? 0.1),
      }),
    );
    if (b.label) {
      const p = this.pill(b.label, { fill: b.colour, ink: PAPER.white, maxWidth: 240 });
      const above = b.labelAt === "above";
      const g = this.fixedGroup(slot, [x0, above ? y0 : y1]);
      p.node.position({ x: 0, y: above ? -p.height - 4 : 4 });
      g.add(p.node);
    }
  }

  // -------------------------------------------------------------- layers

  /** Replace the highlight boxes an agent asked for. */
  setHighlights(items: SceneBox[]) {
    this.highlights = items;
    const slot = this.reset("highlights");
    for (const b of items) this.box(slot, b);
    this.layer.batchDraw();
  }

  /** Replace the revision-change boxes. Labels that would overlap move or are hidden. */
  setChanges(items: SceneChange[]) {
    this.changes = items;
    this.renderChanges();
    this.layer.batchDraw();
  }

  private renderChanges() {
    const slot = this.reset("changes");
    const z = this.bucket;
    const pills = new Map<string, Konva.Group>();
    const specs: LabelSpec[] = [];
    this.changes.forEach((c, i) => {
      const [x0, y0, x1, y1] = normalise(c.bbox);
      const colour = CHANGE_COLOUR[c.kind] ?? PAPER.warn;
      const w = x1 - x0;
      const h = y1 - y0;
      // What changed gets the drafting mark for a revision: a cloud (a long, flat change a plain outline).
      const style = { stroke: colour, strokeWidth: 1.75, strokeScaleEnabled: false, fill: withAlpha(colour, 0.06), lineJoin: "round" as const };
      slot.root.add(
        markupShape(w, h) === "cloud"
          ? new Konva.Path({ ...style, data: cloudPath([x0, y0, x1, y1], cloudChord(z)) })
          : new Konva.Rect({ ...style, x: x0, y: y0, width: w, height: h, cornerRadius: Math.min(3 / z, w / 2, h / 2) }),
      );
      if (!c.label) return;
      const p = this.pill(c.label, { fill: colour, ink: PAPER.white, maxWidth: 220 });
      pills.set(c.id, p.node);
      const above = -p.height - 4;
      const startAligned: LabelSpec["candidates"] = [
        { anchor: [x0, y0], offset: [0, above] },
        { anchor: [x0, y1], offset: [0, 4] },
      ];
      const endAligned: LabelSpec["candidates"] = [
        { anchor: [x1, y0], offset: [-p.width, above] },
        { anchor: [x1, y1], offset: [-p.width, 4] },
      ];
      const beside: LabelSpec["candidates"] = [
        { anchor: [x1, y0], offset: [6, 0] },
        { anchor: [x0, y0], offset: [-p.width - 6, 0] },
        { anchor: [x1, y1], offset: [6, -p.height] },
        { anchor: [x0, y1], offset: [-p.width - 6, -p.height] },
      ];
      const end = c.labelSide === "end";
      specs.push({
        id: c.id,
        size: [p.width, p.height],
        // Earlier items win among equals, so the order of the list is kept.
        priority: (CHANGE_PRIORITY[c.kind] ?? 0) * 10000 - i,
        // Against the box first (above, then below), then beside it; near the sheet's right edge the label runs leftwards.
        candidates: end ? [...endAligned, ...startAligned, beside[1], beside[3], beside[0], beside[2]] : [...startAligned, ...endAligned, ...beside],
      });
    });
    // A label may lean on its own box, but must not cover another change or an issue's markup and badge.
    const obstacles: LabelObstacle[] = this.changes.map((c) => ({ id: c.id, box: normalise(c.bbox) }));
    for (const m of this.markups) {
      if (m.shape === "pin") continue;
      const o = markupOutline(m.bbox, z);
      obstacles.push({ box: [o[0], o[1] - (BADGE_H - BADGE_OVERLAP) / z, o[2] + 44 / z, o[3]] });
    }
    const placed = layoutLabels(specs, z, 3, obstacles);
    for (const [id, node] of pills) {
      const at = placed.get(id);
      if (!at) {
        node.destroy();
        continue;
      }
      const g = this.fixedGroup(slot, at.anchor);
      node.position({ x: at.offset[0], y: at.offset[1] });
      g.add(node);
    }
  }

  /** Replace the measurement lines and areas (kept and live). */
  setMeasurements(items: SceneMeasure[]) {
    this.measurements = items;
    const slot = this.reset("measurements");
    for (const m of items) this.measure(slot, m);
    this.layer.batchDraw();
  }

  private measure(slot: LayerSlot, m: SceneMeasure) {
    if (m.points.length < 2) return;
    const colour = PAPER.accent;
    const closed = m.kind === "area";
    slot.root.add(
      new Konva.Line({
        points: m.points.flatMap((p) => [p[0], p[1]]),
        closed,
        stroke: colour,
        strokeWidth: m.live ? 2 : 1.5,
        strokeScaleEnabled: false,
        fill: closed ? withAlpha(colour, m.live ? 0.12 : 0.07) : undefined,
        lineJoin: "round",
      }),
    );
    for (const p of m.points) {
      const g = this.fixedGroup(slot, p);
      g.add(new Konva.Circle({ radius: 3.5, fill: PAPER.white, stroke: colour, strokeWidth: 1.5 }));
    }
    const a = m.points[0];
    const b = m.points[m.points.length - 1];
    const at: Point = closed ? polygonCentroid(m.points) : [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
    const p = this.pill(m.label, m.live ? { fill: colour, ink: PAPER.white, weight: "600", sub: m.sublabel } : { fill: PAPER.white, ink: colour, border: colour, weight: "600", sub: m.sublabel });
    const g = this.fixedGroup(slot, at);
    // Centred on an area; just above the middle of a line.
    p.node.position(closed ? { x: -p.width / 2, y: -p.height / 2 } : { x: -p.width / 2, y: -p.height - 8 });
    g.add(p.node);
  }

  // ------------------------------------------------------------ markups

  /** Replace the issue markups. */
  setMarkups(items: SceneMarkup[]) {
    this.markups = items;
    if (this.hoverId && !items.some((m) => m.id === this.hoverId)) this.hoverId = null;
    // Change labels keep off the markups, so they are laid out again too.
    if (this.changes.length) this.renderChanges();
    this.renderMarkups();
    this.layer.batchDraw();
  }

  private renderMarkups() {
    const slot = this.reset("markups");
    this.records.clear();
    const z = this.bucket;
    // Quiet ones first, the selected one last, so what matters sits on top.
    const rank = (m: SceneMarkup) => (m.selected ? 3 : m.status === "open" ? (m.shape === "pin" ? 2 : 1) : 0);
    const items = this.markups.map((m, i) => ({ m, i })).sort((a, b) => rank(a.m) - rank(b.m) || a.i - b.i);
    this.drawOrder = items.map(({ m }) => m.id);

    const badges: { m: SceneMarkup; node: Konva.Group; width: number; height: number; anchor: Point }[] = [];
    for (const { m } of items) {
      if (m.shape === "pin") {
        this.pin(slot, m);
        continue;
      }
      // Every issue is a clean red outline (reference 3); the agent's colour shows only in its badge.
      const quiet = m.status !== "open";
      const colour = quiet ? PAPER.faint : MARKUP_RED;
      const outline = markupOutline(m.bbox, z);
      const restAlpha = m.selected ? 0.08 : 0;
      const hoverAlpha = 0.08;
      const alpha = this.hoverId === m.id ? hoverAlpha : restAlpha;
      const w = outline[2] - outline[0];
      const h = outline[3] - outline[1];
      const node: Konva.Shape = new Konva.Rect({
        stroke: colour,
        strokeWidth: m.selected ? MARKUP_WIDTH_SELECTED : quiet ? 1.25 : MARKUP_WIDTH,
        strokeScaleEnabled: false,
        fill: withAlpha(colour, alpha),
        dash: m.status === "dismissed" ? [2, 3] : m.lowConfidence ? [5, 4] : undefined,
        lineJoin: "round",
        x: outline[0],
        y: outline[1],
        width: w,
        height: h,
        cornerRadius: Math.min(2 / z, w / 2, h / 2),
      });
      slot.root.add(node);
      this.records.set(m.id, { item: m, outline, node, fillColour: colour, restAlpha, hoverAlpha, extra: null });
      badges.push({ m, ...this.badge(m), anchor: [outline[2], outline[1]] });
    }

    // A badge hangs off the outline's top-right corner, overlapping it only a little so a small markup
    // stays visible under it; badges that would overlap each other fan out to the right.
    const specs: LabelSpec[] = badges.map((b, i) => ({
      id: b.m.id,
      size: [b.width, b.height],
      priority: (b.m.selected ? 2 : b.m.status === "open" ? 1 : 0) * 10000 - i,
      required: true,
      candidates: [0, 1, 2, 3, 4, 5].map((k) => ({ anchor: b.anchor, offset: [-BADGE_OVERLAP + k * (b.width + BADGE_GAP), BADGE_OVERLAP - b.height] as Point })),
    }));
    const placed = layoutLabels(specs, z, 1);
    for (const b of badges) {
      const at = placed.get(b.m.id);
      const offset: Point = at ? at.offset : [-BADGE_OVERLAP, BADGE_OVERLAP - b.height];
      const g = this.fixedGroup(slot, b.anchor);
      b.node.position({ x: offset[0], y: offset[1] });
      g.add(b.node);
      const rec = this.records.get(b.m.id);
      if (rec) rec.extra = { anchor: b.anchor, rect: [offset[0], offset[1], offset[0] + b.width, offset[1] + b.height] };
    }
  }

  /** Build a markup's badge: the issue number in the author's colour, or a tick once resolved. */
  private badge(m: SceneMarkup): { node: Konva.Group; width: number; height: number } {
    const node = new Konva.Group();
    if (m.status !== "open") {
      const s = TICK_BADGE;
      node.add(new Konva.Circle({ x: s / 2, y: s / 2, radius: s / 2 + 1.5, fill: PAPER.white }));
      node.add(new Konva.Circle({ x: s / 2, y: s / 2, radius: s / 2, fill: PAPER.faint }));
      node.add(new Konva.Path({ data: TICK_PATH, stroke: PAPER.white, strokeWidth: 1.5, lineCap: "round", lineJoin: "round" }));
      return { node, width: s, height: s };
    }
    // A small pill: just the number, white on the agent's colour, with a thin white ring.
    const h = BADGE_H;
    let width = h;
    let number: Konva.Text | null = null;
    if (m.number !== null) {
      number = new Konva.Text({ text: String(m.number), fontFamily: this.font, fontSize: 11, fontStyle: "600", fill: PAPER.white, lineHeight: 1 });
      width = Math.max(h, Math.ceil(number.width()) + 10);
    }
    if (m.selected) node.add(new Konva.Rect({ x: -4, y: -4, width: width + 8, height: h + 8, cornerRadius: (h + 8) / 2, fill: withAlpha(MARKUP_RED, 0.2) }));
    node.add(new Konva.Rect({ x: -1.5, y: -1.5, width: width + 3, height: h + 3, cornerRadius: (h + 3) / 2, fill: PAPER.white }));
    node.add(new Konva.Rect({ width, height: h, cornerRadius: h / 2, fill: m.colour }));
    if (number) {
      number.position({ x: (width - number.width()) / 2, y: (h - 11) / 2 + 0.5 });
      node.add(number);
    } else {
      node.add(new Konva.Circle({ x: width / 2, y: h / 2, radius: 3, fill: PAPER.white }));
    }
    return { node, width, height: h };
  }

  /** Draw a person's hand-placed pin: a drop with their initials, its tip on the spot they clicked. */
  private pin(slot: LayerSlot, m: SceneMarkup) {
    const b = normalise(m.bbox);
    const at: Point = [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
    const quiet = m.status !== "open";
    const colour = quiet ? PAPER.faint : m.colour;
    const k = m.selected ? 1.15 : 1;
    const g = this.fixedGroup(slot, at);
    const pin = new Konva.Group({ scaleX: k, scaleY: k });
    if (m.selected) pin.add(new Konva.Circle({ y: PIN_HEAD_Y, radius: PIN_HEAD_R + 5, fill: withAlpha(colour, 0.25) }));
    pin.add(new Konva.Path({ data: PIN_PATH, fill: colour, stroke: PAPER.white, strokeWidth: 1.5, lineJoin: "round" }));
    const text = new Konva.Text({ text: m.initials ?? "", fontFamily: this.font, fontSize: 9.5, fontStyle: "700", fill: PAPER.white, lineHeight: 1 });
    text.position({ x: -text.width() / 2, y: PIN_HEAD_Y - 4.75 });
    pin.add(text);
    g.add(pin);
    const r = (PIN_HEAD_R + 1.5) * k;
    this.records.set(m.id, {
      item: m,
      outline: [at[0], at[1], at[0], at[1]],
      node: null,
      fillColour: colour,
      restAlpha: 0,
      hoverAlpha: 0,
      extra: { anchor: at, rect: [-r, (PIN_HEAD_Y - PIN_HEAD_R - 1.5) * k, r, 0] },
    });
  }

  /**
   * Show one markup as hovered (a stronger fill), or none.
   *
   * Args:
   *     id: The markup id, e.g. "f1:0"; null clears the hover.
   */
  setHoveredMarkup(id: string | null) {
    if (id === this.hoverId) return;
    for (const [key, hovered] of [
      [this.hoverId, false],
      [id, true],
    ] as const) {
      const rec = key ? this.records.get(key) : undefined;
      if (rec?.node) rec.node.fill(withAlpha(rec.fillColour, hovered ? rec.hoverAlpha : rec.restAlpha));
    }
    this.hoverId = id;
    this.layer.batchDraw();
  }

  /**
   * Find the markup under a screen position.
   *
   * Badges and pins win over outlines; among outlines the smallest wins, so a
   * markup inside a larger one can still be picked.
   *
   * Args:
   *     px: The position in CSS px from the canvas's top-left.
   *     where: "anywhere" also counts the inside of an outline; "edge" counts
   *         only badges, pins and a band along the outline, so things inside a
   *         large markup stay clickable for other tools.
   *
   * Returns:
   *     The markup, or null when none is there.
   */
  hitMarkup(px: Point, where: "anywhere" | "edge" = "anywhere"): SceneMarkup | null {
    const v = this.view;
    for (let i = this.drawOrder.length - 1; i >= 0; i--) {
      const rec = this.records.get(this.drawOrder[i]);
      if (!rec?.extra) continue;
      const a = ptToScreen(v, rec.extra.anchor);
      const r = rec.extra.rect;
      if (px[0] >= a[0] + r[0] - 2 && px[0] <= a[0] + r[2] + 2 && px[1] >= a[1] + r[1] - 2 && px[1] <= a[1] + r[3] + 2) return rec.item;
    }
    let best: SceneMarkup | null = null;
    let bestArea = Infinity;
    for (const rec of this.records.values()) {
      if (!rec.node) continue;
      const p0 = ptToScreen(v, [rec.outline[0], rec.outline[1]]);
      const p1 = ptToScreen(v, [rec.outline[2], rec.outline[3]]);
      const slack = 3;
      if (px[0] < p0[0] - slack || px[0] > p1[0] + slack || px[1] < p0[1] - slack || px[1] > p1[1] + slack) continue;
      if (where === "edge") {
        const band = 6;
        const deepInside = px[0] > p0[0] + band && px[0] < p1[0] - band && px[1] > p0[1] + band && px[1] < p1[1] - band;
        if (deepInside) continue;
      }
      const area = (p1[0] - p0[0]) * (p1[1] - p0[1]);
      if (area < bestArea) {
        best = rec.item;
        bestArea = area;
      }
    }
    return best;
  }

  /**
   * Say where a markup is, for anchoring the issue card.
   *
   * Args:
   *     id: The markup id, e.g. "f1:0".
   *
   * Returns:
   *     Its outline and badge, or null when that markup is not drawn.
   */
  markupBounds(id: string): MarkupBounds | null {
    const rec = this.records.get(id);
    return rec ? { outline: rec.outline, extra: rec.extra } : null;
  }

  // ---------------------------------------------------------------- tool

  /** Replace the tool layer: selection, hover outline, rubber band, picks and snap marker. Cheap enough per pointer move. */
  setTool(t: SceneTool) {
    this.tool = t;
    const slot = this.reset("tool");
    for (const b of t.selection) this.box(slot, { ...b, fill: b.fill ?? 0.08, width: b.width ?? 1.5, labelAt: b.labelAt ?? "above" });
    if (t.hover) this.box(slot, { ...t.hover, dashed: true, fill: 0.04, width: 1 });

    const pts = t.cursor ? [...t.path, t.cursor] : t.path;
    if (pts.length >= 2) {
      slot.root.add(
        new Konva.Line({
          points: pts.flatMap((p) => [p[0], p[1]]),
          closed: t.closed && pts.length >= 3,
          stroke: t.colour,
          strokeWidth: 1.5,
          strokeScaleEnabled: false,
          dash: [5, 4],
          fill: t.closed ? withAlpha(t.colour, 0.08) : undefined,
        }),
      );
    }
    for (const p of t.path) {
      const g = this.fixedGroup(slot, p);
      g.add(new Konva.Circle({ radius: 3.5, fill: PAPER.white, stroke: t.colour, strokeWidth: 1.5 }));
    }
    for (const pick of t.picks) {
      const g = this.fixedGroup(slot, pick.pt);
      g.add(new Konva.Line({ points: [-11, 0, -4, 0], stroke: pick.colour, strokeWidth: 1.5 }));
      g.add(new Konva.Line({ points: [4, 0, 11, 0], stroke: pick.colour, strokeWidth: 1.5 }));
      g.add(new Konva.Line({ points: [0, -11, 0, -4], stroke: pick.colour, strokeWidth: 1.5 }));
      g.add(new Konva.Line({ points: [0, 4, 0, 11], stroke: pick.colour, strokeWidth: 1.5 }));
      g.add(new Konva.Circle({ radius: 6.5, stroke: pick.colour, strokeWidth: 1.5, fill: withAlpha(pick.colour, 0.12) }));
      const p = this.pill(pick.label, { fill: pick.colour, ink: PAPER.white, weight: "600" });
      p.node.position({ x: 10, y: -p.height - 8 });
      g.add(p.node);
    }
    if (t.snap) {
      const g = this.fixedGroup(slot, t.snap.pt);
      const mark = { stroke: PAPER.accent, strokeWidth: 1.5, fill: PAPER.white };
      if (t.snap.kind === "endpoint") {
        g.add(new Konva.Rect({ x: -5, y: -5, width: 10, height: 10, cornerRadius: 1.5, ...mark }));
      } else if (t.snap.kind === "intersection") {
        g.add(new Konva.Circle({ radius: 6, ...mark }));
        g.add(new Konva.Line({ points: [-3, -3, 3, 3], stroke: PAPER.accent, strokeWidth: 1.5 }));
        g.add(new Konva.Line({ points: [-3, 3, 3, -3], stroke: PAPER.accent, strokeWidth: 1.5 }));
      } else {
        g.add(new Konva.Line({ points: [0, -6, 6, 5, -6, 5], closed: true, lineJoin: "round", ...mark }));
      }
    }
    this.layer.batchDraw();
  }
}
