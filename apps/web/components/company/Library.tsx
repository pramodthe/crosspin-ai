"use client";
/**
 * Pieces both tabs of Company knowledge use (docs/company-knowledge-v2.md
 * section 1): the drop zone, which adds files to one group (requirements or
 * past reviews), many at once, after the person confirms the practice may
 * use them; a file's row, with its progress while it is read (Queued,
 * Reading, Finding checks or Learning from comments, Ready), what it gave
 * once ready, an optional list that unfolds under it, and delete with a
 * confirm that says what goes and what stays. A failed file says why and can
 * be tried again.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type DragEvent, type ReactNode } from "react";
import { api } from "@/lib/api/client";
import { qk } from "@/lib/api/hooks";
import type { CompanyDocumentGroup, CompanyLibraryDocument } from "@/lib/api/types";
import { Skeleton } from "@/components/dashboard/parts";
import { formatDay } from "@/components/panels/project-utils";
import { errorMessage } from "@/components/panels/upload-flow";
import { Dialog } from "@/components/ui/dialog";
import { Icon } from "@/components/ui/icons";
import { IconButton, Tooltip } from "@/components/ui/overlays";
import { Button, Checkbox, cn, ErrorText, Spinner } from "@/components/ui/primitives";
import { ACCEPT_ATTRIBUTE, deleteConsequences, documentGroup, GROUP_KIND, isTruncated, isWorking, statusLine, statusSteps } from "./library-model";
import { FileBadge, KindIcon } from "./parts";
import { sortDropped, uploadCompanyFiles, type PendingUpload } from "./upload-queue";

/** Refresh everything a change to company knowledge can move: the files, what they gave, the problems, the project switches and rules. */
export function useCompanyInvalidation(workspaceId: string) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: qk.company(workspaceId) });
    void queryClient.invalidateQueries({ queryKey: qk.allCompanyLearned() });
    void queryClient.invalidateQueries({ queryKey: ["projectCompanySources"] });
    void queryClient.invalidateQueries({ queryKey: ["ruleLists"] });
    void queryClient.invalidateQueries({ queryKey: qk.workspaceDocuments(workspaceId) });
    void queryClient.invalidateQueries({ queryKey: ["knowledgeStats"] });
  };
}

// ---------------------------------------------------------------------------
// Drop zone and tray
// ---------------------------------------------------------------------------

/** What each group's drop zone says (docs/company-knowledge-v2.md section 1). */
export const DROP_COPY: Record<CompanyDocumentGroup, { title: string; body: string }> = {
  requirements: {
    title: "Drop requirement documents",
    body: "A certifier's requirements, your office checklist, drafting standards, specifications. PDF, Word, text, Markdown, Excel or CSV.",
  },
  past_reviews: {
    title: "Drop past reviews",
    body: "Marked-up PDFs from certifiers, engineers, builders or clients, review letters, RFI and comment registers.",
  },
};

interface Staged {
  key: string;
  file: File;
}

let keySeq = 0;
const nextKey = () => `up-${++keySeq}`;

/**
 * Add files to one group. Dropped files wait in a tray until the person
 * confirms the practice may use them, then upload a few at a time; each
 * becomes a row that shows its progress.
 */
