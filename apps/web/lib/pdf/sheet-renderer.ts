/**
 * Draws one or two PDF sheets into a screen-sized canvas at true page geometry.
 *
 * How the picture stays both fast and sharp (design.md 6.2, R4.3, R4.4):
 * - A whole-page PREVIEW bitmap (about 2,560 px on the long side) is rendered
 *   once per sheet revision + layer set + tint. It fills the screen at once on
 *   every pan or zoom frame.
 * - About 150 ms after the view stops changing, the VISIBLE REGION (plus a
 *   small margin) is rendered at zoom x devicePixelRatio and drawn over the
 *   preview. Until then, the previous sharp bitmap is simply scaled.
 * - Sharp bitmaps are kept by sheet revision + zoom bucket (quarter octaves)
 *   + layer set + tint, and reused while they cover the view.
 *
 * Every frame is at most two `drawImage` calls per sheet through a canvas
 * transform (the preview, clipped out where the best sharp bitmap lies, then
 * that sharp bitmap), so panning never waits for PDF.js. While the view moves
 * the scaling filter is bilinear; the settled frame uses the best filter. Overlay sheets are rendered with a
 * transparent background, filled with their tint, drawn through the alignment
 * transform with their own opacity (R6.3).
 */
import type { BBox, Point } from "@/lib/api/types";
import { IDENTITY, affineScale, invertAffine, multiplyAffine, transformBBox, type Affine } from "@/lib/coords/affine";
import { buildLayerConfig, isRenderCancelled, loadDocument, loadPage } from "./pdfjs";

/** One sheet to draw. */
export interface SheetSource {
  revisionId: string;
  fileUrl: string;
  /** 0-based page index in the PDF. */
  pageIndex: number;
  /** Page size from the API, used until the PDF is loaded. */
  widthPt: number;
  heightPt: number;
  /** Layer name -> visible. Layers not listed keep the PDF's default. */
  layers: Record<string, boolean>;
  /** Overlay tint, e.g. "#2563eb"; null draws the sheet as printed. */
  tint: string | null;
  /** 0..1 */
  opacity: number;
  /** Sheet page pt -> display page pt (overlay alignment); null for the identity. */
  transform: Affine | null;
}

export interface RendererStatus {
  /** True while a sheet's first picture is being drawn. */
  loading: boolean;
  /** A message for the user when a sheet could not be loaded or drawn. */
  error: string | null;
}

interface Bitmap {
  canvas: HTMLCanvasElement;
  /** Page region covered, in sheet page pt. */
  region: BBox;
  /** Device pixels per page point. */
  scale: number;
  key: string;
  used: number;
}

interface PendingTask {
  cancel: () => void;
}

const PREVIEW_LONG_SIDE_PX = 2560;
const PREVIEW_MAX_PX = 8_000_000;
const SHARP_MAX_PX = 12_000_000;
const MAX_SHARPS = 4;
const MAX_PREVIEWS = 8;
const SETTLE_MS = 150;
const MARGIN = 0.12;

function sourceKey(s: SheetSource): string {
  const layers = Object.keys(s.layers)
    .sort()
    .map((k) => `${k}:${s.layers[k] ? 1 : 0}`)
    .join(",");
  return `${s.revisionId}|${s.fileUrl}#${s.pageIndex}|${s.tint ?? "-"}|${layers}`;
}

function bucketScale(scale: number): number {
  return 2 ** (Math.ceil(Math.log2(scale) * 4) / 4);
}

function intersect(a: BBox, b: BBox): BBox | null {
  const r: BBox = [Math.max(a[0], b[0]), Math.max(a[1], b[1]), Math.min(a[2], b[2]), Math.min(a[3], b[3])];
  return r[2] > r[0] && r[3] > r[1] ? r : null;
}

function covers(outer: BBox, inner: BBox): boolean {
  const eps = 0.5;
  return outer[0] <= inner[0] + eps && outer[1] <= inner[1] + eps && outer[2] >= inner[2] - eps && outer[3] >= inner[3] - eps;
}

