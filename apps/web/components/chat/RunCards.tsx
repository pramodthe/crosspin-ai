"use client";
/**
 * The run report card for the chat (R19.4, R19.7, R21.2): checks run, issues
 * by agent, time taken, the models that served the requests, what was not
 * completed or not run, and the scope statement. Nothing unchecked is left
 * looking clean.
 */
import { useState } from "react";
import type { AgentOut, RunReport } from "@/lib/api/types";
import { AgentAvatar } from "@/components/agents/AgentAvatar";
import { Icon } from "@/components/ui/icons";
import { Chip, cn } from "@/components/ui/primitives";

const STATUS_TEXT: Record<RunReport["status"], string> = { running: "Running", finished: "Finished", stopped: "Stopped", failed: "Failed" };

/** Format a duration for people, e.g. "0.4 s", "42 s", "2 min 5 s"; "unknown" when there is none. */
export function formatDuration(s: number | null): string {
  if (s == null) return "unknown";
  if (s < 1) return "under a second";
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`;
  return `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-[13px] text-muted">{label}</dt>
      <dd className="mt-0.5 text-[18px] leading-6 font-semibold tabular-nums">{value}</dd>
    </div>
  );
}

export function ReportCard({ report, agents }: { report: RunReport; agents: AgentOut[] | undefined }) {
  const [open, setOpen] = useState(false);
  const colour = (id: string) => agents?.find((a) => a.id === id)?.colour;
  const checksRun = report.agents.reduce((n, a) => n + a.checks_done, 0);
  const checksTotal = report.agents.reduce((n, a) => n + a.checks_total, 0);
  const issues = report.agents.reduce((n, a) => n + a.findings, 0);
  const gaps = report.not_completed.length + report.not_run.length;

  return (
    <section aria-label="Run report" className="overflow-hidden rounded-card border border-rule bg-surface">
      <header className="flex items-center justify-between gap-2 px-5 pt-4 pb-3">
        <h3 className="text-[18px] leading-6 font-semibold">{report.kind === "cross_discipline" ? "Cross-discipline report" : "Review report"}</h3>
        <Chip tone={report.status === "finished" ? "ok" : report.status === "running" ? "accent" : "warn"}>{STATUS_TEXT[report.status]}</Chip>
      </header>

      <dl className="grid grid-cols-3 gap-3 border-t border-rule px-5 py-3.5">
        <Fact label="Checks run" value={checksTotal ? `${checksRun} of ${checksTotal}` : String(checksRun)} />
        <Fact label="Issues" value={String(issues)} />
        <Fact label="Time" value={formatDuration(report.duration_s)} />
      </dl>

      {report.agents.length ? (
        <ul className="border-t border-rule px-5 py-2">
          {report.agents.map((a) => {
            const idle = a.checks_total === 0 && a.findings === 0;
            return (
              <li key={a.id} className="flex min-h-12 items-center gap-3 py-1">
                <AgentAvatar id={a.id} name={a.name} colour={colour(a.id)} size={28} labelled={false} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[15px] leading-5 font-medium">{a.name}</span>
                  <span className="block text-[14px] leading-5 text-muted tabular-nums">
                    {idle ? (
                      "Nothing to check"
                    ) : (
                      <>
                        {a.findings} {a.findings === 1 ? "issue" : "issues"}, {a.passed} passed
                        {a.not_completed ? <span className="text-warn">, {a.not_completed} not completed</span> : null}
                      </>
                    )}
                  </span>
                </span>
              </li>
            );
          })}
        </ul>
      ) : null}

      <div className="space-y-3 border-t border-rule px-5 py-4 text-[14px] leading-snug">
        <p className="text-muted">
          <span className="font-medium text-ink">Models: </span>
          {report.models.length ? report.models.map((m) => `${m.model} (${m.count} ${m.count === 1 ? "request" : "requests"})`).join(", ") : "none. No model requests were made (lookup checks only, or offline mode)."}
        </p>

        {gaps ? (
          <div>
            <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="-ml-1 inline-flex min-h-8 items-center gap-1 rounded-control px-1 text-left font-medium text-warn transition-colors hover:bg-warn-soft">
              <Icon.ChevronRight size={16} className={cn("shrink-0 transition-transform", open && "rotate-90")} />
              {[report.not_completed.length ? `${report.not_completed.length} not completed` : "", report.not_run.length ? `${report.not_run.length} not run` : ""].filter(Boolean).join(", ")}
            </button>
            {open ? (
              <ul className="mt-1 space-y-1 pl-4 text-muted">
                {report.not_completed.map((n, i) => (
                  <li key={`c-${n.rule_key}-${n.sheet_number}-${i}`}>
                    <span className="text-ink">{n.rule_key}</span>
                    {n.sheet_number ? ` on ${n.sheet_number}` : ""}: not completed, {n.reason}
                  </li>
                ))}
                {report.not_run.map((n, i) => (
                  <li key={`r-${n.rule_key}-${i}`}>
                    <span className="text-ink">{n.rule_key}</span>: not run, {n.reason}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        <p className="rounded-control bg-surface-2 px-3.5 py-3 text-ink">
          {report.scope_statement || "The scope of this run was not reported."}
          {issues === 0 ? " No issues means nothing was flagged within this scope; it does not mean the set is correct." : ""}
        </p>
      </div>
    </section>
  );
}
