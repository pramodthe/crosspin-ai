/**
 * Canvas state (Zustand). Shared by the canvas, the panels, the chat sidebar
 * and the browser-side agent tools. Readable outside React via
 * `useCanvasStore.getState()`.
 *
 * Canvas space is the ACTIVE sheet's page, in PDF points (origin top-left,
 * y down). World millimetres are derived per point through the sheet's views
 * (lib/coords). In overlay, the base sheet is the active sheet and the other
 * sheet is drawn through `overlay.alignment.transform` (other pt -> base pt).
 */
import { create } from "zustand";
import type { AgentPresence, Alignment, BBox, CanvasContext, Discipline, Point } from "@/lib/api/types";

export type Tool = "pan" | "select" | "measure" | "area" | "pin" | "calibrate" | "align";

export interface Viewport {
  /** Page point at the centre of the canvas. */
  centerPt: Point;
  /** Screen CSS pixels per page point. */
  zoom: number;
}

export interface Highlight {
  id: string;
  sheetRevisionId: string;
  bboxPt: BBox;
  label: string | null;
  colour: string;
  elementId: string | null;
  source: "agent" | "finding" | "selection";
}

export interface ChangeHighlight {
  sheetRevisionId: string;
  bboxPt: BBox;
  label: string;
  kind: "added" | "removed" | "changed" | "moved";
}

export interface LiveMeasure {
  sheetRevisionId: string;
  pointsPt: Point[];
  distanceMm: number | null;
  dxMm: number | null;
  dyMm: number | null;
  areaM2?: number | null;
}

export interface OverlayState {
  baseSheetRevisionId: string;
  otherSheetRevisionId: string;
  alignment: Alignment;
  opacity: [number, number]; // base, other; 0..1
  tints: [string, string]; // e.g. ["#2563eb", "#dc2626"]
}

export interface AlignPick {
  baseSheetRevisionId: string;
  otherSheetRevisionId: string;
  basePoints: Point[]; // picked on the base sheet, page pt
  otherPoints: Point[]; // picked on the other sheet, page pt
  stage: "base" | "other";
}

export interface RecentEvent {
  kind: "upload" | "revision" | "finding_status" | "company_document";
  detail: string;
  at: string;
}

export interface CanvasState {
  projectId: string | null;
  activeSheetRevisionId: string | null;
  viewport: Viewport;
  /** Set by anyone who wants the view moved; the canvas consumes it (fit bbox, or whole sheet when null). */
  pendingFocus: { sheetRevisionId: string; bboxPt: BBox | null; nonce: number } | null;
  /** Set by the canvas after each render. */
  visibleRegionPt: BBox | null;
  canvasSizePx: [number, number];
  cursorPt: Point | null;
  cursorMm: Point | null;

  overlay: OverlayState | null;
  alignPick: AlignPick | null;

  /** PDF layer visibility per sheet revision: layer name -> visible. Missing = visible. */
  pdfLayerVisibility: Record<string, Record<string, boolean>>;
  overlayVisibility: { pins: boolean; highlights: boolean; measurements: boolean; changes: boolean };
  hiddenDisciplines: Discipline[];
  hiddenSheetRevisionIds: string[];

  tool: Tool;
  snapEnabled: boolean;

  selection: { elementIds: string[]; elements: { id: string; type: string; tag: string | null }[]; findingId: string | null; evidenceIndex: number };
  highlights: Highlight[];
  changeHighlights: ChangeHighlight[];
  liveMeasure: LiveMeasure | null;
  agentPresence: AgentPresence[];
  recentEvents: RecentEvent[];
  showLowConfidence: boolean;