function releaseCanvas(c: HTMLCanvasElement) {
  // Frees the backing store at once instead of waiting for garbage collection.
  c.width = 0;
  c.height = 0;
}

export class SheetRenderer {
  private readonly canvas: HTMLCanvasElement;
  private readonly ctx: CanvasRenderingContext2D;
  private cssW = 0;
  private cssH = 0;
  private dpr = 1;
  private center: Point = [0, 0];
  private zoom = 1;
  private sources: SheetSource[] = [];
  private previews = new Map<string, Bitmap | "pending" | Error>();
  private sharps: Bitmap[] = [];
  private sharpTasks = new Map<string, PendingTask>();
  private pageSizes = new Map<string, [number, number]>();
  private frame = 0;
  private settleTimer: ReturnType<typeof setTimeout> | null = null;
  private clock = 0;
  private lastMove = 0;
  private destroyed = false;
  private lastStatus = "";
  private paper: HTMLElement | null = null;

  /**
   * Take over a canvas element.
   *
   * @param canvas The on-screen canvas; its CSS size is set by `setSize`.
   * @param onStatus Called when loading starts or ends, or a sheet fails.
   */
  constructor(
    canvas: HTMLCanvasElement,
    private readonly onStatus?: (status: RendererStatus) => void,
  ) {
    this.canvas = canvas;
    // Transparent around the paper, so the page behind shows the theme colour.
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Canvas 2D is not available");
    this.ctx = ctx;
  }

  /** Resize the drawing surface to the given CSS size (device pixel ratio is read here). */
  setSize(widthPx: number, heightPx: number) {
    this.cssW = Math.max(1, Math.round(widthPx));
    this.cssH = Math.max(1, Math.round(heightPx));
    this.dpr = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
    this.canvas.width = Math.round(this.cssW * this.dpr);
    this.canvas.height = Math.round(this.cssH * this.dpr);
    this.canvas.style.width = `${this.cssW}px`;
    this.canvas.style.height = `${this.cssH}px`;
    this.requestDraw();
    this.scheduleSharp();
  }

  /** Move the view: page point at the canvas centre and CSS px per point. Cheap; call per frame. */
  setView(centerPt: Point, zoom: number) {
    this.center = centerPt;
    this.zoom = zoom;
    this.lastMove = performance.now();
    this.requestDraw();
    this.scheduleSharp();
  }

  /** Set the sheets to draw, bottom first. Starts loading any sheet not yet rendered. */
  setSources(sources: SheetSource[]) {
    this.sources = sources;
    for (const s of sources) this.ensurePreview(s);
    this.trimPreviews();
    this.emitStatus();
    this.requestDraw();
    this.scheduleSharp();
  }

  /**
   * Give the renderer an element to keep under the bottom sheet's page.
   *
   * The element carries the paper's shadow and edge (CSS draws a soft shadow
   * far more cheaply than a canvas does). It is moved in the same frame as
   * the bitmap, so the two never drift apart, and hidden while no sheet shows.
   *
   * Args:
   *     el: An absolutely positioned element at the canvas's top-left; null to stop.
   */
  setPaperElement(el: HTMLElement | null) {
    this.paper = el;
    this.requestDraw();
  }

  /** Stop all work and free the bitmaps. */
  destroy() {
    this.destroyed = true;
    this.paper = null;
    if (this.frame) cancelAnimationFrame(this.frame);
    if (this.settleTimer) clearTimeout(this.settleTimer);
    for (const t of this.sharpTasks.values()) t.cancel();
    this.sharpTasks.clear();
    for (const b of this.sharps) releaseCanvas(b.canvas);
    for (const p of this.previews.values()) if (p && typeof p === "object" && "canvas" in p) releaseCanvas(p.canvas);
    this.sharps = [];
    this.previews.clear();
  }

  // ---------------------------------------------------------------- drawing

