"use client";
/**
 * The canvas workspace (docs/ui-redesign-v3.md section 2): the sheet as white
 * paper on a dot grid, the Konva layers over it (issue markups, change
 * highlights, measurements, tool feedback), the agents' cursors, and the
 * floating chrome: tool pill, zoom pill, read-out pill, sheet chip, tool
 * cards and the slot for the issue card. Nothing is docked.
 *
 * Canvas space is the displayed sheet's page, in PDF points (contract B5).
 * The view (centre point + zoom) lives in a ref while the user pans or zooms:
 * each frame only moves the bitmap (`SheetRenderer`), the Konva groups
 * (`CanvasScene`) and whatever subscribed to the view (cursors, issue card),
 * with no React render. The store's `viewport` and `visibleRegionPt` are
 * written about 150 ms after movement stops.
 *
 * The displayed sheet is the active sheet, except while manual alignment is
 * picking points on the other sheet (R6.5), when that sheet is shown alone.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { api } from "@/lib/api/client";
import { qk, useElements, useFindings, useMeasurements, useSnap } from "@/lib/api/hooks";
import type { BBox, MeasurementOut, Point, SheetRevisionOut, ViewOut } from "@/lib/api/types";
import { IDENTITY, transformBBox, type Affine } from "@/lib/coords/affine";
import { formatM2, measureAreaM2, measureLength } from "@/lib/coords/measure";
import { fitBox, fitBoxInside, padBox, panBy, ptToScreen, screenToPt, visibleRegion, zoomAbout, type EdgeInsets, type ScreenView } from "@/lib/coords/screen";
import { bboxPtToMm, primaryScale, ptToMm, viewAt } from "@/lib/coords/sheet-world";
import { SheetRenderer, type RendererStatus, type SheetSource } from "@/lib/pdf/sheet-renderer";
import { SNAP_RADIUS_PX, SnapIndex, type SnapCandidate } from "@/lib/snap/snap-index";
import { useCanvasStore, type AlignPick, type Tool, type Viewport } from "@/lib/store/canvas-store";
import { PEOPLE_COLOUR } from "@/lib/agents/identity";
import { useSession } from "@/lib/agui/session-store";
import { UploadJobs } from "@/components/panels/UploadDrawings";
import AgentCursors from "./AgentCursors";
import { CanvasScene, type SceneBox, type SceneMarkup, type SceneTool } from "./canvas-scene";
import { PAPER_PX_PER_PT, ReadoutPill, SheetChip, TOOL_DEFS, ToolPill, ZoomPill, toolForKey } from "./CanvasChrome";
import type { CanvasStageProps } from "./CanvasStage";
import type { CardInsets } from "./card-placement";
import IssueCardSlot, { ISSUE_CARD_WIDTH } from "./IssueCardSlot";
import OverlayControls from "./OverlayControls";
import {
  DEFAULT_TINTS,
  SELECTION_COLOUR,
  TOOL_COLOUR,
  buildChanges,
  buildHighlights,
  buildMarkups,
  buildMeasurements,
  defaultRevisionId,
  distanceToPolyline,
  findRevision,
  formatScale,
  isRevisionHidden,
  lengthLabels,
  parseDistanceMm,
  pickElement,
  readDisplayName,
  revisionLabel,
  revisionLayers,
  selectionBoxes,
  waitsForCursor,
  type SheetTransforms,
} from "./scene-items";
import { Banner, CalibrateForm, MeasureCard, MeasurementPopover, PinForm, ToolHint } from "./ToolPanels";
import { cx } from "./ui";

/** Smallest region shown when moving to an element: about 14 m at 1:100, so its surroundings stay readable. */
const FOCUS_MIN_PT = 400;

const SNAP_TOOLS: ReadonlySet<Tool> = new Set<Tool>(["measure", "area", "pin", "calibrate", "align"]);
const DRAG_THRESHOLD_PX = 4;
const MAX_ZOOM = 40;
const COMMIT_MS = 150;
const EMPTY_VIEWS: ViewOut[] = [];
const NO_KEYS: ReadonlySet<string> = new Set();
/** Spacing of the `.dot-grid` background, in px. */
const DOT_GRID_PX = 20;
/** Clear space between the sheet and the canvas edge when the sheet is fitted. */
const FIT_EDGE_PX = 24;
/** Height of the band the floating pills use at the top and the bottom of the canvas. */
const CHROME_BAND_PX = 68;
/** From this canvas width, the zoom pill, the tool pill and the read-out pill fit side by side along the bottom. */
const ONE_ROW_FROM_PX = 850;
/** From this canvas width, messages share the top row with the sheet chip. */
const WIDE_FROM_PX = 1180;

/** Space kept free around a fitted sheet: the pills' bands when the canvas is tall enough to spare them. */
function fitInsets(heightPx: number): EdgeInsets {
  const band = heightPx >= 420 ? CHROME_BAND_PX : FIT_EDGE_PX;
  return { top: band, right: FIT_EDGE_PX, bottom: band, left: FIT_EDGE_PX };
}

function pageBox(r: SheetRevisionOut): BBox {
  return [0, 0, r.width_pt, r.height_pt];
}

function errorMessage(err: unknown): string {
  return err instanceof Error && err.message ? err.message : "Something went wrong. Try again.";
}

interface ToolLive {
  path: Point[];
  cursor: Point | null;
  snap: SnapCandidate | null;
  hover: SceneBox | null;
}

interface ToolStatic {
  selection: SceneBox[];
  picks: SceneTool["picks"];
  frozenPath: Point[];
  colour: string;
  closed: boolean;
}

