import { describe, expect, it } from "vitest";
import type { ElementOut, FindingOut, MeasurementOut, SheetRevisionOut } from "../../lib/api/types";
import type { Affine } from "../../lib/coords";
import type { ChangeHighlight, Highlight } from "../../lib/store/canvas-store";
import {
  buildChanges,
  buildHighlights,
  buildMarkups,
  buildMeasurements,
  distanceToPolyline,
  formatScale,
  markupTooltip,
  parseDistanceMm,
  pickElement,
  revisionLayers,
  waitsForCursor,
  type SheetTransforms,
} from "../../components/canvas/scene-items";

const I: Affine = [1, 0, 0, 1, 0, 0];

function el(id: string, type: string, bbox: [number, number, number, number], tag: string | null = null): ElementOut {
  return {
    id,
    sheet_revision_id: "s1",
    view_id: null,
    type,
    tag,
    tag_kind: null,
    text: null,
    bbox_pt: bbox,
    bbox_mm: null,
    position_mm: null,
    attributes: {},
    layer: null,
    confidence: 1,
    source: "reader",
  };
}

function finding(partial: Partial<FindingOut>): FindingOut {
  return {
    id: "f1",
    project_id: "p",
    run_id: null,
    author_kind: "agent",
    author_id: "architecture",
    author_name: "Architecture agent",
    colour: "#0891b2",
    rule_id: null,
    rule_key: null,
    rule_text: null,
    kind: "rule",
    title: "W2 width differs",
    body: "",
    evidence: [{ sheet_revision_id: "s1", bbox_pt: [100, 100, 120, 110], bbox_mm: null, element_id: null, quote: null, label: "W2" }],
    severity: "warning",
    confidence: 0.9,
    low_confidence: false,
    status: "open",
    status_by: null,
    status_at: null,
    model_served: null,
    number: 12,
    recommendation: null,
    assignee: null,
    feedback: null,
    source_document_id: null,
    source_document_name: null,
    source_page: null,
    source_quote: null,
    notice_id: null,
    notice_status: null,
    comment_count: 0,
    created_at: "",
    updated_at: "",
    ...partial,
  };
}

describe("element picking", () => {
  const elements = [
    el("sched", "schedule", [0, 0, 500, 300]),
    el("row", "schedule_row", [0, 40, 500, 60], "W3"),
    el("note", "note", [90, 90, 200, 200]),
    el("tag", "tag", [100, 100, 130, 115], "W2"),
    el("chg", "change_region", [0, 0, 1000, 1000]),
  ];

  it("prefers tags and rows, then the smallest box", () => {
    expect(pickElement(elements, [110, 105], 0)?.id).toBe("tag");
    expect(pickElement(elements, [250, 50], 0)?.id).toBe("row");
    expect(pickElement(elements, [150, 180], 0)?.id).toBe("note");
    expect(pickElement(elements, [400, 250], 0)?.id).toBe("sched");
  });

  it("never picks change regions and returns null on empty space", () => {
    expect(pickElement(elements, [800, 800], 0)).toBeNull();
    expect(pickElement(undefined, [0, 0], 0)).toBeNull();
  });

  it("allows a little slack", () => {
    expect(pickElement(elements, [132, 105], 0)?.id).toBe("note");
    expect(pickElement(elements, [132, 105], 3)?.id).toBe("tag");
  });
});