export function DropZone({ workspaceId, group, compact }: { workspaceId: string; group: CompanyDocumentGroup; compact: boolean }) {
  const invalidate = useCompanyInvalidation(workspaceId);
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [staged, setStaged] = useState<Staged[]>([]);
  const [rejected, setRejected] = useState<{ name: string; reason: string }[]>([]);
  const [rights, setRights] = useState(false);
  const [moving, setMoving] = useState<PendingUpload[]>([]);
  const copy = DROP_COPY[group];

  const take = (list: FileList | File[] | null) => {
    const files = Array.from(list ?? []);
    if (!files.length) return;
    const { accepted, rejected: bad } = sortDropped(files);
    setRejected(bad);
    setStaged((prev) => {
      const have = new Set(prev.map((s) => `${s.file.name}|${s.file.size}`));
      return [...prev, ...accepted.filter((f) => !have.has(`${f.name}|${f.size}`)).map((file) => ({ key: nextKey(), file }))];
    });
  };

  const add = useMutation({
    mutationFn: async (batch: Staged[]) => {
      setMoving(batch.map((s) => ({ key: s.key, name: s.file.name, size: s.file.size, phase: "waiting", error: null, documentId: null })));
      const result = await uploadCompanyFiles(
        batch.map((s) => ({ key: s.key, file: s.file })),
        GROUP_KIND[group],
        {
          upload: (f) => api.upload(f),
          register: (url, name, kind) => api.addCompanyDocument(workspaceId, url, name, kind),
          onChange: (key, patch) => {
            setMoving((list) => list.map((m) => (m.key === key ? { ...m, ...patch } : m)));
            if (patch.phase === "added") invalidate();
          },
          describeError: errorMessage,
        },
      );
      return result.failed;
    },
    onSuccess: (failed) => {
      // Files that made it leave the tray; failed ones stay there to try again.
      setStaged((prev) => prev.filter((s) => failed.some((f) => f.key === s.key)));
      setMoving((list) => list.filter((m) => m.phase === "failed"));
      invalidate();
    },
  });

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    take(e.dataTransfer.files);
  };
  const busy = add.isPending;
  const failedNow = moving.filter((m) => m.phase === "failed");
  // Smaller once there are files or files wait in the tray, so the list stays in view.
  const small = compact || staged.length > 0;

  return (
    <section aria-label={copy.title}>
      <div
        onDragOver={(e) => {
          e.preventDefault();
          if (!over) setOver(true);
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false);
        }}
        onDrop={onDrop}
        className={cn(
          "relative flex rounded-float border-2 border-dashed transition-colors",
          small ? "flex-col items-start gap-4 px-5 py-5 sm:flex-row sm:items-center" : "flex-col items-center px-6 py-12 text-center sm:py-14",
          over ? "border-accent bg-accent-soft" : "border-rule-strong bg-surface-2/60 hover:border-faint",
        )}
      >
        <span className={cn("flex shrink-0 items-center justify-center rounded-full bg-surface text-accent shadow-float", small ? "size-11" : "size-14")}>
          <Icon.CloudUpload size={small ? 22 : 26} />
        </span>
        <div className={cn("min-w-0", small ? "flex-1" : "mt-4")}>
          <p className={cn("font-semibold text-ink", small ? "text-[17px] leading-6" : "text-[20px] leading-7")}>{over ? "Drop to add them" : copy.title}</p>
          <p className={cn("mt-1 text-[15px] leading-relaxed text-muted", !small && "mx-auto max-w-[56ch]")}>{copy.body}</p>
        </div>
        <Button variant="secondary" size="md" className={cn("shrink-0", !small && "mt-5")} onClick={() => input.current?.click()}>
          <Icon.Upload size={18} />
          Choose files
        </Button>
        <input
          ref={input}
          type="file"
          multiple
          accept={ACCEPT_ATTRIBUTE}
          className="sr-only"
          tabIndex={-1}
          aria-hidden
          onChange={(e) => {
            take(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      {rejected.length ? (
        <ul className="mt-3 space-y-1.5" aria-label="Files that cannot be added">
          {rejected.map((r) => (
            <li key={r.name} className="flex gap-2 rounded-control bg-warn-soft px-3.5 py-2.5 text-[14px] leading-snug text-warn">
              <Icon.Warning size={16} className="mt-0.5 shrink-0" />
              <span className="min-w-0">{r.reason}</span>
            </li>
          ))}
        </ul>
      ) : null}

      {staged.length ? (
        <div className="mt-4 rounded-float border border-rule bg-surface shadow-float">
          <div className="flex items-center justify-between gap-3 border-b border-rule px-5 py-3">
            <h3 className="label-caps">Ready to add</h3>
            <span className="text-[14px] text-muted tabular-nums">
              {staged.length} {staged.length === 1 ? "file" : "files"}
            </span>
          </div>
          <ul>
            {staged.map((s) => {
              const m = moving.find((x) => x.key === s.key);
              return (
                <li key={s.key} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-rule px-5 py-3 last:border-b-0">
                  <span className="flex min-w-0 flex-1 basis-[200px] items-center gap-2">
                    <span className="min-w-0 truncate text-[15px] font-medium text-ink" title={s.file.name}>
                      {s.file.name}
                    </span>
                    <FileBadge fileName={s.file.name} />
                  </span>
                  {m && m.phase !== "waiting" && m.phase !== "failed" ? (
                    <span className="flex items-center gap-2 text-[14px] text-muted">
                      <Spinner /> {m.phase === "uploading" ? "Uploading" : m.phase === "adding" ? "Adding" : "Added"}
                    </span>
                  ) : (
                    <IconButton label={`Remove ${s.file.name}`} size={32} disabled={busy} onClick={() => setStaged((prev) => prev.filter((x) => x.key !== s.key))}>
                      <Icon.Close size={18} />
                    </IconButton>
                  )}
                  {m?.phase === "failed" ? <ErrorText className="basis-full">{m.error}</ErrorText> : null}
                </li>
              );
            })}
          </ul>
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 border-t border-rule bg-surface-2 px-5 py-4 [border-bottom-left-radius:inherit] [border-bottom-right-radius:inherit]">
            <div className="min-w-0 flex-1 basis-[260px]">
              <Checkbox checked={rights} onChange={setRights} disabled={busy} label="The practice has the right to use these files. Every project in this workspace will be able to use them." />
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Button variant="ghost" size="md" disabled={busy} onClick={() => setStaged([])}>
                Clear
              </Button>
              <Button variant="primary" size="md" disabled={!rights} busy={busy} onClick={() => add.mutate(staged)}>
                {busy ? null : <Icon.Plus size={18} />}
                {failedNow.length && !busy ? "Try again" : `Add ${staged.length === 1 ? "1 file" : `${staged.length} files`}`}
              </Button>
            </div>
          </div>
        </div>
      ) : null}
      <ErrorText className="mt-3">{add.error ? errorMessage(add.error) : null}</ErrorText>
    </section>
  );
}

// ---------------------------------------------------------------------------
// One file
// ---------------------------------------------------------------------------

function StatusTrack({ doc }: { doc: CompanyLibraryDocument }) {
  const s = statusLine(doc);
  const steps = statusSteps(documentGroup(doc));
  return (
    <div className="mt-2" aria-live="polite">
      <p className="flex items-center gap-2 text-[14px] text-ink">
        <Spinner className="text-accent" />
        <span className="font-medium">{s.label}</span>
        {s.detail ? <span className="text-muted">{s.detail}</span> : null}
      </p>
      <ol className="mt-2 flex max-w-[460px] items-center gap-1.5" aria-label={`Step ${s.step + 1} of ${steps.length}: ${s.label}`}>
        {steps.map((step, i) => (
          <li key={step.status} className="flex min-w-0 flex-1 flex-col gap-1">
            <span className="h-1 overflow-hidden rounded-full bg-sunken">
              <span
                className={cn("block h-full rounded-full bg-accent transition-[width] duration-500", i === s.step && "drc-pulse")}
                style={{ width: i < s.step ? "100%" : i === s.step ? `${Math.max(18, Math.round((s.fraction ?? 0.35) * 100))}%` : "0%" }}
              />
            </span>
            <span className={cn("hidden truncate text-[12px] sm:block", i <= s.step ? "text-muted" : "text-faint")}>{step.label}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function DeleteDialog({ doc, open, onClose, workspaceId }: { doc: CompanyLibraryDocument; open: boolean; onClose: () => void; workspaceId: string }) {
  const invalidate = useCompanyInvalidation(workspaceId);
  const remove = useMutation({
    mutationFn: () => api.deleteCompanyDocument(doc.id),
    onSuccess: () => {
      invalidate();
      onClose();
    },
  });
  const { goes, stays } = deleteConsequences(doc);
  return (
    <Dialog open={open} title={`Delete ${doc.file_name}?`} description="The Company agent stops using it in every project." onClose={onClose} className="max-w-[500px]">
      <h3 className="label-caps">What goes</h3>
      <ul className="mt-2 list-disc space-y-1.5 pl-5 text-[15px] leading-snug text-ink marker:text-faint">
        {goes.map((g) => (
          <li key={g}>{g}</li>
        ))}
      </ul>
      <h3 className="label-caps mt-4">What stays</h3>
      <ul className="mt-2 list-disc space-y-1.5 pl-5 text-[15px] leading-snug text-muted marker:text-faint">
        {stays.map((g) => (
          <li key={g}>{g}</li>
        ))}
      </ul>
      <ErrorText className="mt-4">{remove.error ? errorMessage(remove.error) : null}</ErrorText>
      <div className="mt-6 flex justify-end gap-2">
        <Button size="md" variant="ghost" onClick={onClose}>
          Keep it
        </Button>
        <Button size="md" variant="danger" busy={remove.isPending} onClick={() => remove.mutate()}>
          <Icon.Delete size={18} />
          Delete file
        </Button>
      </div>
    </Dialog>
  );
}

export interface FileRowProps {
  doc: CompanyLibraryDocument;
  workspaceId: string;
  /** What the file gave once ready, e.g. ["12 checks found, 10 on", "Used in 3 projects"]. */
  facts: string[];
  /** Opens the file's text in the source reader; the name is a link when given. */
  onRead?: () => void;
  /** The unfolding list: its button label (e.g. "Show the 12 checks") and content. Null for none. */
  more?: { label: string; content: ReactNode } | null;
}

/** One file of company knowledge, with its progress, what it gave, its unfolding list and delete. */
export function FileRow({ doc, workspaceId, facts, onRead, more }: FileRowProps) {
  const invalidate = useCompanyInvalidation(workspaceId);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [open, setOpen] = useState(false);
  const retry = useMutation({ mutationFn: () => api.retryCompanyDocument(doc.id), onSettled: invalidate });
  const working = isWorking(doc) || retry.isPending;
  const ready = doc.status === "ready";
  const failed = doc.status === "failed" && !retry.isPending;
  const panelId = `file-more-${doc.id}`;

  return (
    <li className="border-b border-rule last:border-b-0">
      <div className="flex items-start gap-x-4 px-5 py-4">
        <span className={cn("flex size-10 shrink-0 items-center justify-center rounded-control", failed ? "bg-danger-soft text-danger" : "bg-sunken text-muted")}>
          <KindIcon kind={doc.kind} size={20} />
        </span>
        <div className="min-w-0 flex-1">
          <p className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            {onRead && ready ? (
              <button type="button" onClick={onRead} className="min-w-0 truncate text-left text-[16px] leading-6 font-semibold text-ink hover:text-accent hover:underline" title={`Read ${doc.file_name}`}>
                {doc.file_name}
              </button>
            ) : (
              <span className="min-w-0 truncate text-[16px] leading-6 font-semibold text-ink" title={doc.file_name}>
                {doc.file_name}
              </span>
            )}
            <FileBadge fileName={doc.file_name} />
            {doc.project_id ? (
              <span className="inline-flex h-6 max-w-[220px] items-center rounded-full bg-sunken px-2.5 text-[13px] font-medium text-muted">
                <span className="truncate">Only in {doc.project_name ?? "one project"}</span>
              </span>
            ) : null}
            {ready && isTruncated(doc) ? (
              <Tooltip label="A limit stopped the reading early (400 pages, 20,000 rows or the model budget). The rest of the file is not used.">
                <span tabIndex={0} className="inline-flex h-6 items-center gap-1 rounded-full bg-warn-soft px-2.5 text-[13px] font-medium text-warn">
                  <Icon.Info size={13} />
                  Read in part
                </span>
              </Tooltip>
            ) : null}
          </p>

          {working ? (
            <StatusTrack doc={retry.isPending ? { ...doc, status: "queued", progress: null } : doc} />
          ) : failed ? (
            <div className="mt-1.5">
              <p className="text-[15px] leading-snug text-danger">
                <span className="font-medium">Failed.</span> {doc.error || "The file could not be read."}
              </p>
              <Button size="sm" variant="secondary" className="mt-2.5" busy={retry.isPending} onClick={() => retry.mutate()}>
                <Icon.Retry size={16} />
                Try again
              </Button>
            </div>
          ) : (
            <p className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-[15px] leading-6">
              {facts.map((c, i) => (
                <span key={c} className={i === 0 ? "font-medium text-ink" : "text-muted"}>
                  {c}
                </span>
              ))}
              <span className="whitespace-nowrap text-faint">
                Added {formatDay(doc.created_at)}
                {doc.uploaded_by_name ? ` by ${doc.uploaded_by_name}` : ""}
              </span>
            </p>
          )}
          {ready && more ? (
            <button type="button" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen((v) => !v)} className="mt-2 -ml-2 inline-flex h-8 items-center gap-1 rounded-control px-2 text-[14px] font-medium text-accent transition-colors hover:bg-accent-soft">
              <Icon.ChevronRight size={16} className={cn("transition-transform", open && "rotate-90")} />
              {open ? "Hide" : more.label}
            </button>
          ) : null}
          <ErrorText className="mt-2">{retry.error ? errorMessage(retry.error) : null}</ErrorText>
        </div>
        {/* The API refuses deletes while it is still reading the file. */}
        <IconButton label={working ? "Delete it once it has been read" : `Delete ${doc.file_name}`} size={36} disabled={working} onClick={() => setConfirmDelete(true)} className="-mr-2 shrink-0">
          <Icon.Delete size={18} />
        </IconButton>
      </div>
      {ready && more && open ? (
        <div id={panelId} className="border-t border-rule bg-surface-2/50 px-5 py-4 sm:pl-[76px]">
          {more.content}
        </div>
      ) : null}
      <DeleteDialog doc={doc} open={confirmDelete} onClose={() => setConfirmDelete(false)} workspaceId={workspaceId} />
    </li>
  );
}

/** Loading rows while the files are fetched. */
export function FileRowsSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the files" className="mt-10 space-y-3">
      {[0, 1, 2].map((i) => (
        <Skeleton key={i} className="h-16 w-full" />
      ))}
    </div>
  );
}
