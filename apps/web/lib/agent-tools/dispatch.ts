/**
 * Browser tools: carry out the agent's canvas actions (docs/contract.md 4, B2).
 *
 * The server streams each browser tool call with fully resolved arguments and
 * does not wait for a result. When a call ends, `dispatchBrowserTool` checks
 * its arguments and calls canvas store actions only: it never fetches data
 * and never changes anything on the server. `notice_review` has no canvas
 * action; the chat shows the notice card for it.
 */
import { z } from "zod";
import type { BrowserToolName, NoticeOut } from "../api/types";
import { useCanvasStore, type CanvasState } from "../store/canvas-store";

/** The store actions the tools may call; injected in tests. */
export type BrowserToolActions = Pick<
  CanvasState,
  "focus" | "addHighlights" | "clearHighlights" | "setPdfLayer" | "setOverlayVisibility" | "setOverlay" | "setLiveMeasure"
> & { getActiveSheetRevisionId: () => string | null };

export const BROWSER_TOOLS: readonly BrowserToolName[] = [
  "canvas_go_to",
  "canvas_highlight",
  "canvas_clear_highlights",
  "canvas_set_layers",
  "canvas_overlay",
  "canvas_show_measure",
  "notice_review",
];

/** Colour of highlights when the agent names none (the coordinator's colour). */
export const DEFAULT_AGENT_COLOUR = "#7c3aed";
/** Tints for the base and the other sheet of an overlay. */
export const OVERLAY_TINTS: [string, string] = ["#2563eb", "#dc2626"];

const bbox = z.tuple([z.number(), z.number(), z.number(), z.number()]);
const point = z.tuple([z.number(), z.number()]);

const schemas = {
  canvas_go_to: z.object({ sheetRevisionId: z.string(), bboxPt: bbox.nullish(), label: z.string().nullish() }),
  canvas_highlight: z.object({
    sheetRevisionId: z.string(),
    items: z.array(z.object({ elementId: z.string().nullish(), bboxPt: bbox, label: z.string().nullish() })),
    colour: z.string().nullish(),
    label: z.string().nullish(),
  }),
  canvas_clear_highlights: z.object({}).passthrough(),
  canvas_set_layers: z.object({
    sheetRevisionId: z.string().nullish(),
    layers: z.record(z.boolean()).optional(),
    overlays: z
      .object({ pins: z.boolean(), highlights: z.boolean(), measurements: z.boolean(), changes: z.boolean() })
      .partial()
      .optional(),
  }),
  canvas_overlay: z.object({
    baseSheetRevisionId: z.string(),
    otherSheetRevisionId: z.string(),
    alignment: z
      .object({
        transform: z.tuple([z.number(), z.number(), z.number(), z.number(), z.number(), z.number()]),
        method: z.enum(["grid", "manual", "sheet_position"]),
        matched_labels: z.array(z.string()),
        max_mismatch_mm: z.number().nullable(),
        scale_factor: z.number(),
        warning: z.string().nullable(),
        needs_manual_points: z.boolean(),
      })
      .passthrough(),
  }),
  canvas_show_measure: z.object({
    sheetRevisionId: z.string(),
    pointsPt: z.tuple([point, point]),
    distanceMm: z.number(),
    dxMm: z.number(),
    dyMm: z.number(),
  }),
  notice_review: z.object({ notice: z.object({ id: z.string() }).passthrough() }),
} as const;

type Args<K extends keyof typeof schemas> = z.infer<(typeof schemas)[K]>;

export type DispatchResult =
  | { ok: true; tool: BrowserToolName; notice?: NoticeOut }
  | { ok: false; tool: string; reason: "unknown_tool" | "bad_arguments"; message: string };

/** Return true if `name` is a tool the browser carries out. */
export function isBrowserTool(name: string): name is BrowserToolName {
  return (BROWSER_TOOLS as readonly string[]).includes(name);
}

/** Return the real canvas store actions. */
export function storeActions(): BrowserToolActions {
  const s = useCanvasStore.getState();
  return {
    focus: s.focus,
    addHighlights: s.addHighlights,
    clearHighlights: s.clearHighlights,
    setPdfLayer: s.setPdfLayer,
    setOverlayVisibility: s.setOverlayVisibility,
    setOverlay: s.setOverlay,
    setLiveMeasure: s.setLiveMeasure,
    getActiveSheetRevisionId: () => useCanvasStore.getState().activeSheetRevisionId,
  };
}

