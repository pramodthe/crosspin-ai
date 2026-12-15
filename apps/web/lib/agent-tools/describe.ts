/**
 * Action lines for the chat, one per tool call (R11.4).
 *
 * `describeToolCall` turns a tool name and its arguments into what the agent
 * did, written to follow the agent's name: the chat shows "Coordinator moved
 * the view to A-101". Server tools get a line naming what they look up.
 */

/** Look up a sheet label like "A-101 rev B" from a sheet revision id; null if unknown. */
export type SheetLabel = (sheetRevisionId: string) => string | null;

const SERVER_TOOL_TEXT: Record<string, [running: string, done: string]> = {
  query_elements: ["is searching the element index", "searched the element index"],
  get_schedule: ["is reading the schedule", "read the schedule"],
  get_sheet_text: ["is reading the sheet text", "read the sheet text"],
  measure: ["is measuring", "measured a distance"],
  compare_revisions: ["is comparing revisions", "compared the revisions"],
  find_linked: ["is following links between sheets", "followed links between sheets"],
  start_review: ["is starting the review", "started the review"],
  list_findings: ["is listing the issues", "listed the issues"],
  draft_notice: ["is drafting a notice", "drafted a notice"],
  run_cross_discipline: ["is asking the cross-discipline check to compare the revisions", "asked the cross-discipline check to compare the revisions"],
  compute_alignment: ["is aligning the sheets on the grid", "aligned the sheets on the grid"],
  search_knowledge: ["is searching the knowledge base", "searched the knowledge base"],
  explain_links: ["is following the links between elements", "followed the links between elements"],
};

function parse(args: string): Record<string, unknown> {
  try {
    const v = JSON.parse(args);
    return v && typeof v === "object" ? (v as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

function sheetName(id: unknown, sheetLabel: SheetLabel): string {
  return typeof id === "string" ? (sheetLabel(id) ?? "a sheet") : "the active sheet";
}

/**
 * Describe one tool call as the rest of a sentence that starts with the agent's name.
 *
 * Args:
 *     name: The tool name, e.g. "canvas_go_to".
 *     args: The accumulated JSON arguments (may be partial while streaming).
 *     ended: Whether the call has finished.
 *     sheetLabel: Finds a sheet label from a sheet revision id.
 *
 * Returns:
 *     A lower-case phrase without a full stop, e.g. "moved the view to A-101"
 *     (or "is moving the view to A-101" while it runs). An unknown tool is
 *     named by its tool name, e.g. "used export set".
 */
export function describeToolCall(name: string, args: string, ended: boolean, sheetLabel: SheetLabel): string {
  const a = parse(args);
  switch (name) {
    case "canvas_go_to": {
      const sheet = sheetName(a.sheetRevisionId, sheetLabel);
      const what = typeof a.label === "string" && a.label ? ` (${a.label})` : "";
      return `${ended ? "moved" : "is moving"} the view to ${sheet}${what}`;
    }
    case "canvas_highlight": {
      const n = Array.isArray(a.items) ? a.items.length : 0;
      const what = typeof a.label === "string" && a.label ? a.label : `${n} ${n === 1 ? "item" : "items"}`;
      return `${ended ? "highlighted" : "is highlighting"} ${what} on ${sheetName(a.sheetRevisionId, sheetLabel)}`;
    }
    case "canvas_clear_highlights":
      return "cleared its highlights";
    case "canvas_set_layers": {
      const layers = a.layers && typeof a.layers === "object" ? Object.entries(a.layers as Record<string, boolean>) : [];
      const on = layers.filter(([, v]) => v).map(([k]) => k);
      const off = layers.filter(([, v]) => !v).map(([k]) => k);
      const parts = [on.length ? `showed ${on.join(", ")}` : "", off.length ? `hid ${off.join(", ")}` : ""].filter(Boolean);
      return parts.length ? `changed the layers: ${parts.join("; ")}` : "changed the visible layers";
    }
    case "canvas_overlay": {
      const base = sheetName(a.baseSheetRevisionId, sheetLabel);
      const other = sheetName(a.otherSheetRevisionId, sheetLabel);
      const al = (a.alignment ?? {}) as { max_mismatch_mm?: number | null; method?: string };
      const mismatch = typeof al.max_mismatch_mm === "number" ? `, largest mismatch ${al.max_mismatch_mm.toFixed(1)} mm` : "";
      return `overlaid ${other} on ${base}${al.method ? ` by ${al.method.replace("_", " ")}` : ""}${mismatch}`;
    }
    case "canvas_show_measure": {
      const d = typeof a.distanceMm === "number" ? `${Math.round(a.distanceMm)} mm` : "a distance";
      return `measured ${d} on ${sheetName(a.sheetRevisionId, sheetLabel)}`;
    }
    case "notice_review":
      return "drafted a notice for your review";
    default: {
      const text = SERVER_TOOL_TEXT[name];
      if (text) return ended ? text[1] : text[0];
      return `used ${name.replace(/_/g, " ")}`;
    }
  }
}
