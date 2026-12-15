import { describe, expect, it, vi } from "vitest";
import { dispatchBrowserTool, type BrowserToolActions } from "../../lib/agent-tools/dispatch";
import { describeToolCall } from "../../lib/agent-tools/describe";
import { applyEventEffects, changesToHighlights, type EffectDeps } from "../../lib/agui/effects";
import { chatReducer, initialChatState } from "../../lib/agui/chat-state";
import { useCanvasStore } from "../../lib/store/canvas-store";
import type { AgUiEvent, Alignment, RevisionChanges } from "../../lib/api/types";

function mockActions(active: string | null = "rev-active"): BrowserToolActions {
  return {
    focus: vi.fn(),
    addHighlights: vi.fn(),
    clearHighlights: vi.fn(),
    setPdfLayer: vi.fn(),
    setOverlayVisibility: vi.fn(),
    setOverlay: vi.fn(),
    setLiveMeasure: vi.fn(),
    getActiveSheetRevisionId: () => active,
  };
}

const alignment: Alignment = {
  transform: [1, 0, 0, 1, 0, 0],
  method: "grid",
  matched_labels: ["A1", "A2", "B1"],
  max_mismatch_mm: 1.2,
  scale_factor: 1,
  warning: null,
  needs_manual_points: false,
};

describe("dispatchBrowserTool", () => {
  it("canvas_go_to focuses the sheet and box", () => {
    const a = mockActions();
    const r = dispatchBrowserTool("canvas_go_to", JSON.stringify({ sheetRevisionId: "rev1", bboxPt: [1, 2, 3, 4] }), "c1", a);
    expect(r.ok).toBe(true);
    expect(a.focus).toHaveBeenCalledWith("rev1", [1, 2, 3, 4]);
  });

  it("canvas_go_to without a box fits the whole sheet", () => {
    const a = mockActions();
    dispatchBrowserTool("canvas_go_to", JSON.stringify({ sheetRevisionId: "rev1" }), "c1", a);
    expect(a.focus).toHaveBeenCalledWith("rev1", null);
  });

  it("canvas_highlight adds agent highlights with unique ids and the given colour", () => {
    const a = mockActions();
    dispatchBrowserTool(
      "canvas_highlight",
      JSON.stringify({ sheetRevisionId: "rev1", colour: "#2563eb", items: [{ elementId: "e1", bboxPt: [0, 0, 10, 10], label: "W3" }, { bboxPt: [5, 5, 6, 6] }] }),
      "c7",
      a,
    );
    expect(a.addHighlights).toHaveBeenCalledWith([
      { id: "agent-c7-0", sheetRevisionId: "rev1", bboxPt: [0, 0, 10, 10], label: "W3", colour: "#2563eb", elementId: "e1", source: "agent" },
      { id: "agent-c7-1", sheetRevisionId: "rev1", bboxPt: [5, 5, 6, 6], label: null, colour: "#2563eb", elementId: null, source: "agent" },
    ]);
  });

  it("canvas_clear_highlights clears only the agent's highlights", () => {
    const a = mockActions();
    dispatchBrowserTool("canvas_clear_highlights", "{}", "c1", a);
    expect(a.clearHighlights).toHaveBeenCalledWith("agent");
  });

  it("canvas_set_layers sets PDF layers on the active sheet and overlay toggles", () => {
    const a = mockActions("rev-active");
    dispatchBrowserTool("canvas_set_layers", JSON.stringify({ layers: { "A-DIMS": false, "A-GRID": true }, overlays: { pins: false } }), "c1", a);
    expect(a.setPdfLayer).toHaveBeenCalledWith("rev-active", "A-DIMS", false);
    expect(a.setPdfLayer).toHaveBeenCalledWith("rev-active", "A-GRID", true);
    expect(a.setOverlayVisibility).toHaveBeenCalledWith("pins", false);
  });

  it("canvas_overlay sets the overlay with default opacity and tints", () => {
    const a = mockActions();
    dispatchBrowserTool("canvas_overlay", JSON.stringify({ baseSheetRevisionId: "a101", otherSheetRevisionId: "s101", alignment }), "c1", a);
    expect(a.setOverlay).toHaveBeenCalledWith({
      baseSheetRevisionId: "a101",
      otherSheetRevisionId: "s101",
      alignment,
      opacity: [1, 0.7],
      tints: ["#2563eb", "#dc2626"],
    });
  });

  it("canvas_show_measure focuses the span and shows the measurement", () => {
    const a = mockActions();
    dispatchBrowserTool("canvas_show_measure", JSON.stringify({ sheetRevisionId: "rev1", pointsPt: [[100, 100], [200, 100]], distanceMm: 1800, dxMm: 1800, dyMm: 0 }), "c1", a);
    expect(a.focus).toHaveBeenCalledWith("rev1", [40, 40, 260, 160]);
    expect(a.setLiveMeasure).toHaveBeenCalledWith({ sheetRevisionId: "rev1", pointsPt: [[100, 100], [200, 100]], distanceMm: 1800, dxMm: 1800, dyMm: 0 });
  });

  it("notice_review returns the notice and touches no canvas action", () => {
    const a = mockActions();
    const r = dispatchBrowserTool("notice_review", JSON.stringify({ notice: { id: "n1", subject: "s", body: "b" } }), "c1", a);
    expect(r).toMatchObject({ ok: true, notice: { id: "n1" } });
    expect(a.focus).not.toHaveBeenCalled();
  });

  it("ignores unknown tools and bad arguments with a warning", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const a = mockActions();
    expect(dispatchBrowserTool("canvas_delete_sheet", "{}", "c1", a)).toMatchObject({ ok: false, reason: "unknown_tool" });
    expect(dispatchBrowserTool("canvas_go_to", "{not json", "c1", a)).toMatchObject({ ok: false, reason: "bad_arguments" });
    expect(dispatchBrowserTool("canvas_go_to", JSON.stringify({ bboxPt: [1, 2, 3, 4] }), "c1", a)).toMatchObject({ ok: false, reason: "bad_arguments" });
    expect(a.focus).not.toHaveBeenCalled();
    expect(warn).toHaveBeenCalledTimes(3);
    warn.mockRestore();
  });

  it("calls the real canvas store when no actions are injected", () => {
    useCanvasStore.setState({ activeSheetRevisionId: null, highlights: [] });
    dispatchBrowserTool("canvas_go_to", JSON.stringify({ sheetRevisionId: "rev-real", bboxPt: [0, 0, 1, 1] }), "c1");
    expect(useCanvasStore.getState().activeSheetRevisionId).toBe("rev-real");
    expect(useCanvasStore.getState().pendingFocus).toMatchObject({ sheetRevisionId: "rev-real", bboxPt: [0, 0, 1, 1] });
  });
});

