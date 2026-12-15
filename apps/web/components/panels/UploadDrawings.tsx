"use client";
/**
 * Upload a PDF drawing set: choose the file (button or drag and drop, up to
 * 100 MB), confirm the discipline (suggested from the file name, R1.3), then
 * upload, register, read every page and finalize. Progress shows as cards at
 * the top of the Sheets list.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useRef, useState, type ReactNode } from "react";
import { api } from "@/lib/api/client";
import type { Discipline } from "@/lib/api/types";
import { useSession, type UploadJob } from "@/lib/agui/session-store";
import { Dialog } from "@/components/ui/dialog";
import { Icon } from "@/components/ui/icons";
import { IconButton } from "@/components/ui/overlays";
import { Button, Chip, ErrorText, Label, ProgressBar, Select, Spinner } from "@/components/ui/primitives";
import { formatBytes } from "./project-utils";
import { runDocumentFlow } from "./upload-flow";

export const MAX_UPLOAD_BYTES = 100 * 1024 * 1024;

/**
 * Check a chosen file before uploading it.
 *
 * Returns:
 *     A message to show when the file cannot be uploaded (not a PDF, or over
 *     100 MB); null when it is fine.
 */
export function uploadProblem(file: { name: string; type: string; size: number }): string | null {
  if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") {
    return `${file.name} is not a PDF. Export the drawings from CAD as PDF and upload that.`;
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    return `${file.name} is ${formatBytes(file.size)}. The limit is 100 MB; split the set into smaller PDFs.`;
  }
  return null;
}

export interface UploadDrawings {
  /** Open the file picker. */
  pick: () => void;
  /** Start the flow with a file the person dropped. */
  choose: (file: File | null) => void;
  /** The hidden file input and the confirm dialog; render it once. */
  element: ReactNode;
}

export function useUploadDrawings(projectId: string): UploadDrawings {
  const queryClient = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [discipline, setDiscipline] = useState<Discipline | "">("");
  const [suggestion, setSuggestion] = useState<string | null>(null);
  const [suggesting, setSuggesting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reset = useCallback(() => {
    setFile(null);
    setDiscipline("");
    setSuggestion(null);
    setError(null);
    if (input.current) input.current.value = "";
  }, []);

  const choose = useCallback(
    (f: File | null) => {
      reset();
      if (!f) return;
      const problem = uploadProblem(f);
      if (problem) {
        setError(problem);
        return;
      }
      setFile(f);
      setSuggesting(true);
      api
        .suggestDiscipline(projectId, f.name)
        .then((s) => {
          if (s.discipline) setDiscipline(s.discipline);
          setSuggestion(s.reason || null);
        })
        .catch(() => setSuggestion(null))
        .finally(() => setSuggesting(false));
    },
    [projectId, reset],
  );

  const pick = useCallback(() => input.current?.click(), []);

  const start = () => {
    if (!file || !discipline) return;
    const chosen = file;
    const disc = discipline;
    reset();
    void runDocumentFlow({
      projectId,
      label: chosen.name,
      queryClient,
      register: async (setStage) => {
        setStage("uploading");
        const up = await api.upload(chosen);
        setStage("registering");
        return api.registerDocument(projectId, up.blob_url, up.file_name, disc);
      },
    });
  };

  const element = (
    <>
      <input ref={input} type="file" accept="application/pdf,.pdf" className="sr-only" tabIndex={-1} aria-hidden onChange={(e) => choose(e.target.files?.[0] ?? null)} />
      <Dialog open={!!file || !!error} title="Upload a drawing set" onClose={reset}>
        {error ? (
          <>
            <ErrorText>{error}</ErrorText>
            <div className="mt-5 flex justify-end gap-2">
              <Button size="md" variant="ghost" onClick={reset}>
                Close
              </Button>
              <Button size="md" variant="primary" onClick={pick}>
                Choose another file
              </Button>
            </div>
          </>
        ) : file ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              start();
            }}
          >
            <div className="flex items-center gap-3 rounded-card bg-surface-2 px-3 py-2.5">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-control bg-surface text-muted shadow-[0_0_0_1px_var(--rule)]">
                <Icon.File />
              </span>
              <span className="min-w-0">
                <span className="block truncate text-[14px] font-medium">{file.name}</span>
                <span className="block text-[13px] text-muted tabular-nums">{formatBytes(file.size)}</span>
              </span>
            </div>
            <div className="mt-4">
              <Label htmlFor="upload-discipline">Discipline</Label>
              <Select id="upload-discipline" required value={discipline} onChange={(e) => setDiscipline(e.target.value as Discipline)}>
                <option value="" disabled>
                  Choose architectural or structural
                </option>
                <option value="architectural">Architectural</option>
                <option value="structural">Structural</option>
              </Select>
              <p className="mt-2 flex min-h-[22px] flex-wrap items-center gap-1.5 text-[13px] text-muted">
                {suggesting ? (
                  <>
                    <Spinner className="size-3" /> Suggesting from the file name
                  </>
                ) : suggestion ? (
                  <>
                    <Chip tone="accent">Suggested</Chip> {suggestion}
                  </>
                ) : (
                  "Could not tell from the file name. Choose one."
                )}
              </p>
            </div>
            <p className="mt-3 text-[13px] leading-relaxed text-muted">Each page becomes a sheet. A sheet number that already exists is stored as a new revision, and the older one is kept.</p>
            <div className="mt-5 flex justify-end gap-2">
              <Button size="md" variant="ghost" onClick={reset}>
                Cancel
              </Button>
              <Button type="submit" size="md" variant="primary" disabled={!discipline}>
                Upload and read
              </Button>
            </div>
          </form>
        ) : null}
      </Dialog>
    </>
  );

  return { pick, choose, element };
}