  // actions
  setProject: (projectId: string) => void;
  setActiveSheet: (sheetRevisionId: string | null) => void;
  /** Move the view: switches sheet if needed, then the canvas fits `bboxPt` (or the whole sheet). */
  focus: (sheetRevisionId: string, bboxPt?: BBox | null) => void;
  consumeFocus: () => void;
  setViewport: (viewport: Viewport) => void;
  setVisibleRegion: (bbox: BBox | null, sizePx: [number, number]) => void;
  setCursor: (pt: Point | null, mm: Point | null) => void;
  setTool: (tool: Tool) => void;
  setSnapEnabled: (on: boolean) => void;
  setOverlay: (overlay: OverlayState | null) => void;
  setOverlayOpacity: (index: 0 | 1, value: number) => void;
  setAlignPick: (pick: AlignPick | null) => void;
  setPdfLayer: (sheetRevisionId: string, layer: string, visible: boolean) => void;
  setOverlayVisibility: (key: keyof CanvasState["overlayVisibility"], visible: boolean) => void;
  toggleDiscipline: (discipline: Discipline) => void;
  toggleSheetRevision: (sheetRevisionId: string) => void;
  select: (elements: { id: string; type: string; tag: string | null }[]) => void;
  selectFinding: (findingId: string | null, evidenceIndex?: number) => void;
  addHighlights: (highlights: Highlight[]) => void;
  clearHighlights: (source?: Highlight["source"]) => void;
  setChangeHighlights: (changes: ChangeHighlight[]) => void;
  setLiveMeasure: (measure: LiveMeasure | null) => void;
  upsertPresence: (presence: AgentPresence) => void;
  clearPresence: () => void;
  pushEvent: (event: Omit<RecentEvent, "at">) => void;
  setShowLowConfidence: (on: boolean) => void;
}

let focusNonce = 0;

