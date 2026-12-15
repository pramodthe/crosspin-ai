import { describe, expect, it } from "vitest";
import {
  bareId,
  canvasHref,
  hitTarget,
  hitTitle,
  hitWhere,
  linkedItems,
  markTerms,
  nodeTarget,
  parseBBox,
  pathParts,
  pathText,
  queryTerms,
  relationLabel,
  VIA_LABEL,
} from "../../components/knowledge/knowledge-utils";
import type { KnowledgeGraph, KnowledgeGraphNode, KnowledgeHit, KnowledgePathStep } from "../../lib/api/types";

const hit = (over: Partial<KnowledgeHit> = {}): KnowledgeHit => ({
  chunk_id: "c1",
  source_kind: "element",
  source_id: "el-1",
  title: "W3 on A-101",
  text: "Window tag W3.",
  score: 0.8,
  via: "hybrid",
  path: [],
  project_id: "p1",
  project_name: "12 Example Street",
  sheet_revision_id: "rev-a101",
  sheet_number: "A-101",
  bbox_pt: [10, 20, 30.26, 40],
  meta: {},
  ...over,
});

const LINTEL_PATH: KnowledgePathStep[] = [
  { from_label: "W3 on A-101", relation: "scheduled_by", to_label: "W3 row on A-501" },
  { from_label: "L3 row on S-501", relation: "supports", to_label: "W3 row on A-501" },
];

describe("how a hit was found", () => {
  it("says it plainly", () => {
    expect(VIA_LABEL.semantic).toBe("Matched by meaning");
    expect(VIA_LABEL.keyword).toBe("Matched by words");
    expect(VIA_LABEL.graph).toBe("Found by following links");
    expect(VIA_LABEL.hybrid).toBe("Matched by meaning and words");
  });

  it("writes relations in words", () => {
    expect(relationLabel("scheduled_by")).toBe("scheduled by");
    expect(relationLabel("same_position")).toBe("same position as");
    expect(relationLabel("is_a")).toBe("is a");
    expect(relationLabel("made_up_relation")).toBe("made up relation");
    expect(relationLabel("")).toBe("linked to");
  });
});

describe("the path of a graph hit", () => {
  it("writes a path out with arrows pointing the way each relation runs", () => {
    expect(pathText(LINTEL_PATH)).toBe("W3 on A-101 → scheduled by → W3 row on A-501 ← supports ← L3 row on S-501");
  });

  it("chains steps that continue from the node before", () => {
    const parts = pathParts([
      { from_label: "Issue 10", relation: "evidence", to_label: "W3 on A-101" },
      { from_label: "W3 on A-101", relation: "scheduled_by", to_label: "W3 row on A-501" },
    ]);
    expect(parts).toEqual([
      { kind: "node", label: "Issue 10" },
      { kind: "relation", label: "points at", forward: true },
      { kind: "node", label: "W3 on A-101" },
      { kind: "relation", label: "scheduled by", forward: true },
      { kind: "node", label: "W3 row on A-501" },
    ]);
  });

  it("walks a step backwards when it ends at the node before", () => {
    const parts = pathParts(LINTEL_PATH);
    expect(parts.map((p) => p.kind)).toEqual(["node", "relation", "node", "relation", "node"]);
    expect(parts[3]).toEqual({ kind: "relation", label: "supports", forward: false });
    expect(parts[4]).toEqual({ kind: "node", label: "L3 row on S-501" });
  });

  it("starts a new chain when a step does not join the one before", () => {
    const steps: KnowledgePathStep[] = [
      { from_label: "A", relation: "references", to_label: "B" },
      { from_label: "C", relation: "quotes", to_label: "D" },
    ];
    expect(pathParts(steps).map((p) => p.kind)).toEqual(["node", "relation", "node", "break", "node", "relation", "node"]);
    expect(pathText(steps)).toBe("A → references → B; C → quotes → D");
  });

  it("gives nothing for an empty path and skips broken steps", () => {
    expect(pathParts([])).toEqual([]);
    expect(pathText([])).toBe("");
    expect(pathText([{ from_label: "", relation: "x", to_label: "B" }, { from_label: "A", relation: "supports", to_label: "B" }])).toBe("A → supports → B");
  });
});

