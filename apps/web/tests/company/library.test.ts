import { describe, expect, it, vi } from "vitest";
import { checksPhrase, commentsPhrase, deleteConsequences, documentGroup, fileProblem, GROUP_KIND, isTruncated, libraryPollInterval, POLL_MS, splitByGroup, statusLine, usedInPhrase } from "../../components/company/library-model";
import { sortDropped, uploadCompanyFiles, type PendingUpload } from "../../components/company/upload-queue";
import type { CompanyDocumentKind, CompanyLibraryDocument } from "../../lib/api/types";

const doc = (over: Partial<CompanyLibraryDocument> = {}): CompanyLibraryDocument => ({
  id: "d1",
  workspace_id: "w1",
  project_id: null,
  file_name: "office-qa-checklist.md",
  kind: "standard",
  group: "requirements",
  status: "ready",
  error: null,
  progress: null,
  page_count: 3,
  row_count: 0,
  rule_count: 7,
  learned: { checks_found: 12, checks_on: 10 },
  extraction: { mode: "structural", truncated: false },
  created_at: "2025-12-15T01:00:00Z",
  processed_at: "2025-12-15T01:01:00Z",
  uploaded_by_name: "Guest",
  used_by_projects: 3,
  ...over,
});

describe("which files can be dropped", () => {
  it("takes PDF, Word, text, Markdown, CSV and Excel", () => {
    for (const name of ["a.pdf", "b.DOCX", "c.txt", "d.md", "e.csv", "f.xlsx"]) expect(fileProblem({ name, size: 10 })).toBeNull();
  });

  it("says why a file cannot be added", () => {
    expect(fileProblem({ name: "old.doc", size: 10 })).toMatch(/Save it as \.docx/);
    expect(fileProblem({ name: "old.xls", size: 10 })).toMatch(/\.xlsx/);
    expect(fileProblem({ name: "photo.png", size: 10 })).toMatch(/cannot be read/);
    expect(fileProblem({ name: "empty.md", size: 0 })).toMatch(/empty/);
    expect(fileProblem({ name: "huge.pdf", size: 51 * 1024 * 1024 })).toMatch(/50 MB/);
  });

  it("splits a drop into accepted and rejected, keeping a file dropped twice once", () => {
    const files = [
      { name: "qa.md", size: 5 },
      { name: "photo.png", size: 5 },
      { name: "qa.md", size: 5 },
      { name: "windows.xlsx", size: 9 },
    ];
    const { accepted, rejected } = sortDropped(files);
    expect(accepted.map((f) => f.name)).toEqual(["qa.md", "windows.xlsx"]);
    expect(rejected).toEqual([{ name: "photo.png", reason: expect.stringMatching(/cannot be read/) }]);
  });
});

