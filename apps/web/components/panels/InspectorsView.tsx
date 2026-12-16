"use client";
/**
 * The Inspectors tab: checks that come from a document the practice uploaded.
 *
 * A code, a standard or a checklist has topics (its own headings); each topic
 * becomes one inspector, with its own colour. Choosing a document and pressing
 * Run inspectors sends each inspector over the project's current sheets: the
 * vision model reads each sheet and every finding it submits is verified
 * against the document before it is stored. The panel polls the run once a
 * second: each inspector shows what it is scanning and how many sheets it has
 * done, findings appear in the feed as they are stored (and as pins on the
 * canvas), and when the run ends a line sums it up.
 *
 * Clicking a finding opens it on the canvas, like an issue in the Feedback tab.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/lib/api/client";
import { qk, useInspectorDocuments, useInspectorRun } from "@/lib/api/hooks";
import type { FindingOut, InspectorRun, InspectorStatus, ProjectDetail } from "@/lib/api/types";
import { useLayout } from "./layout-store";
import { showIssue } from "@/components/issues/issue-utils";
import { CollapseRight } from "./CollapseRight";
import { labelFor, revisionIndex } from "./project-utils";
import { Button, Chip, EmptyState, ErrorText, PanelHeader, ProgressBar, SectionTitle, Select, Spinner, cn } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/icons";

function secondsBetween(started: string, finished: string | null): number | null {
  if (!finished) return null;
  const ms = Date.parse(finished) - Date.parse(started);
  return Number.isFinite(ms) && ms >= 0 ? ms / 1000 : null;
}

/** One inspector: its colour, what it is doing, and how far it has got. */
function InspectorRow({ inspector }: { inspector: InspectorStatus }) {
  const { status } = inspector;
  const scanning = status === "scanning";
  const done = status === "done";
  const total = inspector.sheets_total;
  const line =
    status === "waiting"
      ? "Waiting"
      : scanning
        ? `Scanning ${inspector.current_sheet ?? "…"}`
        : done
          ? `${inspector.sheets_done} of ${total} ${total === 1 ? "sheet" : "sheets"} · ${inspector.seconds.toFixed(0)} s`
          : status === "stopped"
            ? "Stopped at its limit"
            : "Failed";
  return (
    <li className="rounded-card border border-rule bg-surface px-3 py-2.5">
      <div className="flex items-start gap-2.5">
        <span aria-hidden className="mt-1.5 size-2.5 shrink-0 rounded-full" style={{ background: inspector.colour }} />
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <p className="min-w-0 text-[14px] leading-snug font-medium text-ink">{inspector.title}</p>
            {inspector.findings > 0 ? (
              <Chip tone="neutral" className="shrink-0">
                {inspector.findings} {inspector.findings === 1 ? "finding" : "findings"}
              </Chip>
            ) : null}
          </div>
          <p className={cn("mt-0.5 flex items-center gap-1.5 text-[13px]", scanning ? "text-accent" : "text-muted")}>
            {scanning ? <Spinner className="size-3 text-accent" /> : null}
            <span>{line}</span>
            {inspector.rejected > 0 ? <span className="text-muted">· {inspector.rejected} rejected</span> : null}
          </p>
          {total > 0 && status !== "waiting" ? (
            <ProgressBar value={inspector.sheets_done} max={total} colour={inspector.colour} className="mt-2" label={`${inspector.title}: ${inspector.sheets_done} of ${total}`} />
          ) : null}
        </div>
      </div>
    </li>
  );
}

/** One stored finding: its number, title, sheet and confidence; click to open it on the canvas. */
function FindingRow({ finding, project }: { finding: FindingOut; project: ProjectDetail }) {
  const index = revisionIndex(project);
  const first = finding.evidence[0];
  const sheet = first ? labelFor(index.get(first.sheet_revision_id)) : null;
  return (
    <li>
      <button
        type="button"
        onClick={() => showIssue(finding)}
        className="w-full rounded-card border border-rule bg-surface px-3 py-2.5 text-left transition-colors hover:bg-sunken"
      >
        <div className="flex items-start gap-2">
          <span className="mt-0.5 flex h-5 min-w-5 shrink-0 items-center justify-center rounded-full bg-markup px-1 text-[11px] font-semibold text-white tabular-nums">{finding.number ?? "•"}</span>
          <div className="min-w-0 flex-1">
            <p className="text-[14px] leading-snug font-medium text-ink">{finding.title}</p>
            <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[12px] text-muted">
              {sheet ? <span>{sheet}</span> : null}
              <span>confidence {Math.round(finding.confidence * 100)}%</span>
              {finding.low_confidence ? <Chip tone="warn">Low confidence</Chip> : null}
            </p>
          </div>
        </div>
      </button>
    </li>
  );
}

