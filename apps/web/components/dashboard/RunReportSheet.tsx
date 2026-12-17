"use client";
/**
 * A stored review's report in a side sheet, opened from the review history.
 * It shows the same report card the chat shows when a review finishes.
 */
import { useRun } from "@/lib/api/hooks";
import type { AgentOut } from "@/lib/api/types";
import { ReportCard } from "@/components/chat/RunCards";
import { formatWhen } from "@/components/panels/project-utils";
import { StandingNotice } from "@/components/ui/notices";
import { SideSheet } from "@/components/ui/side-sheet";
import { ErrorPanel, Skeleton } from "./parts";

export function RunReportSheet({ runId, agents, onClose }: { runId: string | null; agents: AgentOut[] | undefined; onClose: () => void }) {
  const run = useRun(runId);
  return (
    <SideSheet open={!!runId} title="Review report" onClose={onClose}>
      <div className="px-5 py-4">
        {run.isPending ? (
          <div aria-busy="true" aria-label="Loading the report">
            <Skeleton className="h-4 w-40" />
            <Skeleton className="mt-4 h-28 w-full" />
            <Skeleton className="mt-3 h-36 w-full" />
          </div>
        ) : run.isError ? (
          <ErrorPanel what="The report" error={run.error} onRetry={() => run.refetch()} />
        ) : (
          <>
            <p className="mb-3 text-compact text-muted">Started {formatWhen(run.data.started_at) || "at an unknown time"}</p>
            <ReportCard report={run.data} agents={agents} />
            <StandingNotice className="mt-4" />
          </>
        )}
      </div>
    </SideSheet>
  );
}