describe("issue markups", () => {
  const onSheet: SheetTransforms = new Map([["s1", I]]);
  const opts = { showMarkups: true, showLowConfidence: false, selectedFindingId: null, selectedIndex: 0 };
  const ev = (sheet: string, bbox: [number, number, number, number]) => ({ sheet_revision_id: sheet, bbox_pt: bbox, bbox_mm: null, element_id: null, quote: null, label: null });

  it("draws one markup per evidence item on the shown sheet, in the author's colour", () => {
    const f = finding({ evidence: [ev("s1", [100, 100, 120, 110]), ev("other", [0, 0, 1, 1]), ev("s1", [300, 300, 310, 320])] });
    const markups = buildMarkups([f], onSheet, opts);
    expect(markups.map((m) => m.evidenceIndex)).toEqual([0, 2]);
    expect(markups[0].id).toBe("f1:0");
    expect(markups[0].bbox).toEqual([100, 100, 120, 110]);
    expect(markups[0].colour).toBe("#0891b2");
    expect(markups[0].number).toBe(12);
    expect(markups[0].selected).toBe(false);
  });

  it("carries the agent's glyph and a tooltip naming the issue, the author and the title", () => {
    const [m] = buildMarkups([finding({})], onSheet, opts);
    expect(m.glyph?.d).toBeTruthy();
    expect(m.initials).toBeNull();
    expect(m.tooltip).toBe("Issue 12 · Architecture agent · W2 width differs");
    expect(markupTooltip({ number: null, author_name: "Sam Drafter", title: "Check the sill" })).toBe("Sam Drafter · Check the sill");
  });

  it("uses a cloud for compact boxes and a rounded rectangle for long or flat ones", () => {
    const shapes = buildMarkups(
      [finding({ evidence: [ev("s1", [100, 100, 130, 114]), ev("s1", [100, 200, 420, 212]), ev("s1", [0, 0, 900, 500])] })],
      onSheet,
      opts,
    ).map((m) => m.shape);
    expect(shapes).toEqual(["cloud", "rect", "rect"]);
  });

  it("gives a person's issue a drop pin in the people colour with their initials", () => {
    const [m] = buildMarkups([finding({ author_kind: "user", author_id: "visitor-1", author_name: "Sam Drafter", colour: "#123456" })], onSheet, opts);
    expect(m.shape).toBe("pin");
    expect(m.colour).toBe("#f59e0b");
    expect(m.initials).toBe("SD");
    expect(m.glyph).toBeNull();
  });

  it("hides low-confidence and dismissed issues unless selected", () => {
    const low = finding({ id: "low", low_confidence: true });
    const gone = finding({ id: "gone", status: "dismissed" });
    expect(buildMarkups([low, gone], onSheet, opts)).toHaveLength(0);
    const shown = buildMarkups([low], onSheet, { ...opts, showLowConfidence: true });
    expect(shown).toHaveLength(1);
    expect(shown[0].lowConfidence).toBe(true);
    const sel = buildMarkups([gone], onSheet, { ...opts, selectedFindingId: "gone" });
    expect(sel).toHaveLength(1);
    expect(sel[0].selected).toBe(true);
    expect(sel[0].status).toBe("dismissed");
  });

  it("keeps resolved issues, marked as resolved", () => {
    expect(buildMarkups([finding({ status: "resolved" })], onSheet, opts)[0].status).toBe("resolved");
  });

  it("draws only the selected issue while the markup overlay is off", () => {
    const off = { ...opts, showMarkups: false };
    expect(buildMarkups([finding({ id: "a" }), finding({ id: "b" })], onSheet, off)).toHaveLength(0);
    const sel = buildMarkups([finding({ id: "a" }), finding({ id: "b" })], onSheet, { ...off, selectedFindingId: "b" });
    expect(sel.map((m) => m.findingId)).toEqual(["b"]);
  });

  it("holds back an issue until its author's cursor has reached it, unless it is selected", () => {
    const f = finding({ evidence: [ev("s1", [100, 100, 120, 110]), ev("s1", [300, 300, 310, 320])] });
    const waiting = new Set(["architecture|s1|100,100,120,110"]);
    expect(buildMarkups([f], onSheet, { ...opts, notYetReached: waiting })).toHaveLength(0);
    expect(buildMarkups([f], onSheet, { ...opts, notYetReached: waiting, selectedFindingId: "f1" })).toHaveLength(2);
    // another agent pointing at the same box does not hold it back
    expect(buildMarkups([f], onSheet, { ...opts, notYetReached: new Set(["company-assistant|s1|100,100,120,110"]) })).toHaveLength(2);
    expect(buildMarkups([f], onSheet, { ...opts, notYetReached: new Set() })).toHaveLength(2);
    // an issue that was on the sheet before never waits again (the review is run a second time)
    expect(buildMarkups([f], onSheet, { ...opts, notYetReached: waiting, alreadyKnown: new Set(["f1"]) })).toHaveLength(2);
    expect(waitsForCursor(f, { notYetReached: waiting })).toBe(true);
    expect(waitsForCursor(f, { notYetReached: waiting, alreadyKnown: new Set(["f1"]) })).toBe(false);
    expect(waitsForCursor(finding({ evidence: [] }), { notYetReached: waiting })).toBe(false);
  });

  it("marks only the current evidence item of the selected issue as selected", () => {
    const f = finding({ evidence: [ev("s1", [0, 0, 10, 10]), ev("s1", [20, 0, 30, 10])] });
    const markups = buildMarkups([f], onSheet, { ...opts, selectedFindingId: "f1", selectedIndex: 1 });
    expect(markups.map((m) => m.selected)).toEqual([false, true]);
  });

  it("maps the overlay sheet's evidence through the alignment", () => {
    const t: SheetTransforms = new Map([["s2", [1, 0, 0, 1, 50, -20] as Affine]]);
    const markups = buildMarkups([finding({ evidence: [ev("s2", [0, 100, 20, 110])] })], t, opts);
    expect(markups[0].bbox).toEqual([50, 80, 70, 90]);
  });

  it("draws nothing for a sheet that is hidden", () => {
    expect(buildMarkups([finding({})], new Map(), opts)).toHaveLength(0);
    expect(buildMarkups(undefined, onSheet, opts)).toHaveLength(0);
  });
});