  private requestDraw() {
    if (this.destroyed || this.frame) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      this.draw();
    });
  }

  private viewTransform(): Affine {
    const k = this.dpr * this.zoom;
    return [k, 0, 0, k, this.dpr * (this.cssW / 2 - this.center[0] * this.zoom), this.dpr * (this.cssH / 2 - this.center[1] * this.zoom)];
  }

  private visibleRegion(): BBox {
    const hw = this.cssW / 2 / this.zoom;
    const hh = this.cssH / 2 / this.zoom;
    return [this.center[0] - hw, this.center[1] - hh, this.center[0] + hw, this.center[1] + hh];
  }

  private pageSize(s: SheetSource): [number, number] {
    return this.pageSizes.get(`${s.fileUrl}#${s.pageIndex}`) ?? [s.widthPt, s.heightPt];
  }

  private placePaper() {
    const el = this.paper;
    if (!el) return;
    if (!this.sources.length || this.cssW <= 1) {
      el.style.display = "none";
      return;
    }
    const bottom = this.sources[0];
    const [pw, ph] = this.pageSize(bottom);
    const box = transformBBox(bottom.transform ?? IDENTITY, [0, 0, pw, ph]);
    const x = (box[0] - this.center[0]) * this.zoom + this.cssW / 2;
    const y = (box[1] - this.center[1]) * this.zoom + this.cssH / 2;
    el.style.display = "block";
    el.style.transform = `translate(${x}px, ${y}px)`;
    el.style.width = `${(box[2] - box[0]) * this.zoom}px`;
    el.style.height = `${(box[3] - box[1]) * this.zoom}px`;
  }

  private draw() {
    const ctx = this.ctx;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = 1;
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    this.placePaper();
    if (!this.sources.length || this.cssW <= 1) return;

    const view = this.viewTransform();
    const moving = performance.now() - this.lastMove < SETTLE_MS;
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = moving ? "low" : "high";

    // The paper: the bottom sheet's page, always white (it is a drawing, in both themes).
    // Its shadow and edge come from the paper element underneath (`setPaperElement`).
    const bottom = this.sources[0];
    const [pw, ph] = this.pageSize(bottom);
    ctx.setTransform(...multiplyAffine(bottom.transform ?? IDENTITY, view));
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, pw, ph);

    const need = this.dpr * this.zoom;
    const visible = this.visibleRegion();
    const now = ++this.clock;
    for (const s of this.sources) {
      const t = s.transform ?? IDENTITY;
      ctx.setTransform(...multiplyAffine(t, view));
      ctx.globalAlpha = Math.max(0, Math.min(1, s.opacity));
      const key = sourceKey(s);
      const preview = this.previews.get(key);
      const pv = preview && typeof preview === "object" && "canvas" in preview ? preview : null;
      const srcNeed = need * affineScale(t);
      let srcVisible: BBox | null = null;
      try {
        srcVisible = transformBBox(invertAffine(t), visible);
      } catch {
        srcVisible = null;
      }
      const sharp = this.bestSharp(key, pv, srcNeed, srcVisible);
      if (pv) {
        pv.used = now;
        if (sharp) {
          // Keep the preview out from under the sharp bitmap: a tinted, translucent
          // sheet drawn twice would look darker and ghosted there.
          const r = sharp.region;
          const p = pv.region;
          ctx.save();
          ctx.beginPath();
          ctx.rect(p[0], p[1], p[2] - p[0], p[3] - p[1]);
          ctx.rect(r[0], r[1], r[2] - r[0], r[3] - r[1]);
          ctx.clip("evenodd");
          this.blit(pv);
          ctx.restore();
        } else {
          this.blit(pv);
        }
      }
      if (sharp) {
        sharp.used = now;
        this.blit(sharp);
      }
    }
    ctx.globalAlpha = 1;
  }

  /**
   * Pick the one sharp bitmap to draw for a sheet: one covering the view first,
   * then the scale closest to what the zoom needs. Skips bitmaps coarser than
   * the preview or far finer than needed (they would alias).
   */
  private bestSharp(key: string, pv: Bitmap | null, need: number, visible: BBox | null): Bitmap | null {
    let best: Bitmap | null = null;
    let bestScore = Infinity;
    for (const b of this.sharps) {
      if (b.key !== key || b.scale > need * 4 || (pv && b.scale <= pv.scale * 0.9)) continue;
      if (visible && !intersect(b.region, visible)) continue;
      const score = (visible && covers(b.region, visible) ? 0 : 100) + Math.abs(Math.log2(b.scale / need));
      if (score < bestScore) {
        best = b;
        bestScore = score;
      }
    }
    return best;
  }

  private blit(b: Bitmap) {
    const r = b.region;
    this.ctx.drawImage(b.canvas, r[0], r[1], r[2] - r[0], r[3] - r[1]);
  }

  // -------------------------------------------------------------- rendering

  private emitStatus() {
    let loading = false;
    let error: string | null = null;
    for (const s of this.sources) {
      const p = this.previews.get(sourceKey(s));
      if (p === "pending" || p === undefined) loading = true;
      else if (p instanceof Error) error = p.message;
    }
    const sig = `${loading}|${error}`;
    if (sig === this.lastStatus) return;
    this.lastStatus = sig;
    this.onStatus?.({ loading, error });
  }

  private ensurePreview(s: SheetSource) {
    const key = sourceKey(s);
    if (this.previews.has(key)) return;
    this.previews.set(key, "pending");
    const source = { ...s };
    loadPage(source.fileUrl, source.pageIndex)
      .then((page) => {
        const vp = page.getViewport({ scale: 1 });
        this.pageSizes.set(`${source.fileUrl}#${source.pageIndex}`, [vp.width, vp.height]);
        let scale = Math.min(3, PREVIEW_LONG_SIDE_PX / Math.max(vp.width, vp.height));
        scale = Math.min(scale, Math.sqrt(PREVIEW_MAX_PX / (vp.width * vp.height)));
        return this.renderRegion(source, [0, 0, vp.width, vp.height], scale, null);
      })
      .then((bitmap) => {
        if (this.destroyed) return releaseCanvas(bitmap.canvas);
        this.previews.set(key, bitmap);
        this.emitStatus();
        this.requestDraw();
        this.scheduleSharp();
      })
      .catch((err) => {
        if (this.destroyed || isRenderCancelled(err)) return;
        const message = err instanceof Error && err.message ? err.message : String(err);
        this.previews.set(key, new Error(`Could not draw the sheet: ${message}`));
        this.emitStatus();
      });
  }

  private trimPreviews() {
    if (this.previews.size <= MAX_PREVIEWS) return;
    const active = new Set(this.sources.map(sourceKey));
    const entries = [...this.previews.entries()]
      .filter(([k, v]) => !active.has(k) && v !== "pending")
      .sort((a, b) => (typeof a[1] === "object" && "used" in a[1] ? a[1].used : 0) - (typeof b[1] === "object" && "used" in b[1] ? b[1].used : 0));
    while (this.previews.size > MAX_PREVIEWS && entries.length) {
      const [k, v] = entries.shift()!;
      if (v && typeof v === "object" && "canvas" in v) releaseCanvas(v.canvas);
      this.previews.delete(k);
    }
  }

  /**
   * Render part of a page into a new canvas.
   *
   * @param s The sheet.
   * @param region Page region in sheet pt; snapped outward to whole pixels.
   * @param scale Device pixels per point.
   * @param slot When set, an earlier render in the same slot is cancelled.
   */
  private async renderRegion(s: SheetSource, region: BBox, scale: number, slot: string | null): Promise<Bitmap> {
    const [doc, page] = await Promise.all([loadDocument(s.fileUrl), loadPage(s.fileUrl, s.pageIndex)]);
    const x0 = Math.floor(region[0] * scale) / scale;
    const y0 = Math.floor(region[1] * scale) / scale;
    const w = Math.max(1, Math.ceil((region[2] - x0) * scale));
    const h = Math.max(1, Math.ceil((region[3] - y0) * scale));
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Canvas 2D is not available");
    const viewport = page.getViewport({ scale, offsetX: -x0 * scale, offsetY: -y0 * scale });
    const task = page.render({
      canvasContext: ctx,
      viewport,
      background: s.tint ? "rgba(0,0,0,0)" : "#ffffff",
      optionalContentConfigPromise: buildLayerConfig(doc, s.layers),
    });
    const entry: PendingTask = { cancel: () => task.cancel() };
    if (slot) {
      this.sharpTasks.get(slot)?.cancel();
      this.sharpTasks.set(slot, entry);
    }
    try {
      await task.promise;
    } catch (err) {
      releaseCanvas(canvas);
      throw err;
    } finally {
      if (slot && this.sharpTasks.get(slot) === entry) this.sharpTasks.delete(slot);
    }
    if (s.tint) {
      // Keep each pixel's coverage (alpha) and replace its colour with the tint.
      ctx.globalCompositeOperation = "source-in";
      ctx.fillStyle = s.tint;
      ctx.fillRect(0, 0, w, h);
      ctx.globalCompositeOperation = "source-over";
    }
    return { canvas, region: [x0, y0, x0 + w / scale, y0 + h / scale], scale, key: sourceKey(s), used: this.clock };
  }

  private scheduleSharp() {
    if (this.destroyed) return;
    if (this.settleTimer) clearTimeout(this.settleTimer);
    this.settleTimer = setTimeout(() => {
      this.settleTimer = null;
      this.requestDraw(); // redraw with the best filter now that the view is still
      this.renderSharp();
    }, SETTLE_MS);
  }

  private renderSharp() {
    if (this.destroyed || this.cssW <= 1) return;
    const need = this.dpr * this.zoom;
    const visible = this.visibleRegion();
    for (const s of this.sources) {
      const key = sourceKey(s);
      const preview = this.previews.get(key);
      if (!preview || preview === "pending" || preview instanceof Error) continue;
      const t = s.transform ?? IDENTITY;
      let inv: Affine;
      try {
        inv = invertAffine(t);
      } catch {
        continue;
      }
      const srcNeed = need * affineScale(t);
      // The preview is good enough when it is no coarser than needed and not more than 2x finer.
      if (srcNeed <= preview.scale * 1.05 && srcNeed >= preview.scale / 2) continue;
      const [pw, ph] = this.pageSize(s);
      const page: BBox = [0, 0, pw, ph];
      const srcVisible = intersect(transformBBox(inv, visible), page);
      if (!srcVisible) continue;
      let scale = bucketScale(srcNeed);
      const have = this.sharps.find((b) => b.key === key && b.scale === scale && covers(b.region, srcVisible));
      if (have) continue;
      const mw = (srcVisible[2] - srcVisible[0]) * MARGIN;
      const mh = (srcVisible[3] - srcVisible[1]) * MARGIN;
      let region = intersect([srcVisible[0] - mw, srcVisible[1] - mh, srcVisible[2] + mw, srcVisible[3] + mh], page) ?? srcVisible;
      const pixels = (r: BBox, k: number) => (r[2] - r[0]) * (r[3] - r[1]) * k * k;
      if (pixels(region, scale) > SHARP_MAX_PX) region = srcVisible;
      if (pixels(region, scale) > SHARP_MAX_PX) scale = scale * Math.sqrt(SHARP_MAX_PX / pixels(region, scale));
      const slot = key;
      this.renderRegion(s, region, scale, slot)
        .then((bitmap) => {
          if (this.destroyed) return releaseCanvas(bitmap.canvas);
          this.sharps.push(bitmap);
          this.sharps.sort((a, b) => b.used - a.used);
          while (this.sharps.length > MAX_SHARPS) releaseCanvas(this.sharps.pop()!.canvas);
          this.requestDraw();
        })
        .catch((err) => {
          if (!isRenderCancelled(err) && !this.destroyed) console.warn("Sharp render failed", err);
        });
    }
  }
}
