"use client";
/**
 * Sheets list, shown in the top bar's sheet menu (docs/ui-redesign-v3.md
 * section 2): the set grouped by discipline, each sheet a row with its
 * preview, number, title, revision, open-issue count and reading status, and
 * Upload PDF at the top. Clicking a row opens the sheet on the canvas.
 *
 * A card's details hold what was found on the sheet (R2.8), warnings, the
 * title block correction form when fields are missing (R2.7), the
 * confirmation for a same-or-earlier revision (R10.6) and the retry for a
 * page that failed to read.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { api } from "@/lib/api/client";
import { qk, useFindings } from "@/lib/api/hooks";
import type {
  FindingOut,
  ProjectDetail,
  SheetOut,
  SheetRevisionOut,
} from "@/lib/api/types";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { Icon } from "@/components/ui/icons";
import { IconButton, Menu, MenuItem } from "@/components/ui/overlays";
import {
  Button,
  Chip,
  cn,
  CountBadge,
  EmptyState,
  ErrorText,
  Input,
  Label,
  SectionTitle,
  Spinner,
} from "@/components/ui/primitives";
import {
  DISCIPLINE_LABEL,
  currentRevision,
  elementCountSummary,
  groupSheets,
  sheetTitle,
} from "./project-utils";
import { SheetThumb } from "./SheetThumb";
import { UploadJobs } from "./UploadDrawings";
import { errorMessage } from "./upload-flow";

const THUMB_WIDTH = 88; // a compact row thumbnail; A1 landscape is about 88 x 62
const CARD_LIST = "space-y-0.5";

/** Open a sheet revision on the canvas, then tell the menu it can close. */
function useOpenSheet(onOpened?: () => void) {
  return (id: string) => {
    const s = useCanvasStore.getState();
    s.setActiveSheet(id);
    s.focus(id, null);
    onOpened?.();
  };
}

/**
 * Count the open issues that point at each sheet revision.
 *
 * Returns:
 *     Sheet revision id -> number of open issues with evidence on it. Low
 *     confidence issues count only when they are shown.
 */
export function openIssuesByRevision(
  findings: FindingOut[],
  showLowConfidence: boolean,
): Map<string, number> {
  const out = new Map<string, number>();
  for (const f of findings) {
    if (f.status !== "open" || (f.low_confidence && !showLowConfidence))
      continue;
    for (const id of new Set(f.evidence.map((e) => e.sheet_revision_id)))
      out.set(id, (out.get(id) ?? 0) + 1);
  }
  return out;
}

function RetryButton({
  revision,
  projectId,
}: {
  revision: SheetRevisionOut;
  projectId: string;
}) {
  const queryClient = useQueryClient();
  const retry = useMutation({
    mutationFn: () => api.ingest(revision.id),
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: qk.project(projectId) }),
  });
  return (
    <div>
      <Button size="xs" busy={retry.isPending} onClick={() => retry.mutate()}>
        <Icon.Retry size={13} />
        Retry reading
      </Button>
      <ErrorText className="mt-2">
        {retry.error ? errorMessage(retry.error) : null}
      </ErrorText>
    </div>
  );
}

