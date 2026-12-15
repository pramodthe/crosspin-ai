"use client";
/**
 * The body of a dashboard, for a workspace or for one project
 * (docs/ui-redesign-v3.md section 3). It answers three questions and nothing
 * else:
 *
 * 1. What needs attention: the open issues grouped by sheet, newest first,
 *    each with its author, number and title, and a way to open it on the
 *    drawing.
 * 2. How the reviews went: the review runs, each opening its report.
 * 3. What the agents learned: the lessons, and the rules people keep
 *    dismissing.
 *
 * Above them a thin row of three numbers (open issues, reviews, sheets). The
 * charts and tables of earlier versions (issues over time and by agent, rule
 * quality, activity, model usage) sit under "Details".
 */
import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";
import { useLessons, type KnowledgeScope } from "@/lib/api/hooks";
import type { AgentOut, Dashboard } from "@/lib/api/types";
import { agentIdentity } from "@/lib/agents/identity";
import { AgentAvatar, AvatarStack, PersonAvatar } from "@/components/agents/AgentAvatar";
import { openAgentSheet } from "@/components/agents/agent-sheet";
import { formatDuration } from "@/components/chat/RunCards";
import { formatWhen } from "@/components/panels/project-utils";
import { Icon } from "@/components/ui/icons";
import { buttonClass, cn } from "@/components/ui/primitives";
import { useAttention } from "./attention";
import { IssuesOverTime, SplitTable, type SplitRow } from "./charts";
import { attentionHeadline, formatCount, noisySentence, plural, ruleLabel, sortRules, splitTotal, type AttentionGroup } from "./derive";
import { Card, ErrorPanel, Skeleton, SkeletonCard } from "./parts";
import { RunReportSheet } from "./RunReportSheet";
import { ActivityList, ModelUsage, RuleQualityTable } from "./tables";

const GROUPS_SHOWN = 6;
const ISSUES_PER_GROUP = 3;

/** A section of the dashboard: the question as a 22 px heading, one muted line, then a white card. */
function Question({ id, title, line, action, children, className }: { id: string; title: string; line?: ReactNode; action?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section aria-labelledby={id} className={cn("min-w-0", className)}>
      <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2">
        <div className="min-w-0">
          <h2 id={id} className="text-[22px] leading-7 font-semibold tracking-[-0.01em] text-ink">
            {title}
          </h2>
          {line ? <p className="mt-1 text-[16px] leading-snug text-muted">{line}</p> : null}
        </div>
        {action}
      </div>
      <div className="mt-4 overflow-hidden rounded-card border border-rule bg-surface">{children}</div>
    </section>
  );
}

/** The thin row of at most three headline numbers. */
export function NumberRow({ items, className }: { items: { label: string; value: number; hint?: string }[]; className?: string }) {
  return (
    <dl className={cn("flex flex-wrap gap-x-14 gap-y-5", className)}>
      {items.slice(0, 3).map((n) => (
        <div key={n.label} className="min-w-0">
          <dd className="text-[32px] leading-9 font-semibold tracking-[-0.02em] text-ink tabular-nums">{formatCount(n.value)}</dd>
          <dt className="mt-1 text-[15px] text-muted">
            {n.label}
            {n.hint ? <span className="text-faint">, {n.hint}</span> : null}
          </dt>
        </div>
      ))}
    </dl>
  );
}

// ---------------------------------------------------------------------------
// 1. What needs attention
// ---------------------------------------------------------------------------

