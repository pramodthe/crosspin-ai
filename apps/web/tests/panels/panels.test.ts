import { describe, expect, it, vi } from "vitest";
import {
  elementCountSummary,
  firstSheetToOpen,
  groupSheets,
  labelFor,
  replacedRevisions,
  revisionEventMessage,
  revisionIndex,
} from "../../components/panels/project-utils";
import { ingestDocument } from "../../components/panels/ingest";
import type { ProjectDetail, SheetOut, SheetRevisionOut } from "../../lib/api/types";

function rev(id: string, sheetNumber: string | null, revision: string | null, extra: Partial<SheetRevisionOut> = {}): SheetRevisionOut {
  return {
    id,
    sheet_id: sheetNumber ? `sheet-${sheetNumber}` : null,
    document_id: "doc",
    page_index: 0,
    discipline: sheetNumber?.startsWith("S") ? "structural" : "architectural",
    sheet_number: sheetNumber,
    title: "Plan",
    revision,
    status: "ready",
    status_reason: null,
    scale_status: "set",
    needs_confirmation: false,
    revision_conflict: false,
    width_pt: 2384,
    height_pt: 1684,
    is_current: true,
    element_counts: {},
    layers: [],
    warnings: [],
    file_url: "",
    views: [],
    ...extra,
  };
}

function sheet(number: string, revisions: SheetRevisionOut[], current?: string): SheetOut {
  return {
    id: `sheet-${number}`,
    discipline: number.startsWith("S") ? "structural" : "architectural",
    sheet_number: number,
    title: "Plan",
    current_revision_id: current ?? revisions[revisions.length - 1].id,
    revisions,
  };
}

function project(sheets: SheetOut[], unassigned: SheetRevisionOut[] = []): ProjectDetail {
  return {
    project: { id: "p", name: "Demo", created_at: "", is_demo: true },
    documents: [],
    sheets,
    unassigned_revisions: unassigned,
    company_documents: [],
  };
}

describe("project helpers", () => {
  it("groups sheets by discipline, architectural first, in natural order", () => {
    const p = project([sheet("S-101", [rev("s1", "S-101", "A")]), sheet("A-501", [rev("a5", "A-501", "A")]), sheet("A-101", [rev("a1", "A-101", "A")])]);
    expect(groupSheets(p.sheets).map((g) => [g.discipline, g.sheets.map((s) => s.sheet_number)])).toEqual([
      ["architectural", ["A-101", "A-501"]],
      ["structural", ["S-101"]],
    ]);
    expect(firstSheetToOpen(p)).toBe("a1");
  });

  it("labels the current revision by sheet number and older ones with the revision", () => {
    const p = project([sheet("A-101", [rev("old", "A-101", "A"), rev("new", "A-101", "B")])], [rev("page", null, null, { page_index: 2 })]);
    const idx = revisionIndex(p);
    expect(labelFor(idx.get("new"))).toBe("A-101");
    expect(labelFor(idx.get("old"))).toBe("A-101 rev A");
    expect(labelFor(idx.get("page"))).toBe("page 3");
    expect(labelFor(undefined)).toBeNull();
  });

  it("summarises element counts in words", () => {
    expect(elementCountSummary({ gridline: 7, tag: 14, schedule_row: 1, note: 0 })).toBe("14 tags, 1 schedule row, 7 gridlines");
    expect(elementCountSummary({})).toBe("");
  });

  it("finds revisions that replaced an older one and builds the event message", () => {
    const before = project([sheet("A-101", [rev("a101a", "A-101", "A")]), sheet("A-501", [rev("a501a", "A-501", "A")])]);
    const ingested = [
      rev("a501b", "A-501", "B"),
      rev("a101b", "A-101", "B"),
      rev("a601a", "A-601", "A"), // new sheet: not a replacement
      rev("a101x", "A-101", "A", { revision_conflict: true }), // waits for confirmation
      rev("bad", null, null, { status: "failed" }),
    ];
    const labels = replacedRevisions(ingested, before);
    expect(labels).toEqual(["A-101 rev B", "A-501 rev B"]);
    expect(revisionEventMessage(labels)).toBe("[event] Revision uploaded: A-101 rev B, A-501 rev B");
    expect(replacedRevisions(ingested, null)).toEqual([]);
  });
});

describe("ingestDocument", () => {
  it("reads every page, reports progress, counts failures, then finalizes once", async () => {
    const pages = [rev("p1", null, null), rev("p2", null, null), rev("p3", null, null)];
    const api = {
      ingest: vi.fn(async (id: string) => {
        if (id === "p2") throw new Error("network");
        return rev(id, id === "p1" ? "A-101" : "A-501", "B", { status: id === "p3" ? "failed" : "ready" });
      }),
      finalizeDocument: vi.fn(async () => ({ links: 4, cross_discipline: { run_id: null, changes: [], findings: [], notices: [], message: "" } })),
    };
    const progress: [number, number, number][] = [];
    const result = await ingestDocument("doc1", pages, "visitor", api, (d, t, f) => progress.push([d, t, f]), 2);
    expect(api.ingest).toHaveBeenCalledTimes(3);
    expect(api.finalizeDocument).toHaveBeenCalledWith("doc1", "visitor");
    expect(result.failed).toBe(2);
    expect(result.revisions.map((r) => r.sheet_number)).toEqual(["A-101", null, "A-501"]);
    expect(progress[0]).toEqual([0, 3, 0]);
    expect(progress[progress.length - 1]).toEqual([3, 3, 2]);
  });

  it("returns the finalize error instead of throwing", async () => {
    const api = {
      ingest: vi.fn(async (id: string) => rev(id, "A-101", "A")),
      finalizeDocument: vi.fn(async () => {
        throw new Error("Linking failed");
      }),
    };
    const result = await ingestDocument("doc1", [rev("p1", null, null)], "v", api, () => {});
    expect(result.finalize).toBeNull();
    expect(result.finalizeError).toBe("Linking failed");
  });
});
