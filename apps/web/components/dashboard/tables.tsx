"use client";
/**
 * The dashboard's lists and tables: rule quality (which rules are noisy),
 * model usage, recent activity and the review history.
 *
 * Rule quality is a card beside the charts; the other three are plain lists
 * on the page background, in the column beside them. Each says, when empty,
 * what will appear and what makes it appear.
 */
import { useMemo, useState, type ReactNode } from "react";
import type { Dashboard } from "@/lib/api/types";
import { agentIdentity } from "@/lib/agents/identity";
import { AgentAvatar, AvatarStack } from "@/components/agents/AgentAvatar";
import { formatDuration } from "@/components/chat/RunCards";
import { formatWhen } from "@/components/panels/project-utils";
import { Icon } from "@/components/ui/icons";
import { Tooltip } from "@/components/ui/overlays";
import { Chip, cn, Switch } from "@/components/ui/primitives";
import { formatCount, isNoisyRule, noisyReason, plural, ruleLabel, sortRules } from "./derive";
import { Card, EmptyPanel } from "./parts";

function ShowAll({ shown, total, noun, onClick }: { shown: number; total: number; noun: string; onClick: () => void }) {
  if (total <= shown) return null;
  return (
    <button type="button" onClick={onClick} className="mt-2 -ml-2 h-9 rounded-control px-2 text-[14px] font-medium text-accent transition-colors hover:bg-accent-soft">
      Show all {total} {noun}
    </button>
  );
}

// ---------------------------------------------------------------------------
// Rule quality
// ---------------------------------------------------------------------------

const NUM = "w-[76px] py-3 pl-2 text-right align-top tabular-nums";

