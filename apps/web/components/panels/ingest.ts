/**
 * Read every page of a registered document, then finalize it.
 *
 * Shared by the upload form and the "Upload revision B" demo prompt. The
 * pages are read in parallel, a few at a time, and each finished page is
 * reported so the panel can show progress. A page that fails is counted and
 * the others carry on (R22.1).
 */
import type { CrossDisciplineResult, SheetRevisionOut } from "@/lib/api/types";

export interface IngestApi {
  ingest: (sheetRevisionId: string) => Promise<SheetRevisionOut>;
  finalizeDocument: (documentId: string, visitorId: string) => Promise<{ links: number; cross_discipline: CrossDisciplineResult }>;
}

export interface IngestResult {
  /** The pages as returned by the reader, in page order; a page whose request failed keeps its registered state. */
  revisions: SheetRevisionOut[];
  failed: number;
  finalize: { links: number; cross_discipline: CrossDisciplineResult } | null;
  finalizeError: string | null;
}

/**
 * Ingest each page, then call finalize once.
 *
 * Args:
 *     documentId: The registered document's id.
 *     pages: The sheet revisions returned when the document was registered.
 *     visitorId: Sent to finalize so its cross-discipline run is attributed.
 *     api: The two API calls (injected for tests).
 *     onProgress: Called after each page with pages done, total and failed.
 *     concurrency: Pages read at the same time, e.g. 4.
 *
 * Returns:
 *     The read pages, how many failed, and the finalize result (or its error
 *     message). Never throws for a single page; finalize errors are returned.
 */
export async function ingestDocument(
  documentId: string,
  pages: SheetRevisionOut[],
  visitorId: string,
  api: IngestApi,
  onProgress: (done: number, total: number, failed: number) => void,
  concurrency = 4,
): Promise<IngestResult> {
  const results: SheetRevisionOut[] = pages.slice();
  let done = 0;
  let failed = 0;
  let next = 0;
  onProgress(0, pages.length, 0);

  async function worker() {
    while (next < pages.length) {
      const i = next++;
      try {
        const rev = await api.ingest(pages[i].id);
        results[i] = rev;
        if (rev.status === "failed") failed++;
      } catch {
        failed++;
      }
      done++;
      onProgress(done, pages.length, failed);
    }
  }
  await Promise.all(Array.from({ length: Math.max(1, Math.min(concurrency, pages.length)) }, worker));

  try {
    const finalize = await api.finalizeDocument(documentId, visitorId);
    return { revisions: results, failed, finalize, finalizeError: null };
  } catch (err) {
    return { revisions: results, failed, finalize: null, finalizeError: err instanceof Error ? err.message : String(err) };
  }
}
