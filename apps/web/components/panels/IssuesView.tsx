"use client";
/**
 * The Feedback tab (docs/ui-redesign-v3.md section 2; reference 4): every
 * issue as a gradient card with its author, number, title, summary and where
 * it is. Small pills filter by status and by who raised it; low-confidence
 * issues stay hidden unless asked for (R21.3). Selecting a card selects the
 * issue: the drawing moves and opens its full card. When the drawing is not
 * showing that card (a narrow screen, or an issue with nothing to point at),
 * the full card opens here in place of the tile.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "@/lib/api/client";
import { useFindings } from "@/lib/api/hooks";
import type { FindingOut, ProjectDetail } from "@/lib/api/types";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { AuthorAvatar } from "@/components/agents/AgentAvatar";
import { startReview } from "@/components/chat/run-review";
import { IssueCard } from "@/components/issues/IssueCard";
import { authorKey, filterIssues, type StatusFilter } from "@/components/issues/issue-filters";
import { StatusMark } from "@/components/issues/IssueRow";
import { issueNumber, issueSheets, showIssue, useFloatingIssue } from "@/components/issues/issue-utils";
import { Icon } from "@/components/ui/icons";
import { Tooltip } from "@/components/ui/overlays";
import { Button, cn, EmptyState, ErrorText, LoadingLine, Switch } from "@/components/ui/primitives";
import { useMediaQuery } from "@/components/ui/use-media";
import { agentIdentity } from "@/lib/agents/identity";
import { WIDE_QUERY } from "./layout-store";
import { formatWhen, revisionIndex } from "./project-utils";
import { ResultsHeader } from "./ResultsHeader";
import { errorMessage } from "./upload-flow";

const STATUS_FILTERS: { value: StatusFilter; label: string }[] = [
  { value: "open", label: "Open" },
  { value: "resolved", label: "Resolved" },
  { value: "dismissed", label: "Dismissed" },
  { value: "all", label: "All" },
];

function Pill({ on, onClick, children, count }: { on: boolean; onClick: () => void; children: ReactNode; count?: number }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-3 text-[14px] font-medium whitespace-nowrap transition-colors duration-100",
        on ? "border-accent/30 bg-accent-soft text-accent" : "border-rule bg-surface text-muted hover:border-rule-strong hover:text-ink",
      )}
    >
      {children}
      {count != null ? <span className={cn("tabular-nums", on ? "text-accent/70" : "text-faint")}>{count}</span> : null}
    </button>
  );
}

/** One issue as a gradient card: author, number, title, two lines of summary, where it is and its status. */
export function IssueTile({ finding, sheets, selected }: { finding: FindingOut; sheets: string[]; selected: boolean }) {
  const isAgent = finding.author_kind === "agent";
  const closed = finding.status !== "open";
  return (
    <button
      type="button"
      onClick={() => (selected ? useCanvasStore.getState().selectFinding(null) : showIssue(finding))}
      aria-current={selected ? "true" : undefined}
      className={cn(
        "block w-full px-4 py-3.5 text-left transition-[box-shadow,opacity]",
        isAgent ? "ai-border-thin" : "rounded-card border border-rule bg-surface",
        selected ? "shadow-[0_0_0_3px_rgb(37_99_235/0.18)]" : "hover:shadow-float",
        closed && !selected && "opacity-70",
      )}
    >
      <span className="flex items-center gap-2.5">
        <AuthorAvatar finding={finding} size={24} />
        <span className="min-w-0 flex-1 truncate text-[14px] font-medium text-ink">{isAgent ? agentIdentity(finding.author_id, { name: finding.author_name }).name : finding.author_name}</span>
        <span className="shrink-0 text-[13px] text-muted tabular-nums">{issueNumber(finding)}</span>
      </span>
      <span className="mt-2 block text-[16px] leading-[22px] font-semibold text-ink [overflow-wrap:anywhere]">{finding.title}</span>
      {finding.body ? <span className="mt-1 line-clamp-2 text-[15px] leading-[22px] text-muted [overflow-wrap:anywhere]">{finding.body}</span> : null}
      <span className="mt-2.5 flex items-center gap-2 text-[13px] text-muted">
        <Icon.Target size={15} className="shrink-0 text-faint" />
        <span className="min-w-0 flex-1 truncate tabular-nums">
          {[sheets.join(", ") || null, finding.assignee ? `Assigned to ${finding.assignee}` : null, finding.low_confidence ? "Low confidence" : null, formatWhen(finding.created_at)].filter(Boolean).join(", ")}
        </span>
        <StatusMark status={finding.status} />
      </span>
    </button>
  );
}