describe("highlights, changes and measurements", () => {
  it("draws an agent's highlights on the shown sheets when the toggle is on", () => {
    const hl: Highlight[] = [
      { id: "h1", sheetRevisionId: "s1", bboxPt: [0, 0, 10, 10], label: "W3", colour: "#7c3aed", elementId: null, source: "agent" },
      { id: "h2", sheetRevisionId: "elsewhere", bboxPt: [0, 0, 10, 10], label: null, colour: "#7c3aed", elementId: null, source: "agent" },
    ];
    const boxes = buildHighlights(hl, new Map([["s1", I]]), true);
    expect(boxes.map((b) => b.id)).toEqual(["hl:h1"]);
    expect(boxes[0].label).toBe("W3");
    expect(buildHighlights(hl, new Map([["s1", I]]), false)).toHaveLength(0);
  });

  it("keeps each change's kind and label for the shown sheets", () => {
    const changes: ChangeHighlight[] = [
      { sheetRevisionId: "s1", bboxPt: [0, 0, 10, 10], label: "W3 width 1200 -> 1800", kind: "changed" },
      { sheetRevisionId: "old", bboxPt: [0, 0, 10, 10], label: "D5 removed", kind: "removed" },
      { sheetRevisionId: "s1", bboxPt: [20, 0, 30, 10], label: "", kind: "added" },
    ];
    const out = buildChanges(changes, new Map([["s1", I]]));
    expect(out.map((c) => [c.id, c.kind, c.label])).toEqual([
      ["chg:0", "changed", "W3 width 1200 → 1800"],
      ["chg:2", "added", null],
    ]);
  });

  it("right-aligns the label of a change near the sheet's right edge", () => {
    const changes: ChangeHighlight[] = [
      { sheetRevisionId: "s1", bboxPt: [100, 0, 200, 20], label: "left", kind: "changed" },
      { sheetRevisionId: "s1", bboxPt: [2000, 1500, 2300, 1600], label: "title block", kind: "changed" },
    ];
    expect(buildChanges(changes, new Map([["s1", I]]), 2384).map((c) => c.labelSide)).toEqual(["start", "end"]);
    expect(buildChanges(changes, new Map([["s1", I]])).map((c) => c.labelSide)).toEqual(["start", "start"]);
  });

  it("draws kept and live measurements with labels", () => {
    const kept: MeasurementOut[] = [
      { id: "m1", sheet_revision_id: "s1", kind: "length", points_pt: [[0, 0], [72, 0]], value: 2540, dx_mm: 2540, dy_mm: 0, author_name: "Sam", created_at: "" },
      { id: "m2", sheet_revision_id: "elsewhere", kind: "length", points_pt: [[0, 0], [1, 0]], value: 1, dx_mm: 1, dy_mm: 0, author_name: "Sam", created_at: "" },
    ];
    const items = buildMeasurements(kept, { sheetRevisionId: "s1", pointsPt: [[0, 0], [10, 0], [10, 10]], distanceMm: null, dxMm: null, dyMm: null, areaM2: 1.5 }, new Map([["s1", I]]), true);
    expect(items.map((m) => m.id)).toEqual(["m:m1", "live"]);
    expect(items.map((m) => m.live)).toEqual([false, true]);
    expect(items[0].label).toBe("2,540 mm");
    expect(items[0].sublabel).toBe("dx 2,540 mm · dy 0 mm");
    expect(items[1].label).toBe("1.50 m²");
    expect(buildMeasurements(kept, null, new Map([["s1", I]]), false)).toHaveLength(0);
  });

  it("measures distance to a polyline", () => {
    expect(distanceToPolyline([5, 3], [[0, 0], [10, 0]], false)).toBe(3);
    expect(distanceToPolyline([-1, 5], [[0, 0], [10, 0], [10, 10], [0, 10]], true)).toBe(1);
  });
});

describe("small helpers", () => {
  it("parses typed distances", () => {
    expect(parseDistanceMm("4500")).toBe(4500);
    expect(parseDistanceMm("4,500 mm")).toBe(4500);
    expect(parseDistanceMm("4.5 m")).toBe(4500);
    expect(parseDistanceMm("12cm")).toBe(120);
    expect(parseDistanceMm("0")).toBeNull();
    expect(parseDistanceMm("abc")).toBeNull();
    expect(parseDistanceMm("")).toBeNull();
  });

  it("formats scales", () => {
    expect(formatScale(100)).toBe("1:100");
    expect(formatScale(98.66)).toBe("1:98.7");
  });

  it("merges layer choices with the PDF defaults", () => {
    const rev = { layers: [{ name: "A-WALL", on: true }, { name: "A-HIDDEN", on: false }, { name: "A-DIMS", on: true }] } as SheetRevisionOut;
    expect(revisionLayers(rev, { "A-DIMS": false })).toEqual({ "A-WALL": true, "A-HIDDEN": false, "A-DIMS": false });
    expect(revisionLayers(rev, undefined)).toEqual({ "A-WALL": true, "A-HIDDEN": false, "A-DIMS": true });
  });
});