function AttentionGroupRows({ group, showProject }: { group: AttentionGroup; showProject: boolean }) {
  const [all, setAll] = useState(false);
  const shown = all ? group.issues : group.issues.slice(0, ISSUES_PER_GROUP);
  const sheetHref = group.sheet ? `/p/${group.projectId}?sheet=${encodeURIComponent(group.sheet)}` : `/p/${group.projectId}`;
  return (
    <li className="border-b border-rule px-5 py-4 last:border-b-0 sm:px-6">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1">
          <p className="flex min-w-0 items-baseline gap-2">
            <span className="shrink-0 text-[17px] font-semibold text-ink">{group.sheet ?? "No sheet"}</span>
            {group.sheetTitle ? <span className="truncate text-[15px] text-muted">{group.sheetTitle}</span> : null}
          </p>
          {showProject ? <p className="truncate text-[14px] text-muted">{group.projectName}</p> : null}
        </div>
        <Link href={sheetHref} className={buttonClass("secondary", "sm")}>
          Open on the canvas
        </Link>
      </div>
      <ul className="mt-2">
        {shown.map((issue) => (
          <li key={issue.id}>
            <Link href={`/p/${issue.projectId}?findings=${issue.id}`} className="group -mx-2 flex min-h-11 items-center gap-3 rounded-control px-2 py-1.5 transition-colors hover:bg-surface-2">
              {issue.authorKind === "agent" ? <AgentAvatar id={issue.authorId} name={issue.authorName} colour={issue.colour} size={24} /> : <PersonAvatar name={issue.authorName} size={24} />}
              <span className="w-8 shrink-0 text-right text-[14px] text-muted tabular-nums">{issue.number ?? "–"}</span>
              <span className="min-w-0 flex-1 truncate text-[16px] text-ink">{issue.title}</span>
              <Icon.ArrowRight size={18} className="shrink-0 text-faint opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" />
            </Link>
          </li>
        ))}
      </ul>
      {group.issues.length > shown.length ? (
        <button type="button" onClick={() => setAll(true)} className="mt-1 h-8 text-[15px] font-medium text-accent hover:underline">
          {group.issues.length - shown.length} more on this sheet
        </button>
      ) : null}
    </li>
  );
}

function Attention({ projects, showProject, emptyAction, className }: { projects: { id: string; name: string }[]; showProject: boolean; emptyAction?: ReactNode; className?: string }) {
  const { groups, loading, failed } = useAttention(projects);
  const [all, setAll] = useState(false);
  const shown = all ? groups : groups.slice(0, GROUPS_SHOWN);
  return (
    <Question id="q-attention" className={className} title="What needs attention" line={loading ? "Reading the open issues…" : attentionHeadline(groups)}>
      {loading ? (
        <div aria-busy="true" aria-label="Loading the open issues" className="space-y-3 px-6 py-5">
          <Skeleton className="h-5 w-40" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-4/5" />
        </div>
      ) : failed && !groups.length ? (
        <p className="px-6 py-5 text-[16px] text-muted">The open issues could not be read. Check that the API is running, then reload.</p>
      ) : !groups.length ? (
        <div className="flex flex-wrap items-center justify-between gap-4 px-6 py-6">
          <p className="flex items-center gap-3 text-[16px] text-ink">
            <Icon.CheckCircle className="shrink-0 text-ok" />
            Nothing is open. New issues appear here after each review.
          </p>
          {emptyAction}
        </div>
      ) : (
        <>
          <ul>
            {shown.map((g) => (
              <AttentionGroupRows key={g.key} group={g} showProject={showProject} />
            ))}
          </ul>
          {groups.length > shown.length ? (
            <div className="border-t border-rule px-6 py-3">
              <button type="button" onClick={() => setAll(true)} className="h-8 text-[15px] font-medium text-accent hover:underline">
                Show all {groups.length} sheets
              </button>
            </div>
          ) : null}
        </>
      )}
    </Question>
  );
}

// ---------------------------------------------------------------------------
// 2. How the reviews went
// ---------------------------------------------------------------------------

