"use client";
/**
 * Workspace home (docs/ui-redesign-v3.md). The title row with New project
 * and Open demo project; the projects as large white cards, each with its
 * first sheet, open issues and last review, ending in a New project card;
 * then "Across your projects": the same three questions as a project's
 * dashboard (what needs attention, how the reviews went, what the agents
 * learned) for every project, over the last 7, 30 or 90 days.
 */
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { ApiError } from "@/lib/api/client";
import { useWorkspace, useWorkspaceDashboard } from "@/lib/api/hooks";
import { AgentDetailSheet } from "@/components/agents/AgentDetailSheet";
import { PageFrame, PageTitle, SectionHeading } from "@/components/dashboard/page-frame";
import { AppHeader } from "@/components/shell";
import { DashboardSkeleton, DashboardView } from "@/components/dashboard/DashboardView";
import { DEFAULT_RANGE, plural, type RangeDays } from "@/components/dashboard/derive";
import { ErrorPanel, TimeRange } from "@/components/dashboard/parts";
import { NewProject, OpenDemoButton, ProjectGrid } from "@/components/dashboard/ProjectCards";
import { Icon } from "@/components/ui/icons";
import { rememberWorkspaceIfNone } from "@/components/dashboard/workspace-browser";
import { StandingNotice } from "@/components/ui/notices";
import { buttonClass } from "@/components/ui/primitives";

/** The page when the workspace itself cannot be shown: not found, or the API did not answer. */
export function WorkspaceProblem({ error, onRetry, bar }: { error: unknown; onRetry: () => void; bar: ReactNode }) {
  const notFound = error instanceof ApiError && error.status === 404;
  return (
    <div className="flex h-dvh flex-col bg-paper text-ink">
      {bar}
      <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center">
        <h1 className="text-[32px] leading-tight font-semibold tracking-[-0.02em]">{notFound ? "This workspace was not found" : "The workspace could not be loaded"}</h1>
        <p className="max-w-[48ch] text-[16px] leading-relaxed text-muted">
          {notFound
            ? "Check the link. Workspace links cannot be guessed, so a typo leads nowhere. The start page opens your own workspace."
            : `${error instanceof Error ? error.message : "Unknown error"}. Check that the API is running, then try again.`}
        </p>
        <div className="mt-3 flex gap-2">
          {!notFound ? (
            <button type="button" className={buttonClass("primary", "md")} onClick={onRetry}>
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

export function WorkspaceHome({ workspaceId }: { workspaceId: string }) {
  const workspace = useWorkspace(workspaceId);
  const [days, setDays] = useState<RangeDays>(DEFAULT_RANGE);
  const dashboard = useWorkspaceDashboard(workspaceId, days);

  // A colleague who opens the link with no workspace of their own keeps this one.
  const loaded = !!workspace.data;
  useEffect(() => {
    if (loaded) rememberWorkspaceIfNone(workspaceId);
  }, [loaded, workspaceId]);

  if (workspace.isError) return <WorkspaceProblem error={workspace.error} onRetry={() => workspace.refetch()} bar={<AppHeader workspaceId={null} active="home" />} />;

  const projects = workspace.data?.projects;
  const name = workspace.data?.workspace.name;
  const latest = projects?.[0];
  // What fills an empty dashboard panel: a review in the latest project, or the demo when there is none.
  const emptyAction = latest ? (
    <Link href={`/p/${latest.id}`} className={buttonClass("primary", "md")}>
      <Icon.Canvas size={18} />
      Open {projects && projects.length > 1 ? "the latest project" : "the project"}
    </Link>
  ) : (
    <OpenDemoButton workspaceId={workspaceId} variant="primary" size="md" />
  );

  return (
    <div className="flex h-dvh flex-col bg-paper text-ink">
      <AppHeader workspaceId={workspaceId} active="home" />
      <PageFrame>
        <PageTitle
          title="Projects"
          description={
            name && projects
              ? projects.length
                ? `${plural(projects.length, "project")} in ${name}. Open one to review its drawings.`
                : `Nothing in ${name} yet. Start a project or open the demo.`
              : "Your projects and what their reviews found."
          }
          actions={
            <>
              {projects?.length ? <OpenDemoButton workspaceId={workspaceId} /> : null}
              <NewProject workspaceId={workspaceId} />
            </>
          }
        />

        <div className="mt-8">
          <ProjectGrid workspaceId={workspaceId} projects={projects} loading={workspace.isPending} />
        </div>

        {/* With no project yet there is nothing to sum up: the grid above offers the two ways to start. */}
        {projects && projects.length === 0 ? null : (
          <>
            <SectionHeading className="mt-16 border-t border-rule pt-10" title="Across your projects" description={`What needs attention in every project, and how the reviews of the last ${days} days went.`} actions={<TimeRange value={days} onChange={setDays} />} />

            <div className="mt-8">
              {dashboard.data ? (
                <DashboardView
                  dashboard={dashboard.data}
                  projectId={null}
                  projects={(projects ?? []).map((p) => ({ id: p.id, name: p.name }))}
                  scope={{ workspaceId }}
                  knowledgeHref={`/w/${workspaceId}/knowledge`}
                  stale={dashboard.isPlaceholderData}
                  emptyAction={emptyAction}
                />
              ) : dashboard.isError ? (
                <ErrorPanel what="The dashboard" error={dashboard.error} onRetry={() => dashboard.refetch()} />
              ) : (
                <DashboardSkeleton />
              )}
            </div>
          </>
        )}

        <StandingNotice className="mt-12 border-t border-rule pt-4" />
      </PageFrame>
      <AgentDetailSheet />
    </div>
  );
}