function TitleBlockForm({
  revision,
  projectId,
}: {
  revision: SheetRevisionOut;
  projectId: string;
}) {
  const queryClient = useQueryClient();
  const scaleView = revision.views.find((v) => v.scale_denominator);
  const [fields, setFields] = useState({
    sheet_number: revision.sheet_number ?? "",
    title: revision.title ?? "",
    revision: revision.revision ?? "",
    scale: scaleView?.scale_denominator
      ? `1:${scaleView.scale_denominator}`
      : "",
  });
  const save = useMutation({
    mutationFn: () => {
      const title_fields: Record<string, string> = {};
      for (const [k, v] of Object.entries(fields))
        if (v.trim()) title_fields[k] = v.trim();
      return api.patchSheetRevision(revision.id, { title_fields });
    },
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: qk.project(projectId) }),
  });
  const id = (k: string) => `tb-${revision.id}-${k}`;
  return (
    <form
      className="rounded-control bg-warn-soft p-2.5"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <p className="text-[13px] leading-snug text-ink">
        {Object.values(fields).every((v) => v.trim())
          ? "Check these values against the title block, then save to confirm them."
          : "The reader could not find every title block field. Type the missing values."}
      </p>
      <div className="mt-2.5 grid grid-cols-2 gap-2">
        {(
          [
            ["sheet_number", "Sheet number", "A-101"],
            ["revision", "Revision", "B"],
            ["title", "Title", "Ground floor plan"],
            ["scale", "Scale", "1:100"],
          ] as const
        ).map(([k, label, ph]) => (
          <div key={k} className={k === "title" ? "col-span-2" : undefined}>
            <Label htmlFor={id(k)} className="mb-1 text-[12px]">
              {label}
            </Label>
            <Input
              id={id(k)}
              placeholder={`e.g. ${ph}`}
              value={fields[k]}
              onChange={(e) =>
                setFields((f) => ({ ...f, [k]: e.target.value }))
              }
              className="h-8 text-[13px]"
            />
          </div>
        ))}
      </div>
      <p className="mt-2 text-[12px] text-muted">
        A scale like 1:100 also sets true scale.
      </p>
      <Button
        type="submit"
        size="xs"
        variant="primary"
        busy={save.isPending}
        className="mt-2"
      >
        Save title block
      </Button>
      <ErrorText className="mt-2">
        {save.error ? errorMessage(save.error) : null}
      </ErrorText>
    </form>
  );
}

function ConflictConfirm({
  revision,
  sheet,
  projectId,
}: {
  revision: SheetRevisionOut;
  sheet: SheetOut | null;
  projectId: string;
}) {
  const queryClient = useQueryClient();
  const current = sheet ? currentRevision(sheet) : null;
  const confirm = useMutation({
    mutationFn: () =>
      api.patchSheetRevision(revision.id, { confirm_revision: true }),
    onSuccess: (r) => {
      useCanvasStore
        .getState()
        .pushEvent({
          kind: "revision",
          detail: `Confirmed ${r.sheet_number ?? "sheet"} rev ${r.revision ?? "?"} as current`,
        });
      return queryClient.invalidateQueries({ queryKey: qk.project(projectId) });
    },
  });
  return (
    <div className="rounded-control bg-warn-soft p-2.5">
      <p className="text-[13px] leading-snug">
        This upload is revision{" "}
        <strong className="font-semibold">
          {revision.revision ?? "(none)"}
        </strong>
        , the same as or earlier than the stored revision{" "}
        <strong className="font-semibold">{current?.revision ?? "?"}</strong>.
        It is kept but not shown as current.
      </p>
      <Button
        size="xs"
        variant="primary"
        busy={confirm.isPending}
        className="mt-2"
        onClick={() => confirm.mutate()}
      >
        Make it the current revision
      </Button>
      <ErrorText className="mt-2">
        {confirm.error ? errorMessage(confirm.error) : null}
      </ErrorText>
    </div>
  );
}