function Reviews({ reviews, showProject, onOpen, emptyAction }: { reviews: Dashboard["reviews"]; showProject: boolean; onOpen: (runId: string) => void; emptyAction?: ReactNode }) {
  const [all, setAll] = useState(false);
  const shown = all ? reviews : reviews.slice(0, 5);
  return (
    <Question id="q-reviews" title="How the reviews went" line={reviews.length ? `${plural(reviews.length, "review")} run. Open one to read its report.` : "No review has run yet."}>
      {!reviews.length ? (
        <div className="px-6 py-6">
          <p className="text-[16px] leading-relaxed text-muted">Press Run review on the canvas. Each run is kept here with its report: what was checked, by whom, and what was not completed.</p>
          {emptyAction ? <div className="mt-4">{emptyAction}</div> : null}
        </div>
      ) : (
        <>
          <ul>
            {shown.map((r) => (
              <li key={r.run_id} className="border-b border-rule last:border-b-0">
                <button type="button" onClick={() => onOpen(r.run_id)} className="group flex min-h-16 w-full items-center gap-4 px-5 py-3 text-left transition-colors hover:bg-surface-2 sm:px-6">
                  <AvatarStack className="shrink-0">
                    {(r.agent_ids.length ? r.agent_ids : ["coordinator"]).slice(0, 4).map((id) => (
                      <AgentAvatar key={id} id={id} size={28} />
                    ))}
                  </AvatarStack>
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-baseline gap-x-2 text-[16px] leading-6 text-ink">
                      <span className="font-medium">{formatWhen(r.started_at) || "Unknown time"}</span>
                      {r.kind === "cross_discipline" ? <span className="text-[14px] text-muted">Cross-discipline</span> : null}
                      {showProject ? <span className="min-w-0 truncate text-[14px] text-muted">{r.project_name}</span> : null}
                    </span>
                    <span className="block text-[14px] leading-5 text-muted tabular-nums">
                      {plural(r.checks, "check")}, {plural(r.issues, "issue")}
                      {r.not_completed ? <span className="text-warn">, {formatCount(r.not_completed)} not completed</span> : null}
                      {r.duration_s != null ? `, ${formatDuration(r.duration_s)}` : ""}
                    </span>
                  </span>
                  <Icon.ChevronRight size={20} className="shrink-0 text-faint transition-colors group-hover:text-ink" />
                </button>
              </li>
            ))}
          </ul>
          {reviews.length > shown.length ? (
            <div className="border-t border-rule px-6 py-3">
              <button type="button" onClick={() => setAll(true)} className="h-8 text-[15px] font-medium text-accent hover:underline">
                Show all {reviews.length} reviews
              </button>
            </div>
          ) : null}
        </>
      )}
    </Question>
  );
}

// ---------------------------------------------------------------------------
// 3. What the agents learned
// ---------------------------------------------------------------------------