export default function CanvasWorkspace({ project, issueCard, chrome = "floating" }: CanvasStageProps) {
  const projectId = project.project.id;
  const qc = useQueryClient();

  // ------------------------------------------------------------------ store
  const activeId = useCanvasStore((s) => s.activeSheetRevisionId);
  const alignPick = useCanvasStore((s) => s.alignPick);
  const overlay = useCanvasStore((s) => s.overlay);
  const tool = useCanvasStore((s) => s.tool);
  const snapEnabled = useCanvasStore((s) => s.snapEnabled);
  const pdfLayerVisibility = useCanvasStore((s) => s.pdfLayerVisibility);
  const overlayVisibility = useCanvasStore((s) => s.overlayVisibility);
  const hiddenDisciplines = useCanvasStore((s) => s.hiddenDisciplines);
  const hiddenIds = useCanvasStore((s) => s.hiddenSheetRevisionIds);
  const selection = useCanvasStore((s) => s.selection);
  const highlights = useCanvasStore((s) => s.highlights);
  const changeHighlights = useCanvasStore((s) => s.changeHighlights);
  const liveMeasure = useCanvasStore((s) => s.liveMeasure);
  const showLowConfidence = useCanvasStore((s) => s.showLowConfidence);
  const pendingFocus = useCanvasStore((s) => s.pendingFocus);

  // ------------------------------------------------------- what is shown
  const displayId = alignPick ? (alignPick.stage === "base" ? alignPick.baseSheetRevisionId : alignPick.otherSheetRevisionId) : activeId;
  const displayRev = findRevision(project, displayId);
  const displayRevId = displayRev?.id ?? null;
  const overlayActive = !alignPick && !!overlay && !!displayRev && overlay.baseSheetRevisionId === displayRev.id;
  const otherRev = overlayActive && overlay ? findRevision(project, overlay.otherSheetRevisionId) : null;
  const otherRevId = otherRev?.id ?? null;
  const overlayTransform: Affine | null = overlayActive && overlay ? (overlay.alignment.transform as Affine) : null;
  const displayVisible = !!displayRev && !isRevisionHidden(displayRev, hiddenDisciplines, hiddenIds);
  const otherVisible = !!otherRev && !isRevisionHidden(otherRev, hiddenDisciplines, hiddenIds);
  const views = displayRev?.views ?? EMPTY_VIEWS;
  const hasScale = primaryScale(views) !== null;

  // ------------------------------------------------------------ server data
  const { data: elements } = useElements(displayRevId);
  const { data: snapData } = useSnap(displayRevId);
  const { data: findings } = useFindings(projectId);
  const { data: measurements } = useMeasurements(projectId);
  const snapIndex = useMemo(() => (snapData ? new SnapIndex(snapData.segments) : null), [snapData]);

  // ------------------------------------------------------------- local state
  const containerRef = useRef<HTMLDivElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const paperRef = useRef<HTMLDivElement>(null);
  const bitmapRef = useRef<HTMLCanvasElement>(null);
  const konvaRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLDivElement>(null);
  const rendererRef = useRef<SheetRenderer | null>(null);
  const sceneRef = useRef<CanvasScene | null>(null);
  const viewRef = useRef<ScreenView>({ centerPt: [0, 0], zoom: 0.5, widthPx: 0, heightPx: 0 });
  const [size, setSize] = useState<[number, number]>([0, 0]);
  const [renderStatus, setRenderStatus] = useState<RendererStatus>({ loading: false, error: null });
  const [pinDraft, setPinDraft] = useState<{ pt: Point; screen: Point } | null>(null);
  const [calibDraft, setCalibDraft] = useState<{ p1: Point; p2: Point; screen: Point } | null>(null);
  const [popover, setPopover] = useState<{ id: string; screen: Point } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [hoverTip, setHoverTip] = useState<{ id: string; text: string; screen: Point } | null>(null);
  const [aligning, setAligning] = useState(false);
  const [alignError, setAlignError] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState<string[]>([]);
  /** Issues an agent has announced but its cursor has not reached yet; their markups appear when it arrives. */
  const [notYetReached, setNotYetReached] = useState<ReadonlySet<string>>(NO_KEYS);
  /** Issues that have been on the canvas before; these never wait for a cursor again (a review run twice). */
  const knownFindings = useRef(new Set<string>());
  const toolLive = useRef<ToolLive>({ path: [], cursor: null, snap: null, hover: null });

  // ------------------------------------------------------- derived drawing
  const transforms = useMemo<SheetTransforms>(() => {
    const m: SheetTransforms = new Map();
    if (displayRevId && displayVisible) m.set(displayRevId, IDENTITY);
    if (otherRevId && otherVisible && overlayTransform) m.set(otherRevId, overlayTransform);
    return m;
  }, [displayRevId, displayVisible, otherRevId, otherVisible, overlayTransform]);

  const selectedFinding = useMemo(() => findings?.find((f) => f.id === selection.findingId) ?? null, [findings, selection.findingId]);

  const markups = useMemo<SceneMarkup[]>(
    () =>
      buildMarkups(findings, transforms, {
        showMarkups: overlayVisibility.pins,
        showLowConfidence,
        selectedFindingId: selection.findingId,
        selectedIndex: selection.evidenceIndex,
        notYetReached,
        alreadyKnown: knownFindings.current,
      }),
    [findings, transforms, showLowConfidence, selection.findingId, selection.evidenceIndex, overlayVisibility.pins, notYetReached],
  );
  useEffect(() => {
    const known = knownFindings.current;
    for (const f of findings ?? []) if (!known.has(f.id) && !waitsForCursor(f, { notYetReached })) known.add(f.id);
  }, [findings, notYetReached]);
  const highlightBoxes = useMemo(() => buildHighlights(highlights, transforms, overlayVisibility.highlights), [highlights, transforms, overlayVisibility.highlights]);
  const pageWidthPt = displayRev?.width_pt;
  const changeBoxes = useMemo(
    () => (overlayVisibility.changes ? buildChanges(changeHighlights, transforms, pageWidthPt) : []),
    [changeHighlights, transforms, overlayVisibility.changes, pageWidthPt],
  );
  const measureItems = useMemo(
    () => buildMeasurements(measurements, liveMeasure, transforms, overlayVisibility.measurements),
    [measurements, liveMeasure, transforms, overlayVisibility.measurements],
  );
  const selBoxes = useMemo(() => (displayVisible ? selectionBoxes(elements, selection.elementIds) : []), [elements, selection.elementIds, displayVisible]);
  const keptById = useMemo(() => new Map<string, MeasurementOut>((measurements ?? []).map((m) => [m.id, m])), [measurements]);

  // The issue card opens beside the selected issue's current evidence, when that is on a shown sheet.
  const cardEvidence = selectedFinding?.evidence[selection.evidenceIndex];
  const cardMarkupId = issueCard && selectedFinding && cardEvidence && transforms.has(cardEvidence.sheet_revision_id) ? `${selectedFinding.id}:${selection.evidenceIndex}` : null;

  const sources = useMemo<SheetSource[]>(() => {
    const src = (r: SheetRevisionOut, tint: string | null, opacity: number, transform: Affine | null): SheetSource => ({
      revisionId: r.id,
      fileUrl: r.file_url,
      pageIndex: r.page_index,
      widthPt: r.width_pt,
      heightPt: r.height_pt,
      layers: revisionLayers(r, pdfLayerVisibility[r.id]),
      tint,
      opacity,
      transform,
    });
    const out: SheetSource[] = [];
    if (displayRev && displayVisible) out.push(src(displayRev, overlayActive && overlay ? overlay.tints[0] : null, overlayActive && overlay ? overlay.opacity[0] : 1, null));
    if (overlayActive && overlay && otherRev && otherVisible) out.push(src(otherRev, overlay.tints[1], overlay.opacity[1], overlay.alignment.transform as Affine));
    return out;
  }, [displayRev, displayVisible, otherRev, otherVisible, overlayActive, overlay, pdfLayerVisibility]);

  // Tool-layer content that only changes with React state.
  const toolStatic = useMemo<ToolStatic>(() => {
    const picks: SceneTool["picks"] = [];
    let frozenPath: Point[] = [];
    if (alignPick) {
      const pts = alignPick.stage === "base" ? alignPick.basePoints : alignPick.otherPoints;
      const colour = alignPick.stage === "base" ? DEFAULT_TINTS[0] : DEFAULT_TINTS[1];
      pts.forEach((pt, i) => picks.push({ pt, label: String(i + 1), colour }));
    }
    if (calibDraft) frozenPath = [calibDraft.p1, calibDraft.p2];
    if (pinDraft) picks.push({ pt: pinDraft.pt, label: "New pin", colour: PEOPLE_COLOUR });
    const colour = tool === "align" ? (alignPick?.stage === "other" ? DEFAULT_TINTS[1] : DEFAULT_TINTS[0]) : TOOL_COLOUR;
    return { selection: selBoxes, picks, frozenPath, colour, closed: tool === "area" };
  }, [alignPick, calibDraft, pinDraft, tool, selBoxes]);

  // Latest values for the pointer handlers (which are attached once).
  const latest = useRef({ tool, snapEnabled, displayRev, elements, snapIndex, measureItems, toolStatic, hasScale, alignPick, selection });
  useLayoutEffect(() => {
    latest.current = { tool, snapEnabled, displayRev, elements, snapIndex, measureItems, toolStatic, hasScale, alignPick, selection };
  });

  // ----------------------------------------------------------- view helpers
  const commitTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastCommitted = useRef<Viewport | null>(null);
  const animFrame = useRef(0);
  /** Things that follow the view without a React render: the zoom read-out, agent cursors, the issue card. */
  const viewSubscribers = useRef(new Set<() => void>());
  const gridOffset = useRef<Point>([0, 0]);
  /** True while the whole sheet is fitted and the person has not moved it: a resize then fits it again. */
  const fittedToSheet = useRef(false);

  const getView = useCallback(() => viewRef.current, []);
  const subscribeView = useCallback((fn: () => void) => {
    viewSubscribers.current.add(fn);
    return () => {
      viewSubscribers.current.delete(fn);
    };
  }, []);
  const notifyView = useCallback(() => {
    for (const fn of viewSubscribers.current) fn();
  }, []);
  const getBounds = useCallback((markupId: string) => sceneRef.current?.markupBounds(markupId) ?? null, []);

  const applyView = useCallback(
    (v: ScreenView) => {
      viewRef.current = v;
      rendererRef.current?.setView(v.centerPt, v.zoom);
      sceneRef.current?.setView(v);
      notifyView();
      if (commitTimer.current) clearTimeout(commitTimer.current);
      commitTimer.current = setTimeout(() => {
        commitTimer.current = null;
        const cur = viewRef.current;
        const vp: Viewport = { centerPt: cur.centerPt, zoom: cur.zoom };
        lastCommitted.current = vp;
        const s = useCanvasStore.getState();
        s.setViewport(vp);
        s.setVisibleRegion(cur.widthPx > 0 && s.activeSheetRevisionId ? visibleRegion(cur) : null, [cur.widthPx, cur.heightPx]);
      }, COMMIT_MS);
    },
    [notifyView],
  );

  /** Pan by a drag, and slide the dot grid with the sheet so the surface feels like one thing. */
  const panView = useCallback(
    (dx: number, dy: number) => {
      fittedToSheet.current = false;
      applyView(panBy(viewRef.current, dx, dy));
      const g = gridOffset.current;
      g[0] = (((g[0] + dx) % DOT_GRID_PX) + DOT_GRID_PX) % DOT_GRID_PX;
      g[1] = (((g[1] + dy) % DOT_GRID_PX) + DOT_GRID_PX) % DOT_GRID_PX;
      // The grid layer is one tile larger than the canvas on every side, so a shift of under a tile never shows an edge.
      const el = gridRef.current;
      if (el) el.style.transform = `translate3d(${g[0]}px, ${g[1]}px, 0)`;
    },
    [applyView],
  );

  const stopAnimation = useCallback(() => {
    if (animFrame.current) cancelAnimationFrame(animFrame.current);
    animFrame.current = 0;
  }, []);

  const animateTo = useCallback(
    (target: { centerPt: Point; zoom: number }, ms: number) => {
      stopAnimation();
      const from = viewRef.current;
      if (ms <= 0 || !from.widthPx) {
        applyView({ ...from, ...target });
        return;
      }
      const t0 = performance.now();
      const lz0 = Math.log(from.zoom);
      const lz1 = Math.log(target.zoom);
      const step = (now: number) => {
        const t = Math.min(1, (now - t0) / ms);
        const e = 1 - (1 - t) ** 3;
        applyView({
          ...viewRef.current,
          zoom: Math.exp(lz0 + (lz1 - lz0) * e),
          centerPt: [from.centerPt[0] + (target.centerPt[0] - from.centerPt[0]) * e, from.centerPt[1] + (target.centerPt[1] - from.centerPt[1]) * e],
        });
        animFrame.current = t < 1 ? requestAnimationFrame(step) : 0;
      };
      animFrame.current = requestAnimationFrame(step);
    },
    [applyView, stopAnimation],
  );

  /**
   * Fit a page box in the canvas, clear of the pills.
   *
   * `shiftLeftPx` moves the box's centre that far left of the canvas centre,
   * to leave room on the right for the issue card. `wholeSheet` says the box
   * is the page itself, so the fit is kept when the canvas changes size.
   */
  const fitTo = useCallback(
    (box: BBox, animate: boolean, shiftLeftPx = 0, wholeSheet = false) => {
      const v = viewRef.current;
      if (!v.widthPx || !v.heightPx) return;
      fittedToSheet.current = wholeSheet;
      const fit = fitBoxInside(box, v.widthPx, v.heightPx, fitInsets(v.heightPx), MAX_ZOOM);
      if (shiftLeftPx) fit.centerPt = [fit.centerPt[0] + shiftLeftPx / fit.zoom, fit.centerPt[1]];
      animateTo(fit, animate ? 280 : 0);
    },
    [animateTo],
  );

  const zoomLimits = useCallback((): [number, number] => {
    const v = viewRef.current;
    const rev = latest.current.displayRev;
    if (!rev || !v.widthPx) return [0.005, MAX_ZOOM];
    const fit = fitBox(pageBox(rev), v.widthPx, v.heightPx, FIT_EDGE_PX).zoom;
    return [fit / 10, MAX_ZOOM];
  }, []);

  const refreshTool = useCallback(() => {
    const s = latest.current.toolStatic;
    const live = toolLive.current;
    const path = live.path.length ? live.path : s.frozenPath;
    const drawing = live.path.length > 0;
    sceneRef.current?.setTool({
      selection: s.selection,
      hover: live.hover,
      path,
      cursor: drawing ? live.cursor : null,
      closed: s.closed,
      colour: s.colour,
      picks: s.picks,
      snap: live.snap ? { kind: live.snap.kind, pt: live.snap.pt } : null,
    });
  }, []);

  // The mouse cursor over the canvas: set by hand, because it changes on pointer moves, not on renders.
  const pointerState = useRef({ grabbing: false, overMarkup: false });
  const applyCursor = useCallback(() => {
    const el = inputRef.current;
    if (!el) return;
    const t = latest.current.tool;
    const p = pointerState.current;
    el.style.cursor = p.grabbing ? "grabbing" : p.overMarkup ? "pointer" : t === "pan" ? "grab" : t === "select" ? "default" : "crosshair";
  }, []);

  // ------------------------------------------------------ mount and resize
  useEffect(() => {
    const container = containerRef.current;
    const canvas = bitmapRef.current;
    const konvaDiv = konvaRef.current;
    if (!container || !canvas || !konvaDiv) return;
    const renderer = new SheetRenderer(canvas, setRenderStatus);
    renderer.setPaperElement(paperRef.current);
    const scene = new CanvasScene(konvaDiv);
    rendererRef.current = renderer;
    sceneRef.current = scene;
    const resize = () => {
      const r = container.getBoundingClientRect();
      const w = Math.max(1, Math.round(r.width));
      const h = Math.max(1, Math.round(r.height));
      renderer.setSize(w, h);
      scene.resize(w, h);
      const rev = latest.current.displayRev;
      // A fitted sheet stays fitted when a panel opens or closes; a view the person chose is left alone.
      const refit = fittedToSheet.current && rev ? fitBoxInside(pageBox(rev), w, h, fitInsets(h), MAX_ZOOM) : null;
      applyView({ ...viewRef.current, ...refit, widthPx: w, heightPx: h });
      setSize((old) => (old[0] === w && old[1] === h ? old : [w, h]));
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(container);
    // Labels are measured with the page's font; draw them again once it has loaded.
    let alive = true;
    void document.fonts?.ready.then(() => {
      if (alive) scene.refresh();
    });
    return () => {
      alive = false;
      ro.disconnect();
      renderer.destroy();
      scene.destroy();
      rendererRef.current = null;
      sceneRef.current = null;
      if (commitTimer.current) clearTimeout(commitTimer.current);
    };
  }, [applyView]);

  // Follow a viewport written to the store by someone else.
  useEffect(
    () =>
      useCanvasStore.subscribe((s, prev) => {
        if (s.viewport === prev.viewport || s.viewport === lastCommitted.current) return;
        lastCommitted.current = s.viewport;
        stopAnimation();
        fittedToSheet.current = false;
        applyView({ ...viewRef.current, centerPt: s.viewport.centerPt, zoom: s.viewport.zoom });
      }),
    [applyView, stopAnimation],
  );

  // ----------------------------------------------------- push to renderers
  useEffect(() => rendererRef.current?.setSources(sources), [sources]);
  useEffect(() => sceneRef.current?.setHighlights(highlightBoxes), [highlightBoxes]);
  useEffect(() => sceneRef.current?.setChanges(changeBoxes), [changeBoxes]);
  useEffect(() => sceneRef.current?.setMeasurements(measureItems), [measureItems]);
  useEffect(() => {
    sceneRef.current?.setMarkups(markups);
    // The issue card is anchored to a markup: let it find the markup's new place.
    notifyView();
  }, [markups, notifyView]);
  useEffect(() => refreshTool(), [toolStatic, refreshTool]);

  // ------------------------------------------------- project and sheet setup
  useEffect(() => {
    const s = useCanvasStore.getState();
    if (s.projectId !== projectId) s.setProject(projectId);
    if (!activeId && !alignPick) {
      const id = defaultRevisionId(project);
      if (id) s.setActiveSheet(id);
    }
  }, [project, projectId, activeId, alignPick]);

  useEffect(() => {
    if (!displayRevId) useCanvasStore.getState().setVisibleRegion(null, [viewRef.current.widthPx, viewRef.current.heightPx]);
  }, [displayRevId]);

  // Fit on sheet change and on focus requests (R4.5, R4.6).
  const lastFitRef = useRef<string | null>(null);
  const hasIssueCard = !!issueCard;
  const selectedEvidence = selectedFinding ? (selectedFinding.evidence[selection.evidenceIndex] ?? selectedFinding.evidence[0]) : undefined;
  useEffect(() => {
    if (!size[0] || !size[1]) return;
    const s = useCanvasStore.getState();
    const pf = pendingFocus;
    if (pf) {
      const target = findRevision(project, pf.sheetRevisionId);
      if (!target) {
        s.consumeFocus();
        return;
      }
      const onDisplay = pf.sheetRevisionId === displayRevId;
      const onOther = !!overlayTransform && pf.sheetRevisionId === otherRevId;
      if (onDisplay || onOther) {
        let box = pf.bboxPt ? padBox(pf.bboxPt, 0.6, FOCUS_MIN_PT) : pageBox(target);
        if (onOther && overlayTransform) box = transformBBox(overlayTransform, box);
        const sameSheet = lastFitRef.current === displayRevId;
        lastFitRef.current = displayRevId;
        // With the card about to open on the right, show the evidence left of centre so both fit.
        const room = Math.min(ISSUE_CARD_WIDTH + 24, size[0] - 2 * FIT_EDGE_PX - 160);
        const ev = selectedEvidence;
        const forCard = hasIssueCard && room >= 100 && !!pf.bboxPt && !!ev && ev.sheet_revision_id === pf.sheetRevisionId && ev.bbox_pt.every((n, i) => n === pf.bboxPt?.[i]);
        fitTo(box, sameSheet, forCard ? room / 2 : 0, !pf.bboxPt && onDisplay);
        s.consumeFocus();
        return;
      }
      if (!alignPick) return; // the store is switching sheets; wait for the next render
    }
    if (displayRev && lastFitRef.current !== displayRev.id) {
      lastFitRef.current = displayRev.id;
      fitTo(pageBox(displayRev), false, 0, true);
    }
  }, [size, pendingFocus, project, displayRev, displayRevId, otherRevId, overlayTransform, alignPick, fitTo, hasIssueCard, selectedEvidence]);

  // Selecting an issue elsewhere (the Issues list, the chat) moves to its evidence (R4.6, R9.3).
  // A click on a markup sets `focusedKey` first, so the view stays where the person is looking.
  const focusedKey = useRef<string | null>(null);
  useEffect(() => {
    const fid = selection.findingId;
    if (!fid) {
      focusedKey.current = null;
      return;
    }
    const key = `${fid}:${selection.evidenceIndex}`;
    if (focusedKey.current === key || !selectedFinding) return;
    focusedKey.current = key;
    const ev = selectedFinding.evidence[selection.evidenceIndex] ?? selectedFinding.evidence[0];
    if (ev) useCanvasStore.getState().focus(ev.sheet_revision_id, ev.bbox_pt);
  }, [selection.findingId, selection.evidenceIndex, selectedFinding]);

  // A new tool or sheet starts with a clean slate.
  useEffect(() => {
    toolLive.current = { path: [], cursor: null, snap: null, hover: null };
    setPinDraft(null);
    setCalibDraft(null);
    setPopover(null);
    setNotice(null);
    setHoverTip(null);
    pointerState.current.overMarkup = false;
    sceneRef.current?.setHoveredMarkup(null);
    applyCursor();
    refreshTool();
  }, [tool, displayRevId, refreshTool, applyCursor]);

  // A new scale (calibration) changes the mm under a cursor that has not moved.
  useEffect(() => {
    const s = useCanvasStore.getState();
    if (s.cursorPt) s.setCursor(s.cursorPt, ptToMm(views, s.cursorPt));
  }, [views]);

  useEffect(() => {
    if (!flash) return;
    const t = setTimeout(() => setFlash(null), 4000);
    return () => clearTimeout(t);
  }, [flash]);

  // ------------------------------------------------------------ hit tests
  const hitMarkup = (p: Point, where: "anywhere" | "edge"): SceneMarkup | null => sceneRef.current?.hitMarkup(p, where) ?? null;

  const hitMeasurement = (p: Point): string | null => {
    const v = viewRef.current;
    for (const m of latest.current.measureItems) {
      if (!m.id.startsWith("m:")) continue;
      const pts = m.points.map((q) => ptToScreen(v, q));
      if (distanceToPolyline(p, pts, m.kind === "area") <= 6) return m.id.slice(2);
    }
    return null;
  };

  const snapAt = (raw: Point, altKey: boolean): SnapCandidate | null => {
    const L = latest.current;
    if (!SNAP_TOOLS.has(L.tool) || !L.snapEnabled || altKey || !L.snapIndex) return null;
    return L.snapIndex.find(raw, SNAP_RADIUS_PX / viewRef.current.zoom);
  };

  // ------------------------------------------------------- cursor read-out
  const cursorFrame = useRef(0);
  const cursorPending = useRef<Point | null>(null);
  const reportCursor = (pt: Point | null) => {
    cursorPending.current = pt;
    if (cursorFrame.current) return;
    cursorFrame.current = requestAnimationFrame(() => {
      cursorFrame.current = 0;
      const p = cursorPending.current;
      const rev = latest.current.displayRev;
      useCanvasStore.getState().setCursor(p, p && rev ? ptToMm(rev.views, p) : null);
    });
  };

  // ------------------------------------------------------------- actions
  const noScaleMessage = "Measuring needs a scale, and this part of the sheet has none. Set the scale first with the Calibrate tool.";

  const closeCard = useCallback(() => useCanvasStore.getState().selectFinding(null), []);
  /** Slide the sheet left so the issue card has room beside its markup. */
  const makeRoomForCard = useCallback(
    (shiftLeftPx: number) => {
      fittedToSheet.current = false;
      const v = viewRef.current;
      animateTo({ centerPt: [v.centerPt[0] + shiftLeftPx / v.zoom, v.centerPt[1]], zoom: v.zoom }, 220);
    },
    [animateTo],
  );

  /** Select the issue behind a markup without moving the view: the person is already looking at it. */
  const selectMarkup = (m: SceneMarkup) => {
    setHoverTip(null);
    focusedKey.current = `${m.findingId}:${m.evidenceIndex}`;
    useCanvasStore.getState().selectFinding(m.findingId, m.evidenceIndex);
  };

  const finishArea = () => {
    const L = latest.current;
    const rev = L.displayRev;
    const v = viewRef.current;
    const pts: Point[] = [];
    for (const p of toolLive.current.path) {
      const last = pts[pts.length - 1];
      if (!last || Math.hypot((p[0] - last[0]) * v.zoom, (p[1] - last[1]) * v.zoom) > 2) pts.push(p);
    }
    toolLive.current.path = [];
    refreshTool();
    if (!rev || pts.length < 3) return;
    const a = measureAreaM2(rev.views, pts);
    if (a === null) {
      setNotice(noScaleMessage);
      return;
    }
    useCanvasStore.getState().setLiveMeasure({ sheetRevisionId: rev.id, pointsPt: pts, distanceMm: null, dxMm: null, dyMm: null, areaM2: a });
  };

  const runAlign = async (pick: AlignPick, otherPoints: Point[]) => {
    setAligning(true);
    setAlignError(null);
    try {
      const alignment = await api.align(pick.baseSheetRevisionId, pick.otherSheetRevisionId, { base: pick.basePoints, other: otherPoints });
      const s = useCanvasStore.getState();
      const prev = s.overlay;
      s.setOverlay({
        baseSheetRevisionId: pick.baseSheetRevisionId,
        otherSheetRevisionId: pick.otherSheetRevisionId,
        alignment,
        opacity: prev?.opacity ?? [1, 0.85],
        tints: prev?.tints ?? DEFAULT_TINTS,
      });
      s.setTool("pan");
    } catch (err) {
      setAlignError(`The sheets could not be lined up: ${errorMessage(err)} Pick the two points on the second sheet again.`);
      useCanvasStore.getState().setAlignPick({ ...pick, otherPoints: [] });
    } finally {
      setAligning(false);
    }
  };

  const handleClick = (p: Point, e: { altKey: boolean; shiftKey: boolean }) => {
    const L = latest.current;
    const v = viewRef.current;
    const rev = L.displayRev;
    const s = useCanvasStore.getState();
    const raw = screenToPt(v, p);
    const pt = snapAt(raw, e.altKey)?.pt ?? raw;
    setPopover(null);

    if (L.tool === "pan" || L.tool === "select") {
      // With Select, the inside of a large markup stays free for picking the elements in it.
      const hit = hitMarkup(p, L.tool === "select" ? "edge" : "anywhere");
      if (hit) {
        selectMarkup(hit);
        return;
      }
      if (L.tool === "pan") {
        // A click on empty canvas closes the issue card.
        if (s.selection.findingId) s.selectFinding(null);
        return;
      }
      const mid = hitMeasurement(p);
      if (mid) {
        setPopover({ id: mid, screen: p });
        return;
      }
      const el = pickElement(L.elements, raw, 3 / v.zoom);
      if (!el) {
        const inside = hitMarkup(p, "anywhere");
        if (inside) {
          selectMarkup(inside);
          return;
        }
        if (!e.shiftKey) s.select([]);
        if (s.selection.findingId) s.selectFinding(null);
        return;
      }
      if (s.selection.findingId) s.selectFinding(null);
      const item = { id: el.id, type: el.type, tag: el.tag };
      if (e.shiftKey) {
        const cur = s.selection.elements;
        s.select(cur.some((x) => x.id === el.id) ? cur.filter((x) => x.id !== el.id) : [...cur, item]);
      } else {
        s.select([item]);
      }
      return;
    }
    if (!rev) return;

    if (L.tool === "measure") {
      const path = toolLive.current.path;
      if (path.length === 0) {
        if (!measureLength(rev.views, pt, pt)) {
          setNotice(noScaleMessage);
          return;
        }
        setNotice(null);
        s.setLiveMeasure(null);
        toolLive.current.path = [pt];
      } else {
        const r = measureLength(rev.views, path[0], pt);
        toolLive.current.path = [];
        if (r) s.setLiveMeasure({ sheetRevisionId: rev.id, pointsPt: [path[0], pt], distanceMm: r.distanceMm, dxMm: r.dxMm, dyMm: r.dyMm });
      }
      refreshTool();
      return;
    }

    if (L.tool === "area") {
      const path = toolLive.current.path;
      if (path.length === 0) {
        if (!measureLength(rev.views, pt, pt)) {
          setNotice(noScaleMessage);
          return;
        }
        setNotice(null);
        s.setLiveMeasure(null);
      }
      if (path.length >= 3) {
        const first = ptToScreen(v, path[0]);
        if (Math.hypot(first[0] - p[0], first[1] - p[1]) <= SNAP_RADIUS_PX) {
          finishArea();
          return;
        }
      }
      toolLive.current.path = [...path, pt];
      refreshTool();
      return;
    }

    if (L.tool === "pin") {
      setPinDraft({ pt, screen: ptToScreen(v, pt) });
      return;
    }

    if (L.tool === "calibrate") {
      const path = toolLive.current.path;
      if (path.length === 0) {
        setCalibDraft(null);
        toolLive.current.path = [pt];
      } else {
        toolLive.current.path = [];
        if (Math.hypot(pt[0] - path[0][0], pt[1] - path[0][1]) < 1e-6) {
          setNotice("Pick two different points.");
        } else {
          setCalibDraft({ p1: path[0], p2: pt, screen: ptToScreen(v, pt) });
        }
      }
      refreshTool();
      return;
    }

    if (L.tool === "align") {
      const pick = s.alignPick;
      if (!pick || aligning) return;
      setAlignError(null);
      if (pick.stage === "base") {
        const basePoints = [...pick.basePoints, pt].slice(0, 2);
        s.setAlignPick({ ...pick, basePoints, stage: basePoints.length >= 2 ? "other" : "base" });
      } else {
        const otherPoints = [...pick.otherPoints, pt].slice(0, 2);
        s.setAlignPick({ ...pick, otherPoints });
        if (otherPoints.length >= 2) void runAlign(pick, otherPoints);
      }
    }
  };

  const keepMeasure = async () => {
    const lm = useCanvasStore.getState().liveMeasure;
    if (!lm) return;
    const isArea = lm.areaM2 !== undefined && lm.areaM2 !== null && lm.pointsPt.length >= 3;
    await api.addMeasurement(lm.sheetRevisionId, { kind: isArea ? "area" : "length", points_pt: lm.pointsPt, author_name: readDisplayName() });
    await qc.invalidateQueries({ queryKey: qk.measurements(projectId) });
    useCanvasStore.getState().setLiveMeasure(null);
    setFlash("Measurement kept on the sheet.");
  };

  const submitPin = async (title: string, note: string) => {
    const d = pinDraft;
    const rev = latest.current.displayRev;
    if (!d || !rev) return;
    const half = Math.max(4, 8 / viewRef.current.zoom);
    const bbox: BBox = [d.pt[0] - half, d.pt[1] - half, d.pt[0] + half, d.pt[1] + half];
    await api.createFinding(projectId, {
      title,
      body: note,
      author_name: readDisplayName(),
      evidence: [{ sheet_revision_id: rev.id, bbox_pt: bbox, bbox_mm: bboxPtToMm(rev.views, bbox), element_id: null, quote: null, label: null }],
    });
    await qc.invalidateQueries({ queryKey: qk.findings(projectId) });
    setPinDraft(null);
    setFlash("Pin placed.");
  };

  const submitCalibration = async (distanceMm: number) => {
    const d = calibDraft;
    const rev = latest.current.displayRev;
    if (!d || !rev) return;
    const updated = await api.calibrate(rev.id, d.p1, d.p2, distanceMm);
    await Promise.all([qc.invalidateQueries({ queryKey: qk.project(projectId) }), qc.invalidateQueries({ queryKey: qk.elements(rev.id) })]);
    const scale = viewAt(updated.views, d.p1)?.scale_denominator ?? primaryScale(updated.views);
    setCalibDraft(null);
    setFlash(scale ? `Scale set to ${formatScale(scale)}.` : "Scale updated.");
    useCanvasStore.getState().setTool("pan");
  };

  const deleteMeasurement = async (id: string) => {
    await api.deleteMeasurement(id);
    await qc.invalidateQueries({ queryKey: qk.measurements(projectId) });
    setPopover(null);
  };

  const cancelInProgress = (): boolean => {
    const live = toolLive.current;
    if (live.path.length || pinDraft || calibDraft || popover) {
      live.path = [];
      setPinDraft(null);
      setCalibDraft(null);
      setPopover(null);
      refreshTool();
      return true;
    }
    return false;
  };

  // ------------------------------------------------------- pointer input
  const drag = useRef<{ id: number; start: Point; last: Point; panning: boolean } | null>(null);
  const pointers = useRef(new Map<number, Point>());
  const pinch = useRef<{ dist: number; mid: Point } | null>(null);

  const local = (e: { clientX: number; clientY: number }): Point => {
    const r = inputRef.current?.getBoundingClientRect();
    return r ? [e.clientX - r.left, e.clientY - r.top] : [e.clientX, e.clientY];
  };

  const setGrabbing = (on: boolean) => {
    pointerState.current.grabbing = on;
    applyCursor();
  };

  const clearMarkupHover = () => {
    if (pointerState.current.overMarkup) {
      pointerState.current.overMarkup = false;
      applyCursor();
    }
    sceneRef.current?.setHoveredMarkup(null);
    setHoverTip(null);
  };

  const hover = (p: Point, altKey: boolean) => {
    const L = latest.current;
    const v = viewRef.current;
    const raw = screenToPt(v, p);
    const snap = snapAt(raw, altKey);
    const pt = snap?.pt ?? raw;
    const live = toolLive.current;
    live.cursor = pt;
    live.snap = snap;
    const picking = L.tool === "pan" || L.tool === "select";
    const markup = picking ? hitMarkup(p, L.tool === "select" ? "edge" : "anywhere") : null;
    if (L.tool === "select" && !markup) {
      const el = pickElement(L.elements, raw, 3 / v.zoom);
      live.hover = el ? { id: `hover:${el.id}`, bbox: el.bbox_pt, colour: SELECTION_COLOUR } : null;
    } else {
      live.hover = null;
    }
    refreshTool();
    reportCursor(pt);
    sceneRef.current?.setHoveredMarkup(markup?.id ?? null);
    if (pointerState.current.overMarkup !== !!markup) {
      pointerState.current.overMarkup = !!markup;
      applyCursor();
    }
    // The selected markup already has its card open; a tooltip on top would only repeat it.
    const tip = markup && !markup.selected ? markup : null;
    setHoverTip((old) => (tip ? (old?.id === tip.id ? old : { id: tip.id, text: tip.tooltip, screen: p }) : null));
  };

  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 && e.button !== 1) return;
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      // Capture is a nicety (drags that leave the canvas); carry on without it.
    }
    stopAnimation();
    const p = local(e);
    pointers.current.set(e.pointerId, p);
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      pinch.current = { dist: Math.max(1, Math.hypot(a[0] - b[0], a[1] - b[1])), mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] };
      drag.current = null;
      return;
    }
    drag.current = { id: e.pointerId, start: p, last: p, panning: e.button === 1 };
    if (e.button === 1) {
      e.preventDefault();
      setGrabbing(true);
    }
  };

  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const p = local(e);
    if (pointers.current.has(e.pointerId)) pointers.current.set(e.pointerId, p);
    if (pinch.current && pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      const dist = Math.max(1, Math.hypot(a[0] - b[0], a[1] - b[1]));
      const mid: Point = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      const [minZ, maxZ] = zoomLimits();
      panView(mid[0] - pinch.current.mid[0], mid[1] - pinch.current.mid[1]);
      applyView(zoomAbout(viewRef.current, mid, dist / pinch.current.dist, minZ, maxZ));
      pinch.current = { dist, mid };
      return;
    }
    const d = drag.current;
    if (d && d.id === e.pointerId) {
      if (!d.panning && Math.hypot(p[0] - d.start[0], p[1] - d.start[1]) > DRAG_THRESHOLD_PX) {
        d.panning = true;
        setGrabbing(true);
        clearMarkupHover();
      }
      if (d.panning) {
        panView(p[0] - d.last[0], p[1] - d.last[1]);
        d.last = p;
        reportCursor(screenToPt(viewRef.current, p));
        return;
      }
    }
    hover(p, e.altKey);
  };

  const onPointerUp = (e: ReactPointerEvent<HTMLDivElement>) => {
    pointers.current.delete(e.pointerId);
    if (pinch.current) {
      if (pointers.current.size < 2) pinch.current = null;
      drag.current = null;
      return;
    }
    const d = drag.current;
    drag.current = null;
    if (!d || d.id !== e.pointerId) return;
    if (d.panning) {
      setGrabbing(false);
      return;
    }
    handleClick(local(e), e);
  };

  const onPointerCancel = (e: ReactPointerEvent<HTMLDivElement>) => {
    pointers.current.delete(e.pointerId);
    pinch.current = null;
    drag.current = null;
    setGrabbing(false);
  };

  const onPointerLeave = () => {
    if (drag.current) return;
    const live = toolLive.current;
    live.cursor = null;
    live.snap = null;
    live.hover = null;
    refreshTool();
    reportCursor(null);
    clearMarkupHover();
  };

  const onDoubleClick = () => {
    if (latest.current.tool === "area" && toolLive.current.path.length >= 3) finishArea();
  };

  // ------------------------------------------------------------ chrome
  const onTool = (t: Tool) => {
    const s = useCanvasStore.getState();
    if (s.alignPick) s.setAlignPick(null);
    s.setTool(t);
  };
  const onFit = () => {
    const rev = latest.current.displayRev;
    if (rev) fitTo(pageBox(rev), true, 0, true);
  };
  const onZoom = (factor: number) => {
    fittedToSheet.current = false;
    const v = viewRef.current;
    const [minZ, maxZ] = zoomLimits();
    animateTo(zoomAbout(v, [v.widthPx / 2, v.heightPx / 2], factor, minZ, maxZ), 180);
  };
  const onActualSize = () => {
    const v = viewRef.current;
    if (v.zoom > 0) onZoom(PAPER_PX_PER_PT / v.zoom);
  };
  const onCalibrate = () => onTool("calibrate");
  const startRealign = () => {
    if (!overlay) return;
    useCanvasStore.getState().setAlignPick({
      baseSheetRevisionId: overlay.baseSheetRevisionId,
      otherSheetRevisionId: overlay.otherSheetRevisionId,
      basePoints: [],
      otherPoints: [],
      stage: "base",
    });
  };

  // Wheel and keys are attached natively: wheel must not be passive, keys are window-wide.
  const handlers = useRef({ wheel: (e: WheelEvent) => void e, key: (e: KeyboardEvent) => void e });
  handlers.current.wheel = (e: WheelEvent) => {
    e.preventDefault();
    stopAnimation();
    clearMarkupHover();
    fittedToSheet.current = false;
    let dy = e.deltaY;
    if (e.deltaMode === 1) dy *= 16;
    else if (e.deltaMode === 2) dy *= 400;
    // Trackpad pinches arrive as wheel events with ctrlKey set.
    const factor = Math.min(2, Math.max(0.5, Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.0015))));
    const [minZ, maxZ] = zoomLimits();
    applyView(zoomAbout(viewRef.current, local(e), factor, minZ, maxZ));
  };
  handlers.current.key = (e: KeyboardEvent) => {
    const t = e.target as HTMLElement | null;
    // Keys belong to whoever is being typed into, and to open menus and dialogs.
    if (t && (t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName))) return;
    if (e.defaultPrevented || t?.closest?.("[role='dialog'],[role='menu'],[role='listbox']")) return;
    const s = useCanvasStore.getState();
    if (e.key === "Escape") {
      if (cancelInProgress()) return;
      if (s.alignPick) s.setAlignPick(null);
      else if (s.liveMeasure) s.setLiveMeasure(null);
      else if (s.selection.findingId) s.selectFinding(null);
      else if (s.tool !== "pan") s.setTool("pan");
      return;
    }
    if (e.key === "Alt") {
      if (toolLive.current.snap) {
        toolLive.current.snap = null;
        refreshTool();
      }
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey || e.repeat) return;
    if (e.shiftKey) {
      // Shift+1 fits the sheet, Shift+0 goes to 100%, as in other design tools.
      if (!latest.current.displayRev) return;
      if (e.code === "Digit1") {
        e.preventDefault();
        onFit();
      } else if (e.code === "Digit0") {
        e.preventDefault();
        onActualSize();
      } else if (e.key === "+") {
        e.preventDefault();
        onZoom(1.5);
      }
      return;
    }
    const picked = toolForKey(e.key);
    if (picked) {
      if (picked !== "pan" && !latest.current.displayRev) return;
      e.preventDefault();
      onTool(picked);
    } else if (latest.current.displayRev && (e.key === "=" || e.key === "+")) {
      e.preventDefault();
      onZoom(1.5);
    } else if (latest.current.displayRev && e.key === "-") {
      e.preventDefault();
      onZoom(1 / 1.5);
    }
  };
  useEffect(() => {
    const el = inputRef.current;
    const onWheel = (e: WheelEvent) => handlers.current.wheel(e);
    const onKey = (e: KeyboardEvent) => handlers.current.key(e);
    el?.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("keydown", onKey);
    return () => {
      el?.removeEventListener("wheel", onWheel);
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  // ---------------------------------------------------------------- view
  const [canvasW, canvasH] = size;
  // The bottom row holds zoom (left), tools (centre) and the read-out (right). As the canvas narrows, the read-out
  // moves to the top right, then the zoom pill loses its plus and minus, then it steps up above the tool pill.
  const oneRow = canvasW >= ONE_ROW_FROM_PX;
  const wide = canvasW >= WIDE_FROM_PX;
  const readoutOnTop = !oneRow && !overlayActive;
  const readoutScaleOnly = canvasW > 0 && canvasW < 520;
  const zoomMini = canvasW > 0 && canvasW < 700;
  const upperRowBottom = 12 + 44 + 8;
  const zoomBottom = canvasW > 0 && canvasW < 520 ? upperRowBottom : 12;
  // The issue card keeps out of the rows the pills use.
  const readoutAbove = !oneRow && !readoutOnTop;
  const cardInsets = useMemo<CardInsets>(() => ({ top: 64, right: 12, bottom: readoutAbove ? upperRowBottom + 44 + 8 : CHROME_BAND_PX, left: 12 }), [readoutAbove, upperRowBottom]);
  // What the sheet chip must leave free on its right: the overlay card, or the read-out when it sits on top.
  const chipReserve = overlayActive ? 288 + 12 : readoutOnTop ? (readoutScaleOnly ? 96 : 262) + 8 : 0;

  const liveOnSheet = liveMeasure && transforms.has(liveMeasure.sheetRevisionId) ? liveMeasure : null;
  const liveLabels = liveOnSheet
    ? liveOnSheet.areaM2 !== undefined && liveOnSheet.areaM2 !== null && liveOnSheet.pointsPt.length >= 3
      ? { label: formatM2(liveOnSheet.areaM2), sublabel: null }
      : liveOnSheet.distanceMm !== null
        ? lengthLabels(liveOnSheet.distanceMm, liveOnSheet.dxMm, liveOnSheet.dyMm)
        : null
    : null;
  const popoverMeasure = popover ? keptById.get(popover.id) : undefined;
  const baseRevForAlign = alignPick ? findRevision(project, alignPick.baseSheetRevisionId) : null;
  const otherRevForAlign = alignPick ? findRevision(project, alignPick.otherSheetRevisionId) : null;
  const scaleWarning = displayRev?.warnings.find((w) => w.code === "scale_mismatch");
  const scaleWarningKey = scaleWarning && displayRev ? `${displayRev.id}:scale` : null;
  const noSheets = project.sheets.length === 0;
  // Pages still being read: shown in the middle of an empty canvas, so a
  // set that takes a minute to read never looks like a failed upload.
  const pending = project.unassigned_revisions.filter((r) => r.status === "waiting" || r.status === "reading").length;
  const busyUpload = useSession((s) => s.uploads.some((u) => u.stage !== "done" && u.stage !== "failed"));
  const toolDef = TOOL_DEFS.find((t) => t.tool === tool);
  const cardColour = cardMarkupId ? (markups.find((m) => m.id === cardMarkupId)?.colour ?? selectedFinding?.colour ?? PEOPLE_COLOUR) : PEOPLE_COLOUR;

  return (
    <div ref={containerRef} className="relative h-full min-h-0 w-full select-none overflow-hidden bg-canvas">
      <div ref={gridRef} className="dot-grid pointer-events-none absolute" style={{ inset: -DOT_GRID_PX }} />
      {/* The paper's shadow and edge; the renderer keeps it under the page. White in both themes. */}
      <div ref={paperRef} className="pointer-events-none absolute left-0 top-0 bg-white" style={{ display: "none", boxShadow: "0 0 0 1px var(--rule), var(--shadow-sheet)" }} />
      <canvas ref={bitmapRef} className="absolute left-0 top-0 block" />
      <div ref={konvaRef} className="pointer-events-none absolute inset-0" />
      <div
        ref={inputRef}
        className="absolute inset-0"
        style={{ touchAction: "none" }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerCancel}
        onPointerLeave={onPointerLeave}
        onDoubleClick={onDoubleClick}
        onContextMenu={(e) => {
          if (cancelInProgress()) e.preventDefault();
        }}
      />

      <AgentCursors
        key={projectId}
        project={project}
        transforms={transforms}
        getView={getView}
        subscribeView={subscribeView}
        onUnreachedChange={setNotYetReached}
        elsewhereBottomPx={zoomBottom + 44 + 8}
        onGoTo={(sheetRevisionId, bboxPt) => useCanvasStore.getState().focus(sheetRevisionId, bboxPt)}
      />

      {/* Sheet chip, top left (left out when the page shows the sheet's name itself) */}
      <div className={cx("pointer-events-none absolute left-3 top-3 flex", chrome === "external" && "hidden")} style={{ maxWidth: wide ? 416 : `calc(100% - ${24 + chipReserve}px)` }}>
        <SheetChip
          project={project}
          displayRev={displayRev}
          otherRev={otherRev}
          tints={overlayActive && overlay ? overlay.tints : null}
          aligning={!!alignPick}
          rendering={renderStatus.loading}
          onSelectRevision={(id) => useCanvasStore.getState().setActiveSheet(id)}
        />
      </div>

      {/* Hints, results and messages, top centre (under the sheet chip's row unless the canvas is wide) */}
      <div className="pointer-events-none absolute flex flex-col items-center gap-2" style={chrome === "external" ? { top: 12, left: 12, right: overlayActive ? 312 : 12 } : { top: wide ? 12 : 64, left: wide ? 440 : 12, right: wide ? 440 : overlayActive ? 312 : 12 }}>
        {alignPick ? (
          <Banner tone={alignError ? "error" : "info"} onClose={() => useCanvasStore.getState().setAlignPick(null)}>
            {aligning ? (
              <p>Lining up the sheets…</p>
            ) : alignPick.stage === "base" ? (
              <p>
                <strong className="font-semibold">Line up {revisionLabel(otherRevForAlign) || "the second sheet"} with {revisionLabel(baseRevForAlign) || "this sheet"}.</strong> Click point{" "}
                {alignPick.basePoints.length + 1} of 2 on {revisionLabel(baseRevForAlign) || "this sheet"}. Pick clear points such as grid intersections.
              </p>
            ) : (
              <p>
                <strong className="font-semibold">Now click the same two points on {revisionLabel(otherRevForAlign) || "the second sheet"}</strong> (point {alignPick.otherPoints.length + 1} of 2), in the
                same order.
              </p>
            )}
            {alignError ? <p className="mt-1">{alignError}</p> : null}
          </Banner>
        ) : null}
        {liveLabels ? (
          <MeasureCard
            label={liveLabels.label}
            sublabel={liveLabels.sublabel}
            canKeep={!!liveOnSheet && liveOnSheet.sheetRevisionId === displayRevId && hasScale}
            onKeep={keepMeasure}
            onClear={() => useCanvasStore.getState().setLiveMeasure(null)}
          />
        ) : !alignPick && toolDef && tool !== "pan" && displayRev ? (
          <ToolHint icon={toolDef.icon} name={toolDef.label}>
            {toolDef.hint}
          </ToolHint>
        ) : null}
        {(tool === "measure" || tool === "area") && displayRev && !hasScale ? (
          <Banner tone="warn">
            Measuring needs a scale, and {revisionLabel(displayRev)} has none yet.{" "}
            <button type="button" className="font-semibold underline underline-offset-2" onClick={onCalibrate}>
              Set the scale
            </button>
          </Banner>
        ) : null}
        {notice ? (
          <Banner tone="warn" onClose={() => setNotice(null)}>
            {notice}
          </Banner>
        ) : null}
        {flash ? <Banner>{flash}</Banner> : null}
        {renderStatus.error ? <Banner tone="error">{renderStatus.error}</Banner> : null}
        {displayRev && !displayVisible ? <Banner tone="warn">{revisionLabel(displayRev)} is hidden by the discipline or sheet toggles. Show it from the Layers panel.</Banner> : null}
        {displayRev && (displayRev.status === "waiting" || displayRev.status === "reading") ? (
          <Banner>Reading {revisionLabel(displayRev)}… Elements, snapping and issues appear when reading finishes.</Banner>
        ) : null}
        {displayRev && (displayRev.status === "failed" || displayRev.status === "unsupported") ? (
          <Banner tone="warn">
            This page could not be read{displayRev.status_reason ? `: ${displayRev.status_reason}` : "."} The drawing is shown, but its elements are not available.
          </Banner>
        ) : null}
        {scaleWarning && scaleWarningKey && !dismissed.includes(scaleWarningKey) ? (
          <Banner tone="warn" onClose={() => setDismissed((d) => [...d, scaleWarningKey])}>
            The scale may be wrong: {scaleWarning.message}
          </Banner>
        ) : null}
      </div>

      {overlayActive && overlay ? (
        <div className="pointer-events-none absolute right-3 top-3 flex max-w-[calc(100%-24px)] justify-end">
          <OverlayControls
            overlay={overlay}
            baseRev={displayRev}
            otherRev={otherRev}
            onOpacity={(i, value) => useCanvasStore.getState().setOverlayOpacity(i, value)}
            onRealign={startRealign}
            onClose={() => useCanvasStore.getState().setOverlay(null)}
          />
        </div>
      ) : null}

      {/* Floating pills: zoom (bottom left), tools (bottom centre), read-out (bottom right, or top right when the canvas is narrow) */}
      <div className="pointer-events-none absolute left-3" style={{ bottom: zoomBottom }}>
        <ZoomPill getView={getView} subscribeView={subscribeView} disabled={!displayRev} mini={zoomMini} onZoom={onZoom} onActual={onActualSize} onFit={onFit} />
      </div>
      <div className={cx("pointer-events-none absolute inset-x-0 bottom-3 flex justify-center", chrome === "external" && "hidden")}>
        <ToolPill tool={tool} onTool={onTool} snapEnabled={snapEnabled} onSnap={(on) => useCanvasStore.getState().setSnapEnabled(on)} hasSheet={!!displayRev} />
      </div>
      <div className="pointer-events-none absolute right-3" style={readoutOnTop ? { top: 12 } : { bottom: readoutAbove ? upperRowBottom : 12 }}>
        <ReadoutPill displayRev={displayRev} onCalibrate={onCalibrate} scaleOnly={readoutScaleOnly} tipSide={readoutOnTop ? "bottom" : "top"} />
      </div>

      {pinDraft ? <PinForm screen={pinDraft.screen} canvasSize={size} onSubmit={submitPin} onCancel={() => setPinDraft(null)} /> : null}
      {calibDraft ? <CalibrateForm screen={calibDraft.screen} canvasSize={size} parse={parseDistanceMm} onSubmit={submitCalibration} onCancel={() => setCalibDraft(null)} /> : null}
      {popover && popoverMeasure ? (
        <MeasurementPopover
          screen={popover.screen}
          canvasSize={size}
          label={popoverMeasure.kind === "area" ? formatM2(popoverMeasure.value) : lengthLabels(popoverMeasure.value, null, null).label}
          detail={`Kept by ${popoverMeasure.author_name}, ${new Date(popoverMeasure.created_at).toLocaleDateString("en-AU", { day: "numeric", month: "short" })}`}
          onDelete={() => deleteMeasurement(popoverMeasure.id)}
          onClose={() => setPopover(null)}
        />
      ) : null}

      {cardMarkupId && selectedFinding && issueCard ? (
        <IssueCardSlot key={selectedFinding.id} markupId={cardMarkupId} colour={cardColour} canvasSize={size} insets={cardInsets} getView={getView} subscribeView={subscribeView} getBounds={getBounds} onNeedRoom={makeRoomForCard}>
          {issueCard({ finding: selectedFinding, evidenceIndex: selection.evidenceIndex, close: closeCard })}
        </IssueCardSlot>
      ) : null}

      {hoverTip ? (
        <div
          role="tooltip"
          className="pointer-events-none absolute z-40 max-w-[320px] rounded-control bg-ink px-2.5 py-1.5 text-[11.5px] font-medium leading-snug text-surface shadow-float"
          style={{ left: Math.max(8, Math.min(hoverTip.screen[0] + 14, canvasW - 328)), top: Math.min(hoverTip.screen[1] + 18, Math.max(8, canvasH - 56)) }}
        >
          {hoverTip.text}
        </div>
      ) : null}

      {!displayRev && !activeId && (busyUpload || pending > 0) ? (
        <div className="absolute inset-0 flex items-center justify-center p-6">
          <div className="w-[min(380px,100%)] rounded-card border border-rule bg-surface p-4 shadow-float">
            <p className="text-[14px] font-semibold text-ink">Reading the drawing set</p>
            <p className="mt-1 text-[13px] leading-snug text-muted">
              Each sheet takes a few seconds; a scanned or flattened sheet takes longer, as the AI reads it in pieces. Sheets appear as they are read.
            </p>
            <div className="mt-3">
              {busyUpload ? (
                <UploadJobs />
              ) : (
                <p className="text-[13px] text-ink">
                  {pending} {pending === 1 ? "sheet" : "sheets"} still to read.
                </p>
              )}
            </div>
          </div>
        </div>
      ) : !displayRev ? (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center p-6 text-center text-[13.5px] text-muted">
          {activeId ? "Opening the sheet…" : noSheets ? "Upload a drawing set to start. Sheets appear here once they are read." : "Choose a sheet from the Sheets list."}
        </div>
      ) : null}
    </div>
  );
}