describe("marking the matched words", () => {
  it("keeps the useful words of a question", () => {
    expect(queryTerms("what does the checklist say about dates")).toEqual(["checklist", "dates"]);
    expect(queryTerms("lintel over W3")).toEqual(["lintel", "w3"]);
    expect(queryTerms("Is A-501 linked to W3? W3!")).toEqual(["a-501", "linked", "w3"]);
    expect(queryTerms("the of a")).toEqual([]);
  });

  it("marks matches and gives the text back unchanged when joined", () => {
    const text = "Every sheet shall show the drawing date in the title block. Dates use day-month-year.";
    const parts = markTerms(text, "what does the checklist say about dates");
    expect(parts.map((p) => p.text).join("")).toBe(text);
    expect(parts.filter((p) => p.match).map((p) => p.text)).toEqual(["date", "Dates"]);
  });

  it("matches a tag whole, not as the start of a longer one", () => {
    const parts = markTerms("W3 is 1800 wide; W30 and SW3 are not affected. Lintel L3 over w3.", "lintel over W3");
    expect(parts.filter((p) => p.match).map((p) => p.text)).toEqual(["W3", "Lintel", "w3"]);
  });

  it("treats characters in the question as plain text", () => {
    const parts = markTerms("Use detail (D4) here.", "(D4) [x] a+b");
    expect(parts.filter((p) => p.match).map((p) => p.text)).toEqual(["D4"]);
  });

  it("returns one plain piece when nothing matches, and nothing for no text", () => {
    expect(markTerms("No such word here.", "lintel")).toEqual([{ text: "No such word here.", match: false }]);
    expect(markTerms("Plain.", "the of")).toEqual([{ text: "Plain.", match: false }]);
    expect(markTerms("", "lintel")).toEqual([]);
  });
});

describe("where a hit is and where it leads", () => {
  it("names the project and sheet, and the page and line of a document passage", () => {
    expect(hitWhere(hit())).toEqual(["12 Example Street", "A-101"]);
    expect(hitWhere(hit(), false)).toEqual(["A-101"]);
    expect(hitWhere(hit({ source_kind: "company_document", sheet_number: null, meta: { page: 1, line: 3 } }))).toEqual(["12 Example Street", "page 1, line 3"]);
    expect(hitWhere(hit({ source_kind: "issue", meta: { status: "open", issue_number: 10 } }))).toEqual(["12 Example Street", "A-101", "open"]);
    expect(hitWhere(hit({ project_name: null, sheet_number: null }))).toEqual([]);
    // A past review comment is titled by role and sheet, and says who wrote it on which past job.
    const comment = hit({ source_kind: "review_comment", title: "review.pdf, S-101", project_name: null, sheet_number: null, meta: { reviewer: "Sample Structures (made-up)", reviewer_role: "engineer", project_name: "3 Ridge Lane", sheet_number: "S-101" } });
    expect(hitTitle(comment)).toBe("Engineer comment on S-101");
    expect(hitWhere(comment)).toEqual(["Sample Structures (made-up)", "review of 3 Ridge Lane"]);
    expect(hitTitle(hit({ source_kind: "review_comment", sheet_number: null, meta: { reviewer_role: "builder" } }))).toBe("Builder comment");
    expect(hitTitle(hit())).toBe(hit().title);
  });

  it("opens the sheet for a drawing hit, the issue for an issue, the passage, comment or lesson otherwise", () => {
    expect(hitTarget(hit())).toEqual({ kind: "sheet", projectId: "p1", sheetRevisionId: "rev-a101", bboxPt: [10, 20, 30.26, 40] });
    expect(hitTarget(hit({ source_kind: "issue", source_id: "f10" }))).toEqual({ kind: "issue", projectId: "p1", findingId: "f10" });
    // A company passage opens in the source reader at its page and line.
    expect(hitTarget(hit({ source_kind: "company_document", source_id: "doc1", text: "Every sheet shall show the date.", meta: { page: 2, line: 7 } }))).toEqual({
      kind: "source",
      documentId: "doc1",
      page: 2,
      line: 7,
      quote: "Every sheet shall show the date.",
    });
    // An entry of the company index opens the document it was read from; without one there is nothing to open.
    expect(hitTarget(hit({ source_kind: "company_entity", source_id: "ent1", meta: { document_id: "qa", page: 1, line: 7, quote: "Every window tag shall appear." } }))).toEqual({ kind: "source", documentId: "qa", page: 1, line: 7, quote: "Every window tag shall appear." });
    expect(hitTarget(hit({ source_kind: "company_entity", source_id: "ent1", meta: { workspace_id: "w1" } }))).toBeNull();
    // A past review comment opens the markup viewer.
    expect(hitTarget(hit({ source_kind: "review_comment", source_id: "c7", meta: { comment_id: "c7" } }))).toEqual({ kind: "review_comment", commentId: "c7" });
    expect(hitTarget(hit({ source_kind: "review_comment", source_id: "c8", meta: {} }))).toEqual({ kind: "review_comment", commentId: "c8" });
    expect(hitTarget(hit({ source_kind: "lesson", source_id: "les1" }))).toEqual({ kind: "lesson", lessonId: "les1" });
    expect(hitTarget(hit({ sheet_revision_id: null }))).toBeNull();
    expect(hitTarget(hit({ source_kind: "issue", project_id: null }))).toBeNull();
  });

  it("opens a graph node by its kind", () => {
    const base: KnowledgeGraphNode = { id: "el-1", kind: "element", label: "W3", sub_label: null, project_id: "p1", sheet_revision_id: "rev", bbox_pt: [1, 2, 3, 4], colour: null };
    expect(nodeTarget(base)).toEqual({ kind: "sheet", projectId: "p1", sheetRevisionId: "rev", bboxPt: [1, 2, 3, 4] });
    expect(nodeTarget({ ...base, kind: "sheet" })).toEqual({ kind: "sheet", projectId: "p1", sheetRevisionId: "rev", bboxPt: null });
    expect(nodeTarget({ ...base, kind: "issue", id: "issue:f10" })).toEqual({ kind: "issue", projectId: "p1", findingId: "f10" });
    expect(nodeTarget({ ...base, kind: "document", id: "doc1" })).toEqual({ kind: "document", documentId: "doc1" });
    expect(nodeTarget({ ...base, kind: "rule" })).toBeNull();
    // The company index has no screen of its own: its nodes open nothing.
    expect(nodeTarget({ ...base, kind: "company_entity", id: "e1" })).toBeNull();
    expect(nodeTarget({ ...base, sheet_revision_id: null })).toBeNull();
  });

  it("builds canvas addresses and reads the box back", () => {
    expect(canvasHref({ kind: "sheet", projectId: "p1", sheetRevisionId: "rev-a101", bboxPt: [10, 20, 30.26, 40] })).toBe("/p/p1?rev=rev-a101&bbox=10,20,30.3,40");
    expect(canvasHref({ kind: "sheet", projectId: "p1", sheetRevisionId: "rev", bboxPt: null })).toBe("/p/p1?rev=rev");
    expect(canvasHref({ kind: "issue", projectId: "p1", findingId: "f10" })).toBe("/p/p1?findings=f10");
    expect(canvasHref({ kind: "document", documentId: "d" })).toBeNull();
    expect(parseBBox("10,20,30.3,40")).toEqual([10, 20, 30.3, 40]);
    expect(parseBBox("10,20,30")).toBeNull();
    expect(parseBBox("a,b,c,d")).toBeNull();
    expect(parseBBox(null)).toBeNull();
  });

  it("strips a kind prefix from a node id", () => {
    expect(bareId("issue:f10")).toBe("f10");
    expect(bareId("f10")).toBe("f10");
  });
});

