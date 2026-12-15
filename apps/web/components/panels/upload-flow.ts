/**
 * The whole drawing upload flow, from file to chat message.
 *
 * register (upload + POST /documents, or a demo endpoint) -> ingest every
 * page -> finalize -> refresh the project. When a new revision replaced an
 * older one, it records a `revision` event for the agent (R12.3) and posts
 * "[event] Revision uploaded: A-101 rev B, A-501 rev B" in the chat
 * (contract 8). Progress is kept in the session store's `uploads`.
 */
import type { QueryClient } from "@tanstack/react-query";
import { api, ApiError } from "@/lib/api/client";
import { qk } from "@/lib/api/hooks";
import type { DocumentOut, ProjectDetail, SheetRevisionOut } from "@/lib/api/types";
import { changesToHighlights } from "@/lib/agui/effects";
import { useSession, type UploadJob } from "@/lib/agui/session-store";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { ingestDocument } from "./ingest";
import { replacedRevisions, revisionEventMessage } from "./project-utils";

export interface FlowOutcome {
  ok: boolean;
  replaced: string[];
  message: string;
}

let jobCounter = 0;

/** Turn any thrown value into a message for the user. */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof TypeError) return "Could not reach the API. Check that it is running and try again.";
  return err instanceof Error ? err.message : String(err);
}

/**
 * Register a document, read its pages, finalize, and tell the agent.
 *
 * Args:
 *     projectId: The project the document belongs to.
 *     label: Shown in the progress row, e.g. "set-a-rev-b-architectural.pdf".
 *     queryClient: Used to read the project before the upload and refresh it after.
 *     register: Uploads and registers the document; may report its stage.
 *
 * Returns:
 *     Whether it worked, the replaced revisions (e.g. ["A-101 rev B"]) and a
 *     one-line summary. Errors are caught and returned in `message`.
 */
export async function runDocumentFlow(opts: {
  projectId: string;
  label: string;
  queryClient: QueryClient;
  register: (setStage: (stage: UploadJob["stage"]) => void) => Promise<{ document: DocumentOut; sheet_revisions: SheetRevisionOut[] }>;
}): Promise<FlowOutcome> {
  const { projectId, label, queryClient } = opts;
  const session = useSession.getState();
  const job: UploadJob = { id: `upload-${++jobCounter}`, label, stage: "uploading", done: 0, total: 0, failed: 0, message: null };
  const update = (patch: Partial<UploadJob>) => {
    Object.assign(job, patch);
    useSession.getState().upsertUpload({ ...job });
  };
  update({});

  const before = queryClient.getQueryData<ProjectDetail>(qk.project(projectId)) ?? null;
  try {
    const reg = await opts.register((stage) => update({ stage }));
    void queryClient.invalidateQueries({ queryKey: qk.project(projectId) });

    update({ stage: "reading", total: reg.sheet_revisions.length });
    const result = await ingestDocument(reg.document.id, reg.sheet_revisions, session.visitorId, api, (done, total, failed) => {
      update({ done, total, failed });
      void queryClient.invalidateQueries({ queryKey: qk.project(projectId) });
    });

    update({ stage: "linking" });
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: qk.project(projectId) }),
      queryClient.invalidateQueries({ queryKey: qk.findings(projectId) }),
      queryClient.invalidateQueries({ queryKey: qk.notices(projectId) }),
      queryClient.invalidateQueries({ queryKey: ["changes"] }),
    ]);

    const changes = result.finalize?.cross_discipline.changes ?? [];
    if (changes.length) {
      useSession.getState().mergeChanges(changes);
      useCanvasStore.getState().setChangeHighlights(changesToHighlights(changes));
    }

    const ready = result.revisions.filter((r) => r.status === "ready").length;
    const conflicts = result.revisions.filter((r) => r.revision_conflict && r.sheet_number).map((r) => r.sheet_number as string);
    const replaced = replacedRevisions(result.revisions, before);
    const parts = [`${ready} of ${result.revisions.length} ${result.revisions.length === 1 ? "page" : "pages"} read`];
    if (result.failed) parts.push(`${result.failed} failed (retry in the list)`);
    if (conflicts.length) parts.push(`${conflicts.join(", ")} need${conflicts.length === 1 ? "s" : ""} your confirmation`);
    if (result.finalizeError) parts.push(`linking failed: ${result.finalizeError}`);
    const message = parts.join("; ");
    update({ stage: result.finalizeError ? "failed" : "done", message });

    const canvas = useCanvasStore.getState();
    if (replaced.length) {
      canvas.pushEvent({ kind: "revision", detail: `Revision uploaded: ${replaced.join(", ")}` });
      useSession.getState().sendChat?.(revisionEventMessage(replaced));
    } else {
      canvas.pushEvent({ kind: "upload", detail: `Uploaded ${label} (${result.revisions.length} pages)` });
    }
    return { ok: !result.finalizeError, replaced, message };
  } catch (err) {
    const message = errorMessage(err);
    update({ stage: "failed", message });
    return { ok: false, replaced: [], message };
  }
}