export function IssuesView({ project }: { project: ProjectDetail }) {
  const projectId = project.project.id;
  const findings = useFindings(projectId);
  const showLow = useCanvasStore((s) => s.showLowConfidence);
  const selectedId = useCanvasStore((s) => s.selection.findingId);
  const floatingId = useFloatingIssue((s) => s.id);
  const wide = useMediaQuery(WIDE_QUERY);
  const [status, setStatus] = useState<StatusFilter>("open");
  const [authors, setAuthors] = useState<string[]>([]);
  const index = useMemo(() => revisionIndex(project), [project]);

  const all = useMemo(() => findings.data ?? [], [findings.data]);
  const shown = useMemo(() => all.filter((f) => showLow || !f.low_confidence), [all, showLow]);
  const lowCount = all.length - all.filter((f) => !f.low_confidence).length;
  const visible = useMemo(() => filterIssues(all, { status, authors, showLowConfidence: showLow, keepId: selectedId }), [all, status, authors, showLow, selectedId]);

  // Everyone who has raised an issue, agents first in a stable order.
  const authorList = useMemo(() => {
    const map = new Map<string, { key: string; sample: FindingOut; count: number }>();
    for (const f of shown) {
      const key = authorKey(f);
      const entry = map.get(key);
      if (entry) entry.count += 1;
      else map.set(key, { key, sample: f, count: 1 });
    }
    return Array.from(map.values()).sort((a, b) => a.key.localeCompare(b.key));
  }, [shown]);

  // Give the drawing a moment to open its card before deciding to show one here.
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    setSettled(false);
    if (!selectedId) return;
    const t = setTimeout(() => setSettled(true), 450);
    return () => clearTimeout(t);
  }, [selectedId]);
  const inlineId = selectedId && (!wide || (settled && floatingId !== selectedId)) ? selectedId : null;

  // Keep the selected card in view when the selection comes from the drawing or the chat.
  const rows = useRef(new Map<string, HTMLLIElement>());
  useEffect(() => {
    if (selectedId) rows.current.get(selectedId)?.scrollIntoView({ block: "nearest" });
  }, [selectedId, inlineId]);

  const count = (s: StatusFilter) => (s === "all" ? shown.length : shown.filter((f) => f.status === s).length);
  const openCount = count("open");

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <ResultsHeader
        projectId={projectId}
        count={`${openCount} open`}
        actions={
          <Tooltip label="Download every issue as a CSV file">
            {/* A plain link cannot send the session, so the file is fetched and saved by script. */}
            <button
              type="button"
              onClick={() => void api.downloadFindingsCsv(projectId)}
              aria-label="Export CSV"
              className="ml-1 inline-flex size-9 items-center justify-center rounded-control text-muted transition-colors hover:bg-sunken hover:text-ink"
            >
              <Icon.Download size={18} />
            </button>
          </Tooltip>
        }
      />

      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-4 pt-4 pb-8">
        <div className="space-y-2 px-1">
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter by status">
            {/* Resolved and Dismissed show once something is in them, so the row stays short. */}
            {STATUS_FILTERS.filter((f) => f.value === "open" || f.value === "all" || f.value === status || count(f.value) > 0).map((f) => (
              <Pill key={f.value} on={status === f.value} onClick={() => setStatus(f.value)} count={count(f.value)}>
                {f.label}
              </Pill>
            ))}
          </div>
          {authorList.length > 1 ? (
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter by who raised the issue">
              {authorList.map((a) => {
                const on = authors.includes(a.key);
                const name = a.sample.author_kind === "agent" ? agentIdentity(a.sample.author_id, { name: a.sample.author_name }).shortName : a.sample.author_name;
                return (
                  <Pill key={a.key} on={on} onClick={() => setAuthors((cur) => (on ? cur.filter((k) => k !== a.key) : [...cur, a.key]))} count={a.count}>
                    <AuthorAvatar finding={a.sample} size={16} className="-ml-1" />
                    {name}
                  </Pill>
                );
              })}
            </div>
          ) : null}
          {lowCount ? (
            <label className="flex min-h-9 cursor-pointer items-center justify-between gap-3 text-[14px] text-muted">
              <span>
                Show low-confidence issues <span className="text-faint tabular-nums">{lowCount}</span>
              </span>
              <Switch checked={showLow} onChange={(on) => useCanvasStore.getState().setShowLowConfidence(on)} label="Show low-confidence issues" />
            </label>
          ) : null}
        </div>

        <div className="mt-4">
          {findings.isPending ? (
            <LoadingLine>Loading issues</LoadingLine>
          ) : findings.isError ? (
            <ErrorText className="mx-1">{errorMessage(findings.error)}</ErrorText>
          ) : all.length === 0 ? (
            <EmptyState
              icon={<Icon.Issues />}
              title="No feedback yet"
              action={
                <Button variant="success" size="md" onClick={startReview} disabled={project.sheets.length === 0}>
                  <Icon.Review size={18} />
                  Run review
                </Button>
              }
            >
              Run a review to check this set. You can also pin an issue by hand with the pin tool.
            </EmptyState>
          ) : visible.length === 0 ? (
            <EmptyState title="Nothing matches these filters">
              <button
                type="button"
                className="font-medium text-accent hover:underline"
                onClick={() => {
                  setStatus("all");
                  setAuthors([]);
                }}
              >
                Show all issues
              </button>
            </EmptyState>
          ) : (
            <ul className="space-y-3">
              {visible.map((f) => (
                <li
                  key={f.id}
                  ref={(el) => {
                    if (el) rows.current.set(f.id, el);
                    else rows.current.delete(f.id);
                  }}
                >
                  {f.id === inlineId ? <IssueCard finding={f} project={project} variant="inline" /> : <IssueTile finding={f} sheets={issueSheets(f, index)} selected={f.id === selectedId} />}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