function padBox(points: [number, number][], pad: number): [number, number, number, number] {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  return [Math.min(...xs) - pad, Math.min(...ys) - pad, Math.max(...xs) + pad, Math.max(...ys) + pad];
}

/**
 * Carry out one browser tool call on the canvas.
 *
 * Args:
 *     name: The tool name from `TOOL_CALL_START`, e.g. "canvas_go_to".
 *     rawArgs: The accumulated `TOOL_CALL_ARGS` deltas (a JSON object as text).
 *     toolCallId: The call's id; makes highlight ids unique per call.
 *     actions: The store actions to call; the real store when omitted.
 *
 * Returns:
 *     `ok: true` when the action ran (with the notice for `notice_review`);
 *     `ok: false` with the reason when the tool is unknown or its arguments
 *     do not match the contract. Nothing on the canvas changes in that case.
 */
export function dispatchBrowserTool(
  name: string,
  rawArgs: string,
  toolCallId: string,
  actions: BrowserToolActions = storeActions(),
): DispatchResult {
  if (!isBrowserTool(name)) {
    console.warn(`[agent-tools] ignored unknown browser tool "${name}"`);
    return { ok: false, tool: name, reason: "unknown_tool", message: `Unknown tool ${name}` };
  }
  let json: unknown;
  try {
    json = rawArgs.trim() ? JSON.parse(rawArgs) : {};
  } catch {
    console.warn(`[agent-tools] ${name}: arguments are not valid JSON`);
    return { ok: false, tool: name, reason: "bad_arguments", message: "Arguments are not valid JSON" };
  }
  const parsed = schemas[name].safeParse(json);
  if (!parsed.success) {
    console.warn(`[agent-tools] ${name}: arguments do not match the contract`, parsed.error.issues);
    return { ok: false, tool: name, reason: "bad_arguments", message: parsed.error.issues.map((i) => i.message).join("; ") };
  }

  switch (name) {
    case "canvas_go_to": {
      const a = parsed.data as Args<"canvas_go_to">;
      actions.focus(a.sheetRevisionId, a.bboxPt ?? null);
      return { ok: true, tool: name };
    }
    case "canvas_highlight": {
      const a = parsed.data as Args<"canvas_highlight">;
      const colour = a.colour ?? DEFAULT_AGENT_COLOUR;
      actions.addHighlights(
        a.items.map((item, i) => ({
          id: `agent-${toolCallId}-${i}`,
          sheetRevisionId: a.sheetRevisionId,
          bboxPt: item.bboxPt,
          label: item.label ?? a.label ?? null,
          colour,
          elementId: item.elementId ?? null,
          source: "agent" as const,
        })),
      );
      return { ok: true, tool: name };
    }
    case "canvas_clear_highlights":
      actions.clearHighlights("agent");
      return { ok: true, tool: name };
    case "canvas_set_layers": {
      const a = parsed.data as Args<"canvas_set_layers">;
      const sheet = a.sheetRevisionId ?? actions.getActiveSheetRevisionId();
      if (sheet && a.layers) {
        for (const [layer, visible] of Object.entries(a.layers)) actions.setPdfLayer(sheet, layer, visible);
      }
      if (a.overlays) {
        for (const [key, visible] of Object.entries(a.overlays)) {
          if (typeof visible === "boolean") actions.setOverlayVisibility(key as "pins" | "highlights" | "measurements" | "changes", visible);
        }
      }
      return { ok: true, tool: name };
    }
    case "canvas_overlay": {
      const a = parsed.data as Args<"canvas_overlay">;
      actions.setOverlay({
        baseSheetRevisionId: a.baseSheetRevisionId,
        otherSheetRevisionId: a.otherSheetRevisionId,
        alignment: a.alignment,
        opacity: [1, 0.7],
        tints: OVERLAY_TINTS,
      });
      return { ok: true, tool: name };
    }
    case "canvas_show_measure": {
      const a = parsed.data as Args<"canvas_show_measure">;
      // Bring the measured span into view first, then show the measurement.
      actions.focus(a.sheetRevisionId, padBox(a.pointsPt, 60));
      actions.setLiveMeasure({
        sheetRevisionId: a.sheetRevisionId,
        pointsPt: a.pointsPt,
        distanceMm: a.distanceMm,
        dxMm: a.dxMm,
        dyMm: a.dyMm,
      });
      return { ok: true, tool: name };
    }
    case "notice_review": {
      const a = parsed.data as Args<"notice_review">;
      return { ok: true, tool: name, notice: a.notice as unknown as NoticeOut };
    }
  }
}