describe("applyEventEffects", () => {
  function deps(): EffectDeps {
    return {
      tools: mockActions(),
      upsertPresence: vi.fn(),
      clearPresence: vi.fn(),
      setChangeHighlights: vi.fn(),
      upsertFinding: vi.fn(),
      mergeChanges: vi.fn(),
      invalidate: vi.fn(),
    };
  }

  function play(events: AgUiEvent[], d: EffectDeps) {
    let state = initialChatState("t");
    for (const event of events) {
      state = chatReducer(state, { type: "event", event });
      applyEventEffects(event, state, d);
    }
  }

  it("runs a browser tool once, on TOOL_CALL_END, with the accumulated args", () => {
    const d = deps();
    play(
      [
        { type: "TOOL_CALL_START", toolCallId: "c1", toolCallName: "canvas_go_to" },
        { type: "TOOL_CALL_ARGS", toolCallId: "c1", delta: '{"sheetRevisionId":' },
        { type: "TOOL_CALL_ARGS", toolCallId: "c1", delta: '"rev-a101"}' },
      ],
      d,
    );
    // Nothing happens while the args stream in.
    expect(d.tools.focus).not.toHaveBeenCalled();
    const d2 = deps();
    play(
      [
        { type: "TOOL_CALL_START", toolCallId: "c1", toolCallName: "canvas_go_to" },
        { type: "TOOL_CALL_ARGS", toolCallId: "c1", delta: '{"sheetRevisionId":' },
        { type: "TOOL_CALL_ARGS", toolCallId: "c1", delta: '"rev-a101"}' },
        { type: "TOOL_CALL_END", toolCallId: "c1" },
      ],
      d2,
    );
    expect(d2.tools.focus).toHaveBeenCalledTimes(1);
    expect(d2.tools.focus).toHaveBeenCalledWith("rev-a101", null);
  });

  it("does not run server tools on the canvas", () => {
    const d = deps();
    play(
      [
        { type: "TOOL_CALL_START", toolCallId: "c2", toolCallName: "start_review" },
        { type: "TOOL_CALL_ARGS", toolCallId: "c2", delta: "{}" },
        { type: "TOOL_CALL_END", toolCallId: "c2" },
      ],
      d,
    );
    expect(d.tools.focus).not.toHaveBeenCalled();
  });

  it("puts findings into the cache, presence on the canvas, and clears presence at the end", () => {
    const d = deps();
    const presence = { agentId: "architecture", agentName: "Architecture", colour: "#2563eb", sheetRevisionId: "r", bboxPt: null, status: "Checking tags" };
    play(
      [
        { type: "CUSTOM", name: "finding.created", value: { id: "f1" } },
        { type: "CUSTOM", name: "agent.presence", value: presence },
        { type: "RUN_FINISHED", threadId: "t", runId: "r" },
      ],
      d,
    );
    expect(d.upsertFinding).toHaveBeenCalledWith({ id: "f1" });
    expect(d.upsertPresence).toHaveBeenCalledWith(presence);
    expect(d.clearPresence).toHaveBeenCalled();
    expect(d.invalidate).toHaveBeenCalledWith("findings");
  });

  it("turns changes.detected into change highlights and remembers them", () => {
    const d = deps();
    const changes: RevisionChanges[] = [
      {
        sheet_id: "s1",
        sheet_number: "A-101",
        old_revision_id: "old",
        new_revision_id: "new",
        old_revision: "A",
        new_revision: "B",
        element_changes: [
          { kind: "changed", element_type: "dimension", tag: "W3", new_element_id: "e2", old_element_id: "e1", changed_attributes: { value_mm: [1200, 1800] }, bbox_pt: [1, 1, 2, 2], description: "W3 width 1200 -> 1800", related_tag: "W3" },
          { kind: "removed", element_type: "tag", tag: "D9", new_element_id: null, old_element_id: "e3", changed_attributes: {}, bbox_pt: [3, 3, 4, 4], description: "", related_tag: null },
        ],
        regions: [{ kind: "added", bbox_pt: [5, 5, 6, 6], near_element_id: null, near_tag: "W3" }],
      },
    ];
    play([{ type: "CUSTOM", name: "changes.detected", value: changes }], d);
    expect(d.mergeChanges).toHaveBeenCalledWith(changes);
    expect(d.setChangeHighlights).toHaveBeenCalledWith(changesToHighlights(changes));
    expect(changesToHighlights(changes)).toEqual([
      { sheetRevisionId: "new", bboxPt: [1, 1, 2, 2], label: "W3 width 1200 -> 1800", kind: "changed" },
      { sheetRevisionId: "old", bboxPt: [3, 3, 4, 4], label: "D9 removed", kind: "removed" },
      { sheetRevisionId: "new", bboxPt: [5, 5, 6, 6], label: "Line work added near W3", kind: "added" },
    ]);
  });
});