function Learned({ scope, rules, knowledgeHref }: { scope: KnowledgeScope; rules: Dashboard["issues_by_rule"]; knowledgeHref: string | null }) {
  const lessons = useLessons(scope);
  const current = (lessons.data ?? []).filter((l) => l.status !== "archived").sort((a, b) => Number(b.status === "new") - Number(a.status === "new") || (b.updated_at ?? "").localeCompare(a.updated_at ?? ""));
  const noisy = useMemo(() => sortRules(rules).filter((r) => noisySentence(r)), [rules]);
  const items: { key: string; icon: ReactNode; title: string; line: string; tag?: ReactNode }[] = [
    ...noisy.slice(0, 3).map((r) => {
      const who = r.agent_id ? agentIdentity(r.agent_id) : null;
      return {
        key: `rule-${r.rule_key}`,
        icon: who ? <AgentAvatar id={who.id} size={28} /> : <span className="flex size-7 items-center justify-center rounded-full bg-warn-soft text-warn"><Icon.Warning size={16} /></span>,
        title: ruleLabel(r),
        line: `${noisySentence(r)}. Reword it or switch it off in the Checklist.`,
        tag: <span className="rounded-full bg-warn-soft px-2.5 py-0.5 text-[13px] font-medium text-warn">Noisy rule</span>,
      };
    }),
    ...current.slice(0, Math.max(0, 5 - Math.min(3, noisy.length))).map((l) => ({
      key: `lesson-${l.id}`,
      icon: (
        <span className="flex size-7 items-center justify-center rounded-full bg-ai-soft text-[#7e22ce] dark:text-ai-from">
          <Icon.Lesson size={16} />
        </span>
      ),
      title: l.title,
      line: l.takeaways[0] ?? l.body,
      tag: l.status === "new" ? <span className="rounded-full bg-accent-soft px-2.5 py-0.5 text-[13px] font-medium text-accent">New</span> : undefined,
    })),
  ];

  return (
    <Question
      id="q-learned"
      title="What the agents learned"
      line={items.length ? "Lessons from resolved and dismissed issues, and the rules people keep dismissing." : "Nothing yet."}
      action={
        knowledgeHref ? (
          <Link href={knowledgeHref} className="inline-flex h-9 items-center gap-1.5 text-[15px] font-medium text-accent hover:underline">
            All lessons
            <Icon.ArrowRight size={16} />
          </Link>
        ) : null
      }
    >
      {lessons.isPending ? (
        <div aria-busy="true" aria-label="Loading lessons" className="space-y-3 px-6 py-5">
          <Skeleton className="h-5 w-3/5" />
          <Skeleton className="h-4 w-full" />
        </div>
      ) : !items.length ? (
        <p className="px-6 py-6 text-[16px] leading-relaxed text-muted">Once issues are resolved or dismissed, Find lessons on the knowledge page proposes what to remember next time. A rule whose issues are mostly dismissed shows up here too.</p>
      ) : (
        <ul>
          {items.map((it) => (
            <li key={it.key} className="flex gap-3.5 border-b border-rule px-5 py-4 last:border-b-0 sm:px-6">
              <span className="mt-0.5 shrink-0">{it.icon}</span>
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="min-w-0 text-[16px] leading-6 font-medium text-ink [overflow-wrap:anywhere]">{it.title}</span>
                  {it.tag}
                </span>
                {it.line ? <span className="mt-0.5 line-clamp-2 block text-[15px] leading-[22px] text-muted">{it.line}</span> : null}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Question>
  );
}

// ---------------------------------------------------------------------------
// Details
// ---------------------------------------------------------------------------

function IssuesByAgent({ rows, projectId }: { rows: Dashboard["issues_by_agent"]; projectId: string | null }) {
  const total = rows.reduce((n, r) => n + splitTotal(r), 0);
  const splitRows: SplitRow[] = rows.map((r) => {
    const who = agentIdentity(r.agent_id, { name: r.agent_name, colour: r.colour });
    return {
      key: r.agent_id,
      name: who.name,
      colour: who.colour,
      label: (
        <button type="button" onClick={() => openAgentSheet(r.agent_id, projectId)} className="-ml-1 flex max-w-full min-w-0 items-center gap-2.5 rounded-control py-0.5 pr-1.5 pl-1 text-left transition-colors hover:bg-sunken">
          <AgentAvatar id={r.agent_id} name={who.name} colour={who.colour} size={24} labelled={false} />
          <span className="min-w-0 truncate text-[15px] font-medium text-ink">{who.name}</span>
        </button>
      ),
      open: r.open,
      resolved: r.resolved,
      dismissed: r.dismissed,
    };
  });
  if (!rows.length) return null;
  return (
    <Card title="Issues by agent" subtitle={`Who raised the ${plural(total, "issue")} and how they ended`}>
      <SplitTable rows={splitRows} heading="Agent" swatch="var(--ink)" layout="stacked" />
    </Card>
  );
}

function Details({ dashboard, projectId }: { dashboard: Dashboard; projectId: string | null }) {
  const project = dashboard.scope === "project";
  return (
    <details className="group mt-14 border-t border-rule pt-6">
      <summary className="flex cursor-pointer list-none items-center gap-2 text-[18px] font-semibold text-ink [&::-webkit-details-marker]:hidden">
        <Icon.ChevronRight className="text-muted transition-transform group-open:rotate-90" />
        Details
        <span className="text-[15px] font-normal text-muted">Issues over time, by agent, rule quality, activity and model usage</span>
      </summary>
      <div className="mt-6 grid items-start gap-x-8 gap-y-8 lg:grid-cols-12">
        <div className="min-w-0 space-y-8 lg:col-span-7">
          <IssuesOverTime dashboard={dashboard} />
          <RuleQualityTable rules={dashboard.issues_by_rule} />
        </div>
        <div className="min-w-0 space-y-10 lg:col-span-5">
          <IssuesByAgent rows={dashboard.issues_by_agent} projectId={projectId} />
          <ActivityList activity={dashboard.activity} showProject={!project} />
          <ModelUsage usage={dashboard.model_usage} days={dashboard.days} />
        </div>
      </div>
    </details>
  );
}

// ---------------------------------------------------------------------------
// The view
// ---------------------------------------------------------------------------

export interface DashboardViewProps {
  dashboard: Dashboard;
  /** The project, when the dashboard is for one; null for the workspace. */
  projectId: string | null;
  /** The projects whose open issues to list: the one project, or the workspace's. */
  projects: { id: string; name: string }[];
  /** Where lessons are read from: the project or the workspace. */
  scope: KnowledgeScope;
  /** The knowledge page, for "All lessons"; null when there is none. */
  knowledgeHref: string | null;
  /** Agents with their colours, for the run report; optional. */
  agents?: AgentOut[];
  /** True while a new time range is loading: the old numbers stay, dimmed. */
  stale?: boolean;
  /** The one action that fills an empty section, e.g. a link to the canvas. */
  emptyAction?: ReactNode;
}

export function DashboardView({ dashboard, projectId, projects, scope, knowledgeHref, agents, stale = false, emptyAction }: DashboardViewProps) {
  const [runId, setRunId] = useState<string | null>(null);
  const project = dashboard.scope === "project";
  const t = dashboard.totals;

  return (
    <div className={cn("transition-opacity duration-150", stale && "opacity-55")} aria-busy={stale}>
      <NumberRow
        items={[
          { label: "open issues", value: t.issues_open },
          { label: t.reviews === 1 ? "review run" : "reviews run", value: t.reviews, hint: `last ${dashboard.days} days` },
          { label: t.sheets === 1 ? "sheet" : "sheets", value: t.sheets, hint: project ? undefined : `in ${plural(t.projects, "project")}` },
        ]}
      />

      <div className="mt-10 grid items-start gap-x-10 gap-y-12 lg:grid-cols-12">
        <Attention className="lg:col-span-7" projects={projects} showProject={!project} emptyAction={emptyAction} />
        <div className="min-w-0 space-y-12 lg:col-span-5">
          <Reviews reviews={dashboard.reviews} showProject={!project} onOpen={setRunId} emptyAction={emptyAction} />
          <Learned scope={scope} rules={dashboard.issues_by_rule} knowledgeHref={knowledgeHref} />
        </div>
      </div>

      <Details dashboard={dashboard} projectId={projectId} />
      <RunReportSheet runId={runId} agents={agents} onClose={() => setRunId(null)} />
    </div>
  );
}

/** Placeholders in the shape of a dashboard, shown while the first answer loads. */
export function DashboardSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the dashboard">
      <div className="flex gap-14" aria-hidden>
        {[0, 1, 2].map((i) => (
          <div key={i}>
            <Skeleton className="h-9 w-16" />
            <Skeleton className="mt-2 h-4 w-24" />
          </div>
        ))}
      </div>
      <div className="mt-10 grid items-start gap-x-10 gap-y-12 lg:grid-cols-12">
        <SkeletonCard className="lg:col-span-7" bodyClassName="h-64" />
        <SkeletonCard className="lg:col-span-5" bodyClassName="h-40" />
      </div>
    </div>
  );
}

export { ErrorPanel };
