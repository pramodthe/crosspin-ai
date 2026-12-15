"use client";
/**
 * Project dashboard (docs/ui-redesign-v3.md section 3): the title row with
 * the time range, then the three questions for this project: what needs
 * attention, how the reviews went, what the agents learned. Details (charts
 * and tables) sit behind a disclosure at the bottom.
 */
import Link from "next/link";
import { useState } from "react";
import { ApiError } from "@/lib/api/client";
import { useAgents, useProject, useProjectDashboard } from "@/lib/api/hooks";
import { AgentDetailSheet } from "@/components/agents/AgentDetailSheet";
import { DashboardSkeleton, DashboardView } from "@/components/dashboard/DashboardView";
import { DEFAULT_RANGE, type RangeDays } from "@/components/dashboard/derive";
import { PageFrame, PageTitle } from "@/components/dashboard/page-frame";
import { ErrorPanel, TimeRange } from "@/components/dashboard/parts";
import { AppHeader, knowledgeHref } from "@/components/shell";
import { Icon } from "@/components/ui/icons";
import { StandingNotice } from "@/components/ui/notices";
import { buttonClass } from "@/components/ui/primitives";

export function ProjectDashboard({ projectId }: { projectId: string }) {
  const project = useProject(projectId);
  const agents = useAgents(projectId);
  const [days, setDays] = useState<RangeDays>(DEFAULT_RANGE);
  const dashboard = useProjectDashboard(projectId, days);

  if (project.isError) {
    const notFound = project.error instanceof ApiError && project.error.status === 404;
    return (
      <div className="flex h-dvh flex-col bg-paper text-ink">
        <AppHeader workspaceId={null} active="dashboard" />
        <div className="flex flex-1 flex-col items-center justify-center gap-3 px-6 text-center">
          <h1 className="text-[32px] leading-tight font-semibold tracking-[-0.02em]">{notFound ? "This project was not found" : "The project could not be loaded"}</h1>
          <p className="max-w-[46ch] text-[16px] leading-relaxed text-muted">
            {notFound ? "Check the link. Project links cannot be guessed, so a typo leads nowhere." : `${project.error instanceof Error ? project.error.message : "Unknown error"}. Check that the API is running, then try again.`}
          </p>
          <div className="mt-3 flex gap-2">
            {!notFound ? (
              <button type="button" className={buttonClass("primary", "md")} onClick={() => project.refetch()}>
                Try again
              </button>
            ) : null}
            <Link href="/" className={buttonClass("secondary", "md")}>
              Go to the start page
            </Link>
          </div>
        </div>
      </div>
    );
  }

  const p = project.data?.project;
  const canvasLink = (
    <Link href={`/p/${projectId}`} className={buttonClass("primary", "md")}>
      <Icon.Canvas size={18} />
      Open the canvas
    </Link>
  );

  return (
    <div className="flex h-dvh flex-col bg-paper text-ink">
      <AppHeader workspaceId={p?.workspace_id ?? null} project={p ? { id: p.id, name: p.name, isDemo: p.is_demo } : { id: projectId, name: "", isDemo: false }} active="dashboard" />
      <PageFrame>
        <PageTitle title="Dashboard" description={p ? `What needs attention in ${p.name}, how its reviews went and what the agents learned.` : "What needs attention, how the reviews went and what the agents learned."} actions={<TimeRange value={days} onChange={setDays} />} />

        <div className="mt-8">
          {dashboard.data ? (
            <DashboardView
              dashboard={dashboard.data}
              projectId={projectId}
              projects={[{ id: projectId, name: p?.name ?? "This project" }]}
              scope={{ projectId }}
              knowledgeHref={knowledgeHref(projectId, p?.workspace_id)}
              agents={agents.data}
              stale={dashboard.isPlaceholderData}
              emptyAction={canvasLink}
            />
          ) : dashboard.isError ? (
            <ErrorPanel what="The dashboard" error={dashboard.error} onRetry={() => dashboard.refetch()} />
          ) : (
            <DashboardSkeleton />
          )}
        </div>

        <StandingNotice className="mt-12 border-t border-rule pt-4" />
      </PageFrame>
      <AgentDetailSheet />
    </div>
  );
}
