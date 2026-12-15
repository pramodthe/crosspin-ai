/**
 * Adding many files to the company library: check each file, upload it
 * (`POST /uploads`), then register it (`POST /workspaces/{id}/company-documents`),
 * a few at a time. The API then reads it in the background; the library
 * list polls for its status.
 *
 * The network calls are passed in, so the flow can be tested without a server.
 */
import type { CompanyDocumentKind, CompanyLibraryDocument } from "../../lib/api/types";
import { fileProblem } from "./library-model";

/** A file on its way into the library, as its row shows it before the API has it. */
export interface PendingUpload {
  /** A local key, unique within the page, e.g. "up-3". */
  key: string;
  name: string;
  size: number;
  phase: "waiting" | "uploading" | "adding" | "added" | "failed";
  /** Why it failed, in words; null otherwise. */
  error: string | null;
  /** The library document once registered; null before. */
  documentId: string | null;
}

export interface UploadDeps<F> {
  /** Store the file; e.g. `api.upload`. */
  upload: (file: F) => Promise<{ blob_url: string; file_name: string }>;
  /** Register it in the library; e.g. `(url, name, kind) => api.addCompanyDocument(ws, url, name, kind)`. */
  register: (blobUrl: string, fileName: string, kind: CompanyDocumentKind | null) => Promise<CompanyLibraryDocument>;
  /** Called on every change of a file's phase. */
  onChange?: (key: string, patch: Partial<PendingUpload>) => void;
  /** Turn an error into a sentence; defaults to the error's message. */
  describeError?: (err: unknown) => string;
}

/**
 * Split dropped files into those that can be added and those that cannot.
 *
 * Args:
 *     files: The dropped or picked files.
 *
 * Returns:
 *     `accepted` in the order given, and `rejected` with a sentence each
 *     saying why (wrong type, empty, over 50 MB). A file dropped twice is
 *     kept once.
 */
export function sortDropped<F extends { name: string; size: number }>(files: F[]): { accepted: F[]; rejected: { name: string; reason: string }[] } {
  const accepted: F[] = [];
  const rejected: { name: string; reason: string }[] = [];
  const seen = new Set<string>();
  for (const f of files) {
    const key = `${f.name}|${f.size}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const problem = fileProblem(f);
    if (problem) rejected.push({ name: f.name, reason: problem });
    else accepted.push(f);
  }
  return { accepted, rejected };
}

/**
 * Upload and register files, at most `concurrency` at a time.
 *
 * A file that fails does not stop the others. Files are expected to have
 * passed `sortDropped` already.
 *
 * Args:
 *     files: The files, each with the local key its row uses.
 *     kind: The kind for all of them; null lets the API guess each one.
 *     deps: The network calls and the change callback.
 *     concurrency: How many files move at once, e.g. 3.
 *
 * Returns:
 *     The registered documents in the order the files were given, and the
 *     files that failed with the reason.
 */
export async function uploadCompanyFiles<F extends { name: string; size: number }>(
  files: { key: string; file: F }[],
  kind: CompanyDocumentKind | null,
  deps: UploadDeps<F>,
  concurrency = 3,
): Promise<{ added: CompanyLibraryDocument[]; failed: { key: string; name: string; error: string }[] }> {
  const describe = deps.describeError ?? ((err: unknown) => (err instanceof Error ? err.message : String(err)));
  const added: (CompanyLibraryDocument | null)[] = files.map(() => null);
  const failed: { key: string; name: string; error: string }[] = [];
  let next = 0;

  const worker = async () => {
    while (next < files.length) {
      const i = next++;
      const { key, file } = files[i];
      try {
        deps.onChange?.(key, { phase: "uploading", error: null });
        const stored = await deps.upload(file);
        deps.onChange?.(key, { phase: "adding" });
        const doc = await deps.register(stored.blob_url, stored.file_name || file.name, kind);
        added[i] = doc;
        deps.onChange?.(key, { phase: "added", documentId: doc.id });
      } catch (err) {
        const error = describe(err);
        failed.push({ key, name: file.name, error });
        deps.onChange?.(key, { phase: "failed", error });
      }
    }
  };
  await Promise.all(Array.from({ length: Math.max(1, Math.min(concurrency, files.length)) }, worker));
  return { added: added.filter((d): d is CompanyLibraryDocument => d !== null), failed };
}
