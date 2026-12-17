"use client";
/**
 * The header the Feedback and Checklist tabs share (reference 4): "Review
 * results" with a count, one line saying when the latest review ran and that
 * results need a person's check, then the two tabs, Feedback and Checklist,
 * with a blue underline on the one showing.
 */
import type { ReactNode } from "react";
import { useLatestRun } from "@/lib/api/hooks";
import { Icon } from "@/components/ui/icons";
import { cn } from "@/components/ui/primitives";
import { CollapseRight } from "./CollapseRight";
import { useLayout } from "./layout-store";
import { formatWhen } from "./project-utils";

const TABS = [
  { view: "issues", label: "Feedback", icon: <Icon.Issues size={20} /> },
  { view: "checklist", label: "Checklist", icon: <Icon.Checklist size={20} /> },
] as const;

export function ResultsHeader({ projectId, count, actions }: { projectId: string; count: ReactNode; actions?: ReactNode }) {
  const view = useLayout((s) => s.rightView);
  const showRight = useLayout((s) => s.showRight);
  const latest = useLatestRun(projectId);
  const when = latest.data?.started_at ? formatWhen(latest.data.started_at) : null;

  return (
    <div className="shrink-0 border-b border-rule">
      <div className="px-4 pt-2.5">
        <div className="flex min-h-8 items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-1.5">
            <CollapseRight />
            <h2 className="truncate text-panel-title font-semibold tracking-[-0.01em] text-ink">Review results</h2>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <span className="text-meta text-muted tabular-nums">{count}</span>
            {actions}
          </div>
        </div>
        {when ? <p className="mt-0.5 text-meta text-muted">Latest review {when}. Check each issue before acting on it.</p> : null}
      </div>
      <div role="tablist" aria-label="Review results" className="mt-2 grid grid-cols-2">
        {TABS.map((t) => {
          const on = view === t.view;
          return (
            <button
              key={t.view}
              type="button"
              role="tab"
              aria-selected={on}
              onClick={() => showRight(t.view)}
              className={cn("relative flex h-9 items-center justify-center gap-1.5 text-secondary font-medium transition-colors [&_svg]:size-4", on ? "text-ink" : "text-muted hover:text-ink")}
            >
              {t.icon}
              {t.label}
              <span aria-hidden className={cn("absolute inset-x-0 -bottom-px h-0.5", on ? "bg-accent" : "bg-transparent")} />
            </button>
          );
        })}
      </div>
    </div>
  );
}
