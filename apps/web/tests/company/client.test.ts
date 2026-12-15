import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, API_BASE } from "../../lib/api/client";
import type { CompanyLibraryDocument } from "../../lib/api/types";

/** Record each request the client makes and answer it with `body`. */
function answer(body: unknown, status = 200) {
  const calls: { url: string; method: string; body: unknown; headers: Record<string, string> }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      calls.push({ url, method: init.method ?? "GET", body: init.body ? JSON.parse(String(init.body)) : undefined, headers: (init.headers ?? {}) as Record<string, string> });
      return status === 204 ? new Response(null, { status }) : new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
    }),
  );
  return calls;
}

const doc = { id: "d1", status: "queued", kind: "standard", file_name: "qa.md" } as CompanyLibraryDocument;

beforeEach(() => {
  vi.unstubAllGlobals();
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe("company library client", () => {
  it("lists the library and adds a document, sending the kind only when chosen", async () => {
    let calls = answer([doc]);
    await expect(api.companyDocuments("w1")).resolves.toEqual([doc]);
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/workspaces/w1/company-documents`, method: "GET" });

    calls = answer(doc);
    await api.addCompanyDocument("w1", "blob://qa", "qa.md");
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/workspaces/w1/company-documents`, method: "POST", body: { blob_url: "blob://qa", file_name: "qa.md" } });
    expect(calls[0].body).not.toHaveProperty("kind");
    expect(calls[0].headers["Content-Type"]).toBe("application/json");

    calls = answer(doc);
    await api.addCompanyDocument("w1", "blob://x", "windows.xlsx", "spreadsheet");
    expect(calls[0].body).toEqual({ blob_url: "blob://x", file_name: "windows.xlsx", kind: "spreadsheet" });
  });

  it("adds a requirement or a past review with its kind, and lists one group", async () => {
    let calls = answer(doc);
    await api.addCompanyDocument("w1", "blob://req", "certifier-requirements.pdf", "requirements");
    expect(calls[0].body).toEqual({ blob_url: "blob://req", file_name: "certifier-requirements.pdf", kind: "requirements" });

    calls = answer(doc);
    await api.addCompanyDocument("w1", "blob://rev", "certifier-review.pdf", "past_review");
    expect(calls[0].body).toMatchObject({ kind: "past_review" });

    calls = answer([doc]);
    await api.companyDocuments("w1", "past_reviews");
    expect(calls[0].url).toBe(`${API_BASE}/workspaces/w1/company-documents?group=past_reviews`);
  });

  it("retries, reads and deletes one document", async () => {
    let calls = answer(doc);
    await api.retryCompanyDocument("d1");
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/company-documents/d1/retry`, method: "POST" });

    calls = answer({ ...doc, pages: [{ page: 1, lines: ["a"] }] });
    const detail = await api.companyDocument("d1");
    expect(detail.pages[0].lines).toEqual(["a"]);
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/company-documents/d1`, method: "GET" });

    calls = answer(null, 204);
    await expect(api.deleteCompanyDocument("d1")).resolves.toBeUndefined();
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/company-documents/d1`, method: "DELETE" });
  });

  it("reads what a document gave and switches all its checks", async () => {
    const learned = { checks: [{ rule_id: "r1", title: "Every window tag has a schedule row.", quote: "4.2 All windows shall be scheduled.", page: 2, line: 14, enabled: true }] };
    let calls = answer(learned);
    await expect(api.companyDocumentLearned("d1")).resolves.toEqual(learned);
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/company-documents/d1/learned`, method: "GET" });

    calls = answer({ changed: 3 });
    await expect(api.setDocumentChecks("d1", true)).resolves.toEqual({ changed: 3 });
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/company-documents/d1/checks`, method: "POST", body: { enabled: true } });
  });

  it("lists, switches and renames what reviewers keep flagging", async () => {
    let calls = answer([]);
    await api.reviewPatterns("w1");
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/workspaces/w1/review-patterns`, method: "GET" });

    calls = answer({ id: "p1" });
    await api.patchReviewPattern("p1", { check_enabled: true });
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/review-patterns/p1`, method: "PATCH", body: { check_enabled: true } });

    calls = answer({ id: "p1" });
    await api.patchReviewPattern("p1", { title: "Tags missing from the schedule" });
    expect(calls[0].body).toEqual({ title: "Tags missing from the schedule" });
  });

  it("opens one past review comment", async () => {
    const comment = { id: "c1", file_url: "http://files/review.pdf", page_size: [1190.55, 841.89], siblings: ["c0", "c1", "c2"] };
    const calls = answer(comment);
    await expect(api.reviewComment("c1")).resolves.toEqual(comment);
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/review-comments/c1`, method: "GET" });
  });

  it("switches one check with the Checklist's rule endpoint", async () => {
    const calls = answer({ id: "r1" });
    await api.patchRule("r1", { enabled: true, confirmed: true });
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/rules/r1`, method: "PATCH", body: { enabled: true, confirmed: true } });
  });

  it("switches a company source off for one project", async () => {
    let calls = answer([{ ...doc, enabled: true }]);
    await api.projectCompanySources("p1");
    expect(calls[0].url).toBe(`${API_BASE}/projects/p1/company-sources`);

    calls = answer([{ ...doc, enabled: false }]);
    await expect(api.setProjectCompanySource("p1", "d1", false)).resolves.toEqual([{ ...doc, enabled: false }]);
    expect(calls[0]).toMatchObject({ url: `${API_BASE}/projects/p1/company-sources/d1`, method: "PUT", body: { enabled: false } });
  });

  it("throws the server's reason", async () => {
    answer({ detail: "Workspace not found." }, 404);
    const err = await api.companyDocuments("nope").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(404);
    expect(err.message).toBe("Workspace not found.");
  });
});