const STAGE_TEXT: Record<UploadJob["stage"], string> = {
  uploading: "Uploading the file",
  registering: "Checking the PDF",
  reading: "Reading pages",
  linking: "Linking sheets and checking other disciplines",
  done: "Done",
  failed: "Stopped",
};

/** Progress cards for uploads in this session. */
export function UploadJobs() {
  const uploads = useSession((s) => s.uploads);
  const dismiss = useSession((s) => s.dismissUpload);
  if (!uploads.length) return null;
  return (
    <ul className="space-y-2">
      {uploads.map((job) => {
        const busy = job.stage !== "done" && job.stage !== "failed";
        return (
          <li key={job.id} className="rounded-card border border-rule bg-surface px-3 py-2.5">
            <div className="flex items-start gap-2">
              <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center">
                {busy ? <Spinner className="size-3.5 text-accent" /> : job.stage === "done" ? <Icon.Check size={14} className="text-ok" strokeWidth={2} /> : <Icon.Warning size={14} className="text-danger" />}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[13px] font-medium" title={job.label}>
                  {job.label}
                </span>
                <span className="flex items-center justify-between gap-2 text-[12px] text-muted">
                  <span>{STAGE_TEXT[job.stage]}</span>
                  {job.stage === "reading" ? (
                    <span className="tabular-nums">
                      {job.done} of {job.total}
                    </span>
                  ) : null}
                </span>
              </span>
              {!busy ? (
                <IconButton label="Dismiss" size={28} className="-mt-1 -mr-1.5" onClick={() => dismiss(job.id)}>
                  <Icon.Close size={14} />
                </IconButton>
              ) : null}
            </div>
            {job.stage === "reading" ? <ProgressBar className="mt-2" value={job.done} max={job.total} label={`Reading ${job.label}`} /> : null}
            {job.message ? job.stage === "failed" ? <ErrorText className="mt-2">{job.message}</ErrorText> : <p className="mt-1.5 pl-6 text-[12px] leading-snug text-muted">{job.message}</p> : null}
          </li>
        );
      })}
    </ul>
  );
}