describe("describeToolCall", () => {
  const label = (id: string) => ({ a101: "A-101", a501: "A-501 rev B" })[id] ?? null;

  it("writes canvas actions to follow the agent's name", () => {
    // The chat shows "Coordinator moved the view to A-101".
    expect(describeToolCall("canvas_go_to", '{"sheetRevisionId":"a101"}', true, label)).toBe("moved the view to A-101");
    expect(describeToolCall("canvas_go_to", '{"sheetRevisionId":"a101","label":"W3"}', false, label)).toBe("is moving the view to A-101 (W3)");
    expect(describeToolCall("canvas_highlight", '{"sheetRevisionId":"a501","items":[{},{}]}', true, label)).toBe("highlighted 2 items on A-501 rev B");
    expect(describeToolCall("canvas_set_layers", '{"layers":{"A-DIMS":false}}', true, label)).toBe("changed the layers: hid A-DIMS");
    expect(describeToolCall("notice_review", "{}", true, label)).toBe("drafted a notice for your review");
  });

  it("names server tools and survives partial JSON", () => {
    expect(describeToolCall("start_review", "", false, label)).toBe("is starting the review");
    expect(describeToolCall("start_review", "{}", true, label)).toBe("started the review");
    expect(describeToolCall("canvas_go_to", '{"sheetRev', false, label)).toBe("is moving the view to the active sheet");
    expect(describeToolCall("some_new_tool", "{}", true, label)).toBe("used some new tool");
  });
});