describe("what an element is linked to", () => {
  const n = (id: string, label: string, kind: KnowledgeGraphNode["kind"] = "element"): KnowledgeGraphNode => ({ id, kind, label, sub_label: null, project_id: "p", sheet_revision_id: "rev", bbox_pt: null, colour: null });
  const graph: KnowledgeGraph = {
    center: "w3",
    nodes: [n("w3", "W3"), n("row", "W3 row"), n("l3", "L3 row"), n("a501", "A-501", "sheet"), n("issue", "Issue 10", "issue"), n("alone", "D4")],
    edges: [
      { from: "w3", to: "row", relation: "scheduled_by", basis: "same_mark", confidence: 1 },
      { from: "issue", to: "w3", relation: "evidence", basis: null, confidence: null },
      { from: "l3", to: "row", relation: "supports", basis: "named_in_row", confidence: 0.9 },
      { from: "row", to: "a501", relation: "on_sheet", basis: null, confidence: null },
    ],
  };

  it("lists direct links first, then links of links, with how each was reached", () => {
    expect(linkedItems(graph).map((i) => [i.node.label, i.relation, i.forward, i.hops, i.through])).toEqual([
      ["W3 row", "scheduled by", true, 1, null],
      ["Issue 10", "points at", false, 1, null],
      ["L3 row", "supports", false, 2, "W3 row"],
      ["A-501", "on sheet", true, 2, "W3 row"],
    ]);
  });

  it("leaves out the centre and anything not reached", () => {
    const labels = linkedItems(graph).map((i) => i.node.label);
    expect(labels).not.toContain("W3");
    expect(labels).not.toContain("D4");
  });

  it("is empty without a centre, or when the centre is missing or unlinked", () => {
    expect(linkedItems(null)).toEqual([]);
    expect(linkedItems({ ...graph, center: null })).toEqual([]);
    expect(linkedItems({ ...graph, center: "ghost" })).toEqual([]);
    expect(linkedItems({ center: "alone", nodes: graph.nodes, edges: graph.edges })).toEqual([]);
  });
});