export function InspectorsView({ project }: { project: ProjectDetail }) {
  const projectId = project.project.id;
  const queryClient = useQueryClient();
  const showRight = useLayout((s) => s.showRight);
  const docs = useInspectorDocuments(projectId);
  const runQuery = useInspectorRun(projectId, true);
  const run: InspectorRun | null = runQuery.data ?? null;
  const [docId, setDocId] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const documents = docs.data ?? [];
  const selected = docId ?? documents[0]?.document_id ?? null;
  const selectedDoc = documents.find((d) => d.document_id === selected) ?? null;
  const running = run?.status === "running";

  async function start() {
    if (!selected || starting || running) return;
    setStarting(true);
    setError(null);
    try {
      const state = await api.startInspectorRun(projectId, { document_id: selected });
      queryClient.setQueryData(qk.inspectorRun(projectId), state);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setStarting(false);
    }
  }

  const finished = run && run.status !== "running";
  const took = run ? secondsBetween(run.started_at, run.finished_at) : null;
  const totalFindings = run?.findings.length ?? 0;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PanelHeader
        title="Inspectors"
        leading={<CollapseRight />}
        count={running ? <Spinner className="size-3.5 text-accent" /> : null}
        description="Checks from a document you uploaded. Each topic in the document is one inspector; every finding cites the passage it came from."
      />
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
        {docs.isPending ? null : documents.length === 0 ? (
          <EmptyState icon={<Icon.Inspectors />} title="No document to inspect against">
            Upload a code, a standard or a checklist in{" "}
            <button type="button" className="font-medium text-accent hover:underline" onClick={() => showRight("knowledge")}>
              Company knowledge
            </button>
            . Each topic in it becomes an inspector that checks your sheets against its passages.
          </EmptyState>
        ) : (
          <section className="space-y-2">
            <label htmlFor="inspector-document" className="label-caps block">
              Document
            </label>
            <Select id="inspector-document" value={selected ?? ""} onChange={(e) => setDocId(e.target.value)} disabled={running || starting}>
              {documents.map((d) => (
                <option key={d.document_id} value={d.document_id}>
                  {d.file_name} — {d.inspectors.length} {d.inspectors.length === 1 ? "inspector" : "inspectors"}
                </option>
              ))}
            </Select>
            {selectedDoc ? (
              <p className="text-[13px] leading-snug text-muted">
                {selectedDoc.inspectors.map((i) => i.title).join(" · ")}
              </p>
            ) : null}
            <Button variant="primary" size="md" className="mt-1 w-full" onClick={() => void start()} disabled={!selected || running || starting}>
              {running || starting ? <Spinner className="size-3.5" /> : <Icon.Spark size={16} />}
              {running ? "Inspecting…" : starting ? "Starting…" : "Run inspectors"}
            </Button>
            {error ? <ErrorText>{error}</ErrorText> : null}
          </section>
        )}

        {run ? (
          <>
            <section className="space-y-2">
              <SectionTitle actions={<span className="text-[12px] text-muted">{run.document_name}</span>}>Inspectors</SectionTitle>
              <ul className="space-y-2">
                {run.inspectors.map((i) => (
                  <InspectorRow key={i.key} inspector={i} />
                ))}
              </ul>
              {finished ? (
                <p className="text-[13px] leading-snug text-muted">
                  {run.status === "failed"
                    ? run.reason || "The run failed."
                    : `Finished${took != null ? ` in ${took.toFixed(0)} s` : ""}: ${run.inspectors.length} ${run.inspectors.length === 1 ? "inspector" : "inspectors"} over ${run.sheets.length} ${run.sheets.length === 1 ? "sheet" : "sheets"}. ${totalFindings} ${totalFindings === 1 ? "issue" : "issues"} stored, ${run.rejected} rejected by the referee.`}
                </p>
              ) : (
                <p className="text-[13px] leading-snug text-muted">
                  Reading the sheets with the vision model; each finding is checked against the document before it is stored.
                </p>
              )}
            </section>

            <section className="space-y-2">
              <SectionTitle>Findings ({totalFindings})</SectionTitle>
              {totalFindings ? (
                <ul className="space-y-2">
                  {run.findings.map((f) => (
                    <FindingRow key={f.id} finding={f} project={project} />
                  ))}
                </ul>
              ) : (
                <p className="text-[13px] text-muted">{running ? "None so far." : "Nothing found on these sheets."}</p>
              )}
            </section>
          </>
        ) : null}
      </div>
    </div>
  );
}