describe("uploading many files", () => {
  const files = ["a.md", "b.csv", "c.pdf", "d.docx"].map((name, i) => ({ key: `k${i}`, file: { name, size: 10 } }));

  it("uploads, then registers each file with the chosen kind, in order", async () => {
    const register = vi.fn(async (url: string, name: string, kind: CompanyDocumentKind | null) => doc({ id: `doc-${name}`, file_name: name, kind: kind ?? "other" }));
    const upload = vi.fn(async (f: { name: string }) => ({ blob_url: `blob://${f.name}`, file_name: f.name }));
    const changes: [string, Partial<PendingUpload>][] = [];
    const result = await uploadCompanyFiles(files, "spreadsheet", { upload, register, onChange: (k, p) => changes.push([k, p]) });
    expect(result.added.map((d) => d.id)).toEqual(["doc-a.md", "doc-b.csv", "doc-c.pdf", "doc-d.docx"]);
    expect(result.failed).toEqual([]);
    expect(register).toHaveBeenCalledWith("blob://a.md", "a.md", "spreadsheet");
    // Each file goes uploading, then adding, then added.
    expect(changes.filter(([k]) => k === "k0").map(([, p]) => p.phase)).toEqual(["uploading", "adding", "added"]);
    expect(changes.find(([k, p]) => k === "k0" && p.phase === "added")?.[1].documentId).toBe("doc-a.md");
  });

  it("lets the API guess the kind when none is chosen", async () => {
    const register = vi.fn(async () => doc());
    await uploadCompanyFiles(files.slice(0, 1), null, { upload: async () => ({ blob_url: "u", file_name: "a.md" }), register });
    expect(register).toHaveBeenCalledWith("u", "a.md", null);
  });

  it("moves at most `concurrency` files at once", async () => {
    let inFlight = 0;
    let most = 0;
    const upload = async (f: { name: string }) => {
      inFlight++;
      most = Math.max(most, inFlight);
      await new Promise((r) => setTimeout(r, 5));
      inFlight--;
      return { blob_url: f.name, file_name: f.name };
    };
    await uploadCompanyFiles(files, null, { upload, register: async () => doc() }, 2);
    expect(most).toBe(2);
  });

  it("keeps going when one file fails, and says why", async () => {
    const upload = async (f: { name: string }) => {
      if (f.name === "b.csv") throw new Error("The upload was too large.");
      return { blob_url: f.name, file_name: f.name };
    };
    const onChange = vi.fn();
    const result = await uploadCompanyFiles(files, null, { upload, register: async (_u, name) => doc({ id: name }), onChange, describeError: (e) => `Oops: ${(e as Error).message}` });
    expect(result.added.map((d) => d.id)).toEqual(["a.md", "c.pdf", "d.docx"]);
    expect(result.failed).toEqual([{ key: "k1", name: "b.csv", error: "Oops: The upload was too large." }]);
    expect(onChange).toHaveBeenCalledWith("k1", { phase: "failed", error: "Oops: The upload was too large." });
  });
});

describe("processing status", () => {
  it("keeps polling while a document is queued, being read or having entities found, and stops after", () => {
    expect(libraryPollInterval(undefined)).toBe(false);
    expect(libraryPollInterval([])).toBe(false);
    expect(libraryPollInterval([doc({ status: "queued" })])).toBe(POLL_MS);
    expect(libraryPollInterval([doc(), doc({ status: "reading" })])).toBe(POLL_MS);
    expect(libraryPollInterval([doc(), doc({ status: "extracting" })])).toBe(POLL_MS);
    // Ready and failed are both final: polling stops.
    expect(libraryPollInterval([doc(), doc({ status: "failed", error: "Not a PDF." })])).toBe(false);
  });

  it("names the step and how far it has got", () => {
    expect(statusLine(doc({ status: "queued" }))).toMatchObject({ step: 0, label: "Queued", detail: null, fraction: null });
    expect(statusLine(doc({ status: "reading", progress: { step: "reading", done: 12, total: 40 } }))).toMatchObject({ step: 1, label: "Reading", detail: "page 12 of 40", fraction: 0.3 });
    expect(statusLine(doc({ status: "reading", kind: "spreadsheet", progress: { done: 1, total: 2 } })).detail).toBe("sheet 1 of 2");
    expect(statusLine(doc({ status: "extracting", progress: { done: 50, total: 40 } }))).toMatchObject({ step: 2, label: "Finding checks", detail: "part 40 of 40", fraction: 1 });
    expect(statusLine(doc({ status: "extracting", group: "past_reviews", kind: "past_review" })).label).toBe("Learning from comments");
    expect(statusLine(doc({ status: "ready" }))).toMatchObject({ step: 3, label: "Ready", detail: null });
    expect(statusLine(doc({ status: "failed" }))).toMatchObject({ step: -1, label: "Failed" });
  });
});

describe("the two groups", () => {
  it("uses the API's group, and maps older kinds when it sends none", () => {
    expect(documentGroup({ kind: "spreadsheet", group: "past_reviews" })).toBe("past_reviews");
    expect(documentGroup({ kind: "requirements", group: null })).toBe("requirements");
    for (const kind of ["standard", "specification", "details", "other", "spreadsheet"] as const) expect(documentGroup({ kind })).toBe("requirements");
    expect(documentGroup({ kind: "past_review" })).toBe("past_reviews");
    expect(documentGroup({ kind: "past_project" })).toBe("past_reviews");
  });

  it("splits a list into requirements and past reviews, keeping the order", () => {
    const list = [doc({ id: "a" }), doc({ id: "b", kind: "past_review", group: "past_reviews" }), doc({ id: "c", kind: "past_project", group: undefined })];
    const groups = splitByGroup(list);
    expect(groups.requirements.map((d) => d.id)).toEqual(["a"]);
    expect(groups.past_reviews.map((d) => d.id)).toEqual(["b", "c"]);
    expect(splitByGroup(undefined)).toEqual({ requirements: [], past_reviews: [] });
  });

  it("uploads each group with its own kind", () => {
    expect(GROUP_KIND).toEqual({ requirements: "requirements", past_reviews: "past_review" });
  });
});