function RevisionDetails({
  revision,
  sheet,
  projectId,
}: {
  revision: SheetRevisionOut;
  sheet: SheetOut | null;
  projectId: string;
}) {
  const counts = elementCountSummary(revision.element_counts, 8);
  const warnings = revision.warnings.filter(
    (w) => w.code !== "needs_confirmation",
  );
  return (
    <div className="space-y-2 text-[13px] leading-snug">
      {revision.status === "failed" || revision.status === "unsupported" ? (
        <div className="space-y-2">
          <p
            className={
              revision.status === "failed" ? "text-danger" : "text-warn"
            }
          >
            {revision.status_reason ??
              (revision.status === "failed"
                ? "Reading failed."
                : "Not supported: no text layer. The sheet is still shown.")}
          </p>
          {revision.status === "failed" ? (
            <RetryButton revision={revision} projectId={projectId} />
          ) : null}
        </div>
      ) : null}
      {revision.status === "ready" ? (
        <p className="text-muted">
          {counts
            ? `Found ${counts}.`
            : "No elements were found on this sheet."}
        </p>
      ) : null}
      {warnings.length ? (
        <ul className="space-y-1.5">
          {warnings.map((w, i) => (
            <li key={`${w.code}-${i}`} className="flex gap-1.5 text-warn">
              <Icon.Warning size={13} className="mt-px shrink-0" />
              <span>{w.message}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {revision.needs_confirmation ? (
        <TitleBlockForm
          key={revision.id}
          revision={revision}
          projectId={projectId}
        />
      ) : null}
      {revision.revision_conflict ? (
        <ConflictConfirm
          revision={revision}
          sheet={sheet}
          projectId={projectId}
        />
      ) : null}
    </div>
  );
}

function StatusChip({ revision }: { revision: SheetRevisionOut }) {
  switch (revision.status) {
    case "waiting":
      return <Chip title="Waiting to be read">Waiting</Chip>;
    case "reading":
      return (
        <Chip
          tone="accent"
          title="The reader is extracting text, lines and elements"
        >
          <Spinner className="size-2.5" />
          Reading
        </Chip>
      );
    case "failed":
      return (
        <Chip tone="danger" title={revision.status_reason ?? "Reading failed"}>
          Failed
        </Chip>
      );
    case "unsupported":
      return (
        <Chip
          tone="warn"
          title={
            revision.status_reason ?? "Not supported: no text layer"
          }
        >
          Not supported
        </Chip>
      );
    default:
      return null;
  }
}

function SheetCard({
  sheet,
  projectId,
  openIssues,
  onOpened,
}: {
  sheet: SheetOut;
  projectId: string;
  openIssues: Map<string, number>;
  onOpened?: () => void;
}) {
  const openSheet = useOpenSheet(onOpened);
  const active = useCanvasStore((s) => s.activeSheetRevisionId);
  const current = currentRevision(sheet);
  const shown = sheet.revisions.find((r) => r.id === active) ?? current;
  const attention = sheet.revisions.some(
    (r) => r.needs_confirmation || r.revision_conflict || r.status === "failed",
  );
  const [open, setOpen] = useState(false);
  if (!shown) return null;
  const isActive = sheet.revisions.some((r) => r.id === active);
  const issues = openIssues.get(shown.id) ?? 0;
  const warnings = shown.warnings.filter(
    (w) => w.code !== "needs_confirmation",
  ).length;
  const title = sheetTitle(sheet.title || shown.title) || "Untitled";

  return (
    <li
      className={cn(
        "rounded-card p-2 transition-colors duration-100",
        isActive ? "bg-accent-soft" : "hover:bg-surface-2",
      )}
    >
      {/* A compact row (thumbnail beside the text) so a 40-sheet set stays scannable. */}
      <div className="flex items-start gap-3">
        <button
          type="button"
          onClick={() => openSheet(shown.id)}
          aria-current={isActive ? "true" : undefined}
          aria-label={`Open ${sheet.sheet_number} ${title}`}
          className="relative block shrink-0 rounded-control"
        >
          <SheetThumb
            revision={shown}
            width={THUMB_WIDTH}
            className={
              isActive
                ? "!border-accent shadow-[0_0_0_1px_var(--accent)]"
                : undefined
            }
          />
          {/* Open issues sit on the preview's corner, like a notification count, so the title keeps its room. */}
          {issues ? (
            <span className="absolute -top-1.5 -right-1.5 rounded-full ring-2 ring-surface">
              <CountBadge
                count={issues}
                colour="var(--markup)"
                className="h-5 min-w-5 px-1.5 text-[12px]"
                label={`${issues} open ${issues === 1 ? "issue" : "issues"}`}
              />
            </span>
          ) : null}
        </button>
        <div className="min-w-0 flex-1">
          <div className="flex items-start gap-1">
            <button
              type="button"
              onClick={() => openSheet(shown.id)}
              tabIndex={-1}
              className="flex min-w-0 flex-1 flex-col pt-0.5 text-left"
            >
              <span
                className={cn(
                  "text-[15px] leading-5 font-semibold tabular-nums",
                  isActive ? "text-accent" : "text-ink",
                )}
              >
                {sheet.sheet_number}
              </span>
              <span
                className="line-clamp-2 text-[14px] leading-5 text-muted [overflow-wrap:anywhere]"
                title={title}
              >
                {title}
              </span>
            </button>
            <IconButton
              label={
                open
                  ? "Hide details"
                  : warnings
                    ? `Details, ${warnings} ${warnings === 1 ? "warning" : "warnings"}`
                    : "Details"
              }
              size={28}
              active={open}
              aria-expanded={open}
              onClick={() => setOpen((o) => !o)}
              className={
                warnings && !open ? "text-warn hover:text-warn" : undefined
              }
            >
              {warnings && !open ? (
                <Icon.Warning size={14} />
              ) : (
                <Icon.Info size={14} />
              )}
            </IconButton>
          </div>
          <div className="flex min-h-6 flex-wrap items-center gap-1.5 pt-0.5">
            {sheet.revisions.length > 1 ? (
              <Menu
                label={`Revision of ${sheet.sheet_number} to show`}
                trigger={(props) => (
                  <button
                    {...props}
                    type="button"
                    className="inline-flex h-6 items-center gap-1 rounded-full bg-sunken pr-1.5 pl-2 text-[12px] font-medium whitespace-nowrap text-ink tabular-nums transition-colors hover:bg-rule"
                  >
                    Rev {shown.revision ?? "–"}
                    <Icon.ChevronDown size={11} className="text-muted" />
                  </button>
                )}
              >
                {[...sheet.revisions].reverse().map((r) => (
                  <MenuItem
                    key={r.id}
                    checked={r.id === shown.id}
                    description={
                      r.id === current?.id
                        ? "Current"
                        : r.revision_conflict
                          ? "Waiting for confirmation"
                          : undefined
                    }
                    onSelect={() => openSheet(r.id)}
                  >
                    Rev {r.revision ?? "–"}
                  </MenuItem>
                ))}
              </Menu>
            ) : (
              <span className="text-[12px] text-muted tabular-nums">
                {shown.revision ? `Rev ${shown.revision}` : "No revision"}
              </span>
            )}
            {shown.id !== current?.id ? (
              <Chip tone="warn">Not current</Chip>
            ) : null}
            <StatusChip revision={shown} />
            {attention ? (
              <button
                type="button"
                aria-expanded={open}
                onClick={() => setOpen((o) => !o)}
                className="inline-flex h-6 items-center gap-1 rounded-full bg-warn-soft pr-1.5 pl-2 text-[12px] font-medium whitespace-nowrap text-warn transition-[filter] hover:brightness-95"
              >
                Needs confirmation
                <Icon.ChevronDown
                  size={11}
                  className={cn("transition-transform", open && "rotate-180")}
                />
              </button>
            ) : null}
          </div>
        </div>
      </div>
      {open ? (
        <div className="px-1.5 pt-2 pb-1.5">
          <RevisionDetails
            revision={shown}
            sheet={sheet}
            projectId={projectId}
          />
          {sheet.revisions
            .filter(
              (r) =>
                r.id !== shown.id &&
                (r.revision_conflict ||
                  r.needs_confirmation ||
                  r.status === "failed"),
            )
            .map((r) => (
              <div key={r.id} className="mt-2 border-t border-rule pt-2">
                <p className="mb-1.5 text-[12px] font-medium text-muted">
                  Rev {r.revision ?? "–"}
                </p>
                <RevisionDetails
                  revision={r}
                  sheet={sheet}
                  projectId={projectId}
                />
              </div>
            ))}
        </div>
      ) : null}
    </li>
  );
}

function PendingCard({
  revision,
  project,
  onOpened,
}: {
  revision: SheetRevisionOut;
  project: ProjectDetail;
  onOpened?: () => void;
}) {
  const openSheet = useOpenSheet(onOpened);
  const doc = project.documents.find((d) => d.id === revision.document_id);
  const reading =
    revision.status === "waiting" || revision.status === "reading";
  return (
    <li className="rounded-card p-1.5">
      <div className="flex items-start gap-2.5">
        <button
          type="button"
          disabled={reading}
          onClick={() => openSheet(revision.id)}
          className="block shrink-0 rounded-control disabled:cursor-default"
          aria-label={`Open page ${revision.page_index + 1}`}
        >
          <SheetThumb
            revision={revision}
            width={THUMB_WIDTH}
            className={reading ? "opacity-60" : undefined}
          />
        </button>
        <div className="min-w-0 flex-1">
          <p className="text-[14px] leading-5 font-semibold text-ink">
            Page {revision.page_index + 1}
          </p>
          <p
            className="truncate text-[13px] leading-[18px] text-muted"
            title={doc?.file_name}
          >
            {doc?.file_name ?? "An uploaded file"}
          </p>
          <div className="pt-0.5">
            <StatusChip revision={revision} />
          </div>
        </div>
      </div>
      {!reading ? (
        <div className="px-1.5 pt-2 pb-1">
          <RevisionDetails
            revision={revision}
            sheet={null}
            projectId={project.project.id}
          />
        </div>
      ) : null}
    </li>
  );
}

export function SheetsPanel({
  project,
  onUpload,
  onOpened,
}: {
  project: ProjectDetail;
  onUpload: () => void;
  /** Called after a sheet is opened, e.g. to close the menu the list sits in. */
  onOpened?: () => void;
}) {
  const projectId = project.project.id;
  const findings = useFindings(projectId);
  const showLow = useCanvasStore((s) => s.showLowConfidence);
  const openIssues = useMemo(
    () => openIssuesByRevision(findings.data ?? [], showLow),
    [findings.data, showLow],
  );
  const groups = groupSheets(project.sheets);
  const pending = project.unassigned_revisions;
  // Pages the reader refused are not "being read": say so, or the list looks stuck.
  const allUnsupported = pending.length > 0 && pending.every((r) => r.status === "unsupported");
  const empty = groups.length === 0 && pending.length === 0;

  return (
    <div className="px-2 pt-2 pb-3">
      <div className="flex items-center justify-between gap-3 px-2 pt-1 pb-2">
        <p className="text-[14px] text-muted">
          {project.sheets.length} {project.sheets.length === 1 ? "sheet" : "sheets"}. Drop a PDF on the drawing to add more.
        </p>
        <Button variant="secondary" size="sm" onClick={onUpload}>
          <Icon.Upload size={16} />
          Upload PDF
        </Button>
      </div>

      <div className="mt-1 px-1 empty:hidden">
        <UploadJobs />
      </div>

      {empty ? (
        <EmptyState
          icon={<Icon.Sheets />}
          title="No sheets yet"
          className="px-2"
        >
          Upload the architectural and structural PDF sets you already have.
          Each page becomes a sheet at true scale.
        </EmptyState>
      ) : null}

      {pending.length ? (
        <section className="mt-3">
          <SectionTitle className="px-2">
            {allUnsupported ? `Not supported (${pending.length})` : `Being read (${pending.length})`}
          </SectionTitle>
          <ul className={CARD_LIST}>
            {pending.map((r) => (
              <PendingCard key={r.id} revision={r} project={project} onOpened={onOpened} />
            ))}
          </ul>
        </section>
      ) : null}

      {groups.map((g) => (
        <section key={g.discipline} className="mt-3">
          <SectionTitle className="px-2">
            {DISCIPLINE_LABEL[g.discipline]}{" "}
            <span className="ml-1 text-faint tabular-nums">
              {g.sheets.length}
            </span>
          </SectionTitle>
          <ul className={CARD_LIST}>
            {g.sheets.map((s) => (
              <SheetCard
                key={s.id}
                sheet={s}
                projectId={projectId}
                openIssues={openIssues}
                onOpened={onOpened}
              />
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