export function RuleQualityTable({ rules, className, emptyAction }: { rules: Dashboard["issues_by_rule"]; className?: string; emptyAction?: ReactNode }) {
  const [noisyOnly, setNoisyOnly] = useState(false);
  const [all, setAll] = useState(false);
  const sorted = useMemo(() => sortRules(rules), [rules]);
  const noisy = sorted.filter(isNoisyRule).length;
  const list = noisyOnly ? sorted.filter(isNoisyRule) : sorted;
  const shown = all ? list : list.slice(0, 8);

  return (
    <Card
      className={className}
      title="Rule quality"
      subtitle={
        !rules.length
          ? "How each rule's issues ended"
          : noisy
            ? `${noisy} of ${plural(rules.length, "rule")} ${noisy === 1 ? "looks" : "look"} noisy: most of what ${noisy === 1 ? "it raises" : "they raise"} is dismissed or thumbed down. Reword ${noisy === 1 ? "it" : "them"} or switch ${noisy === 1 ? "it" : "them"} off in the Checklist.`
            : `How each rule's issues ended. None of the ${plural(rules.length, "rule")} looks noisy.`
      }
      actions={
        noisy ? (
          <label className="flex cursor-pointer items-center gap-2 text-[13px] text-muted">
            Noisy only
            <Switch checked={noisyOnly} onChange={setNoisyOnly} label="Show noisy rules only" />
          </label>
        ) : null
      }
    >
      {!rules.length ? (
        <EmptyPanel title="No rule has raised an issue yet" action={emptyAction}>
          After a review, each rule is listed here with how its issues ended, so you can see which ones waste your time.
        </EmptyPanel>
      ) : (
        <>
          <div className="scroll-thin -mx-5 overflow-x-auto px-5 sm:-mx-6 sm:px-6">
            <table className="w-full min-w-[600px] border-collapse text-left text-[14px]">
              <thead>
                <tr className="border-b border-rule text-[12px] text-muted">
                  <th scope="col" className="py-2 pr-3 font-medium">
                    Rule
                  </th>
                  <th scope="col" className={cn(NUM, "py-2 font-medium")}>
                    Raised
                  </th>
                  <th scope="col" className={cn(NUM, "py-2 font-medium")}>
                    Resolved
                  </th>
                  <th scope="col" className={cn(NUM, "py-2 font-medium")}>
                    Dismissed
                  </th>
                  <th scope="col" className={cn(NUM, "w-[56px] py-2 font-medium")}>
                    <span className="relative inline-flex items-center justify-end gap-1">
                      <Icon.ThumbUp size={14} />
                      <span className="sr-only">Thumbs up</span>
                    </span>
                  </th>
                  <th scope="col" className={cn(NUM, "w-[56px] py-2 font-medium")}>
                    <span className="relative inline-flex items-center justify-end gap-1">
                      <Icon.ThumbDown size={14} />
                      <span className="sr-only">Thumbs down</span>
                    </span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => {
                  const reason = noisyReason(r);
                  const who = r.agent_id ? agentIdentity(r.agent_id) : null;
                  return (
                    <tr key={r.rule_key} className="border-b border-rule last:border-b-0">
                      <th scope="row" className="py-3 pr-3 text-left align-top font-normal">
                        <span className="flex items-start gap-3">
                          {who ? (
                            <Tooltip label={who.name}>
                              <span tabIndex={0} className="flex shrink-0 rounded-full">
                                <AgentAvatar id={who.id} size={20} />
                              </span>
                            </Tooltip>
                          ) : (
                            <span className="size-5 shrink-0" />
                          )}
                          <span className="min-w-0">
                            <span className="line-clamp-2 leading-5 text-ink" title={ruleLabel(r)}>
                              {ruleLabel(r)}
                            </span>
                            {reason ? (
                              <span className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
                                <Chip tone="warn">
                                  <Icon.Warning size={12} />
                                  Noisy
                                </Chip>
                                <span className="text-[13px] text-muted">{reason}</span>
                              </span>
                            ) : null}
                          </span>
                        </span>
                      </th>
                      <td className={cn(NUM, "font-semibold text-ink")}>{formatCount(r.raised)}</td>
                      <td className={cn(NUM, r.resolved ? "text-ink" : "text-faint")}>{formatCount(r.resolved)}</td>
                      <td className={cn(NUM, r.dismissed ? "text-ink" : "text-faint")}>{formatCount(r.dismissed)}</td>
                      <td className={cn(NUM, "w-[56px]", r.thumbs_up ? "text-ink" : "text-faint")}>{formatCount(r.thumbs_up)}</td>
                      <td className={cn(NUM, "w-[56px]", r.thumbs_down ? "text-ink" : "text-faint")}>{formatCount(r.thumbs_down)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <ShowAll shown={shown.length} total={list.length} noun="rules" onClick={() => setAll(true)} />
        </>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Model usage
// ---------------------------------------------------------------------------

export function ModelUsage({ usage, days, className }: { usage: Dashboard["model_usage"]; days: number; className?: string }) {
  const requests = usage.reduce((n, m) => n + m.requests, 0);
  const failed = usage.reduce((n, m) => n + m.failed, 0);
  return (
    <Card
      variant="plain"
      className={className}
      title="Model usage"
      subtitle={usage.length ? `${plural(requests, "request")} in the last ${days} days${failed ? `, ${formatCount(failed)} failed` : ""}` : `Requests to language models in the last ${days} days`}
    >
      {!usage.length ? (
        <p className="border-t border-rule pt-3 text-[14px] leading-relaxed text-muted">
          None yet. Lookup checks run without a model. When a model key is set, judged checks and the Coordinator&rsquo;s written answers use one, and each model is listed here with its requests and tokens.
        </p>
      ) : (
        <ul className="border-t border-rule">
          {usage.map((m) => (
            <li key={m.model} className="flex min-h-14 flex-col justify-center border-b border-rule py-2.5 last:border-b-0">
              <span className="flex items-baseline justify-between gap-3">
                <span className="min-w-0 truncate text-[14px] font-medium text-ink" title={m.model}>
                  {m.model}
                </span>
                <span className="shrink-0 text-[14px] font-semibold text-ink tabular-nums">{plural(m.requests, "request")}</span>
              </span>
              <span className="mt-0.5 text-[13px] text-muted tabular-nums">
                {formatCount(m.input_tokens)} tokens in, {formatCount(m.output_tokens)} out
                {m.failed ? <span className="font-medium text-danger">, {formatCount(m.failed)} failed</span> : null}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Recent activity
// ---------------------------------------------------------------------------

type ActivityKind = Dashboard["activity"][number]["kind"];

const ACTIVITY_ICON: Record<ActivityKind, ReactNode> = {
  review: <Icon.Spark size={14} />,
  upload: <Icon.Upload size={15} />,
  issue_resolved: <Icon.Check size={15} strokeWidth={2} />,
  issue_dismissed: <Icon.Minus size={15} />,
  notice: <Icon.Mail size={15} />,
  document: <Icon.File size={15} />,
  lesson: <Icon.Lesson size={15} />,
};

export function ActivityList({ activity, showProject, className, emptyAction }: { activity: Dashboard["activity"]; showProject: boolean; className?: string; emptyAction?: ReactNode }) {
  const [all, setAll] = useState(false);
  const shown = all ? activity : activity.slice(0, 8);
  return (
    <Card variant="plain" className={className} title="Recent activity" subtitle="Uploads, reviews and decisions, newest first">
      {!activity.length ? (
        <EmptyPanel title="Nothing has happened yet" action={emptyAction}>
          Uploads, reviews, resolved issues and approved notices are listed here as they happen.
        </EmptyPanel>
      ) : (
        <>
          <ol className="border-t border-rule">
            {shown.map((a, i) => {
              const meta = [showProject ? a.project_name : null, a.actor, formatWhen(a.at)].filter(Boolean).join(", ");
              return (
                <li key={`${a.at}-${i}`} className="flex min-h-14 gap-3 border-b border-rule py-3 last:border-b-0">
                  <span className={cn("flex size-8 shrink-0 items-center justify-center rounded-full border border-rule bg-surface", a.kind === "issue_resolved" ? "text-ok" : "text-muted")}>{ACTIVITY_ICON[a.kind] ?? <Icon.Circle size={14} />}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-[14px] leading-5 text-ink [overflow-wrap:anywhere]">{a.text}</span>
                    {meta ? <span className="mt-0.5 block text-[13px] leading-[18px] text-muted">{meta}</span> : null}
                  </span>
                </li>
              );
            })}
          </ol>
          <ShowAll shown={shown.length} total={activity.length} noun="entries" onClick={() => setAll(true)} />
        </>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Review history
// ---------------------------------------------------------------------------

export function ReviewHistory({ reviews, showProject, onOpen, className, emptyAction }: { reviews: Dashboard["reviews"]; showProject: boolean; onOpen: (runId: string) => void; className?: string; emptyAction?: ReactNode }) {
  const [all, setAll] = useState(false);
  const shown = all ? reviews : reviews.slice(0, 6);
  return (
    <Card variant="plain" className={className} title="Review history" subtitle={reviews.length ? "Open a review to read its report" : "Every review that has run, newest first"}>
      {!reviews.length ? (
        <EmptyPanel title="No reviews yet" action={emptyAction}>
          Press Run review on the canvas. Each run is kept here with its report: what was checked, by whom, and what was not completed.
        </EmptyPanel>
      ) : (
        <>
          <ul className="border-t border-rule">
            {shown.map((r) => (
              <li key={r.run_id} className="border-b border-rule last:border-b-0">
                <button type="button" onClick={() => onOpen(r.run_id)} className="group -mx-2 flex min-h-14 w-[calc(100%+16px)] items-center gap-3 rounded-control px-2 py-2.5 text-left transition-colors hover:bg-surface active:bg-sunken">
                  <AvatarStack className="shrink-0">
                    {(r.agent_ids.length ? r.agent_ids : ["coordinator"]).slice(0, 4).map((id) => (
                      <AgentAvatar key={id} id={id} size={24} />
                    ))}
                  </AvatarStack>
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[14px] leading-5 text-ink">
                      <span className="font-medium">{formatWhen(r.started_at) || "Unknown time"}</span>
                      {r.kind === "cross_discipline" ? <Chip>Cross-discipline</Chip> : null}
                      {showProject ? <span className="min-w-0 truncate text-muted">{r.project_name}</span> : null}
                    </span>
                    <span className="mt-0.5 block text-[13px] leading-[18px] text-muted tabular-nums">
                      {plural(r.checks, "check")}, {plural(r.issues, "issue")}
                      {r.not_completed ? <span className="text-warn">, {formatCount(r.not_completed)} not completed</span> : null}
                      {r.duration_s != null ? `, ${formatDuration(r.duration_s)}` : ""}
                    </span>
                  </span>
                  <Icon.ChevronRight size={16} className="shrink-0 text-faint transition-colors group-hover:text-ink" />
                </button>
              </li>
            ))}
          </ul>
          <ShowAll shown={shown.length} total={reviews.length} noun="reviews" onClick={() => setAll(true)} />
        </>
      )}
    </Card>
  );
}