describe("what a ready document says", () => {
  it("counts the checks a requirements document gave and how many are on", () => {
    expect(checksPhrase(doc())).toBe("12 checks found, 10 on");
    expect(checksPhrase(doc({ learned: { checks_found: 12, checks_on: 12 } }))).toBe("12 checks found, all on");
    expect(checksPhrase(doc({ learned: { checks_found: 3, checks_on: 0 } }))).toBe("3 checks found, all off");
    expect(checksPhrase(doc({ learned: { checks_found: 1, checks_on: 1 } }))).toBe("1 check found, on");
    expect(checksPhrase(doc({ learned: { checks_found: 0, checks_on: 0 }, rule_count: 0 }))).toBe("No checks found");
    // An older server sends no `learned`: the rule count stands in.
    expect(checksPhrase(doc({ learned: null, rule_count: 7 }))).toBe("7 checks found");
  });

  it("says what was read from a past review", () => {
    const review = (learned: object) => doc({ kind: "past_review", group: "past_reviews", learned: learned as never });
    expect(commentsPhrase(review({ comments_read: 23, reviewers: ["Sample Building Surveying", "Sample Structures"], sheets: 6, patterns: 9 }))).toBe("23 comments read from 2 reviewers on 6 sheets");
    expect(commentsPhrase(review({ comments_read: 1, reviewers: ["Sample Structures (made-up)"], sheets: 1, patterns: 1 }))).toBe("1 comment read from Sample Structures (made-up) on 1 sheet");
    // A register has no sheets of its own.
    expect(commentsPhrase(review({ comments_read: 20, reviewers: ["A", "B", "C"], sheets: 0, patterns: 4 }))).toBe("20 comments read from 3 reviewers");
    expect(commentsPhrase(review({ comments_read: 0, reviewers: [], sheets: 0, patterns: 0 }))).toBe("No comments found");
    expect(commentsPhrase(doc({ learned: null }))).toBe("No comments found");
  });

  it("says how many projects use a company-wide file", () => {
    expect(usedInPhrase(doc())).toBe("Used in 3 projects");
    expect(usedInPhrase(doc({ used_by_projects: 1 }))).toBe("Used in 1 project");
    expect(usedInPhrase(doc({ used_by_projects: 0 }))).toBe("Used in no project");
    // A project-only upload does not say how many projects use it.
    expect(usedInPhrase(doc({ project_id: "p1", used_by_projects: 1 }))).toBeNull();
    expect(usedInPhrase(doc({ used_by_projects: undefined }))).toBeNull();
  });

  it("knows when a document was only partly read", () => {
    expect(isTruncated(doc())).toBe(false);
    expect(isTruncated(doc({ extraction: { truncated: true } }))).toBe(true);
    expect(isTruncated(doc({ extraction: null }))).toBe(false);
  });

  it("says what deleting it removes and what stays", () => {
    const req = deleteConsequences(doc());
    expect(req.goes.join(" ")).toMatch(/Its 12 checks, so reviews stop applying them/);
    expect(req.stays.join(" ")).toMatch(/Issues already raised/);
    const review = deleteConsequences(doc({ kind: "past_review", group: "past_reviews", learned: { comments_read: 23, reviewers: [], sheets: 6, patterns: 9 } }));
    expect(review.goes.join(" ")).toMatch(/The 23 comments read from it/);
    expect(review.goes.join(" ")).toMatch(/Recurring problems that only it backs/);
    expect(review.stays.join(" ")).toMatch(/other files also back/);
  });
});