export const useCanvasStore = create<CanvasState>((set) => ({
  projectId: null,
  activeSheetRevisionId: null,
  viewport: { centerPt: [0, 0], zoom: 0.5 },
  pendingFocus: null,
  visibleRegionPt: null,
  canvasSizePx: [0, 0],
  cursorPt: null,
  cursorMm: null,
  overlay: null,
  alignPick: null,
  pdfLayerVisibility: {},
  overlayVisibility: { pins: true, highlights: true, measurements: true, changes: true },
  hiddenDisciplines: [],
  hiddenSheetRevisionIds: [],
  tool: "pan",
  snapEnabled: true,
  selection: { elementIds: [], elements: [], findingId: null, evidenceIndex: 0 },
  highlights: [],
  changeHighlights: [],
  liveMeasure: null,
  agentPresence: [],
  recentEvents: [],
  showLowConfidence: false,

  setProject: (projectId) => set({ projectId }),
  setActiveSheet: (sheetRevisionId) =>
    set((s) => ({
      activeSheetRevisionId: sheetRevisionId,
      selection: { ...s.selection, elementIds: [], elements: [] },
      liveMeasure: null,
      // leaving the base sheet ends an overlay
      overlay: s.overlay && s.overlay.baseSheetRevisionId === sheetRevisionId ? s.overlay : null,
    })),
  focus: (sheetRevisionId, bboxPt = null) =>
    set((s) => ({
      activeSheetRevisionId:
        s.overlay && (s.overlay.baseSheetRevisionId === sheetRevisionId || s.overlay.otherSheetRevisionId === sheetRevisionId)
          ? s.activeSheetRevisionId
          : sheetRevisionId,
      overlay:
        s.overlay && (s.overlay.baseSheetRevisionId === sheetRevisionId || s.overlay.otherSheetRevisionId === sheetRevisionId)
          ? s.overlay
          : null,
      pendingFocus: { sheetRevisionId, bboxPt, nonce: ++focusNonce },
    })),
  consumeFocus: () => set({ pendingFocus: null }),
  setViewport: (viewport) => set({ viewport }),
  setVisibleRegion: (bbox, sizePx) => set({ visibleRegionPt: bbox, canvasSizePx: sizePx }),
  setCursor: (pt, mm) => set({ cursorPt: pt, cursorMm: mm }),
  setTool: (tool) => set({ tool, liveMeasure: null }),
  setSnapEnabled: (on) => set({ snapEnabled: on }),
  setOverlay: (overlay) =>
    set((s) => ({ overlay, alignPick: null, activeSheetRevisionId: overlay ? overlay.baseSheetRevisionId : s.activeSheetRevisionId })),
  setOverlayOpacity: (index, value) =>
    set((s) => {
      if (!s.overlay) return {};
      const opacity: [number, number] = [...s.overlay.opacity];
      opacity[index] = value;
      return { overlay: { ...s.overlay, opacity } };
    }),
  setAlignPick: (alignPick) => set({ alignPick, tool: alignPick ? "align" : "pan" }),
  setPdfLayer: (sheetRevisionId, layer, visible) =>
    set((s) => ({
      pdfLayerVisibility: {
        ...s.pdfLayerVisibility,
        [sheetRevisionId]: { ...(s.pdfLayerVisibility[sheetRevisionId] ?? {}), [layer]: visible },
      },
    })),
  setOverlayVisibility: (key, visible) => set((s) => ({ overlayVisibility: { ...s.overlayVisibility, [key]: visible } })),
  toggleDiscipline: (discipline) =>
    set((s) => ({
      hiddenDisciplines: s.hiddenDisciplines.includes(discipline)
        ? s.hiddenDisciplines.filter((d) => d !== discipline)
        : [...s.hiddenDisciplines, discipline],
    })),
  toggleSheetRevision: (id) =>
    set((s) => ({
      hiddenSheetRevisionIds: s.hiddenSheetRevisionIds.includes(id)
        ? s.hiddenSheetRevisionIds.filter((x) => x !== id)
        : [...s.hiddenSheetRevisionIds, id],
    })),
  select: (elements) => set((s) => ({ selection: { ...s.selection, elementIds: elements.map((e) => e.id), elements } })),
  selectFinding: (findingId, evidenceIndex = 0) => set((s) => ({ selection: { ...s.selection, findingId, evidenceIndex } })),
  addHighlights: (highlights) => set((s) => ({ highlights: [...s.highlights.filter((h) => !highlights.some((n) => n.id === h.id)), ...highlights] })),
  clearHighlights: (source) => set((s) => ({ highlights: source ? s.highlights.filter((h) => h.source !== source) : [] })),
  setChangeHighlights: (changeHighlights) => set({ changeHighlights }),
  setLiveMeasure: (liveMeasure) => set({ liveMeasure }),
  upsertPresence: (p) =>
    set((s) => ({
      agentPresence: p.status === "done" ? s.agentPresence.filter((x) => x.agentId !== p.agentId) : [...s.agentPresence.filter((x) => x.agentId !== p.agentId), p],
    })),
  clearPresence: () => set({ agentPresence: [] }),
  pushEvent: (event) => set((s) => ({ recentEvents: [...s.recentEvents.slice(-9), { ...event, at: new Date().toISOString() }] })),
  setShowLowConfidence: (on) => set({ showLowConfidence: on }),
}));

/** Build the trimmed canvas state sent to the agent with every message (R12.1). */
export function buildCanvasContext(activeSheetNumber: string | null, layerNames: string[]): CanvasContext {
  const s = useCanvasStore.getState();
  const vis = (s.activeSheetRevisionId && s.pdfLayerVisibility[s.activeSheetRevisionId]) || {};
  return {
    projectId: s.projectId ?? "",
    activeSheetRevisionId: s.activeSheetRevisionId,
    activeSheetNumber,
    visibleRegionPt: s.visibleRegionPt,
    selection: { elementIds: s.selection.elementIds, elements: s.selection.elements, findingId: s.selection.findingId },
    visibleLayers: layerNames.filter((n) => vis[n] !== false),
    hiddenLayers: layerNames.filter((n) => vis[n] === false),
    overlay: s.overlay ? { baseSheetRevisionId: s.overlay.baseSheetRevisionId, otherSheetRevisionId: s.overlay.otherSheetRevisionId } : null,
    recentEvents: s.recentEvents,
  };
}
