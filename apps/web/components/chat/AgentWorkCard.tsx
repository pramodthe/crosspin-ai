"use client";
/**
 * What the reviewers did in one run, as one AI card in the Review tab
 * (docs/ui-redesign-v3.md section 2; reference 1): for each reviewer its
 * avatar and name, then a "Thinking…" timeline of its steps (an icon, a bold
 * title, a grey line on what came of it, joined by a thin line; finished
 * steps get a tick), and the issues it raised as compact rows below.
 *
 * While an agent works its timeline is open and the current step shimmers;
 * once it has finished the timeline folds to one line ("3 steps, 9 issues")
 * that opens again on a click.
 */
import { useState, type ReactNode } from "react";
import type { FindingOut } from "@/lib/api/types";
import type { AgentStepState, AgentWorkItem } from "@/lib/agui/chat-state";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { AgentAvatar } from "@/components/agents/AgentAvatar";
import { workIsDone, workSummary } from "@/components/agents/agent-utils";
import { IssueRow } from "@/components/issues/IssueRow";
import { showIssue } from "@/components/issues/issue-utils";
import { Icon } from "@/components/ui/icons";
import { Chip, cn, ProgressBar, Spinner } from "@/components/ui/primitives";

const ISSUE_PREVIEW = 3;

/** Start a line with a capital, e.g. "nothing to check" -> "Nothing to check". */
function capitalise(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The icon for a step, from its key or (for a tool step) the words of its label. */
function stepIcon(step: AgentStepState): ReactNode {
  const key = step.step;
  const text = `${key} ${step.label}`.toLowerCase();
  if (key === "read" || /\bread/.test(text)) return <Icon.File size={18} />;
  if (key === "lookup" || /lookup|schedule|index/.test(text)) return <Icon.Search size={18} />;
  if (key === "judged" || /judg|look(ed|ing)? at|sheet image/.test(text)) return <Icon.Select size={18} />;
  if (key === "cross" || key === "compare" || /compar|revision|chang/.test(text)) return <Icon.Changes size={18} />;
  if (key === "links" || /link|discipline/.test(text)) return <Icon.Link size={18} />;
  if (key === "report" || /report/.test(text)) return <Icon.Checklist size={18} />;
  return <Icon.Spark size={18} />;
}

/** What a step does, for a step that has not said what came of it yet. */
function stepDescription(step: AgentStepState): string | null {
  if (step.detail) return capitalise(step.detail);
  switch (step.step) {
    case "read":
      return "Reading the sheets, their title blocks and tags.";
    case "lookup":
      return "Checking tags against the schedules and the element index.";
    case "judged":
      return "Looking at each sheet against the rules that need judgement.";
    case "cross":
    case "compare":
      return "Comparing the new revision with the sheets it affects.";
    case "links":
      return "Following links to the other discipline's sheets.";
    default:
      return null;
  }
}

/** One agent's steps as a timeline: icon, title, grey description, a thin line joining them. */
function Timeline({ steps, working, colour }: { steps: AgentStepState[]; working: boolean; colour: string }) {
  return (
    <ol className="mt-1">
      {steps.map((s, i) => {
        const current = s.status === "started" && working;
        const unfinished = s.status === "started" && !working;
        const last = i === steps.length - 1;
        const description = stepDescription(s);
        return (
          <li key={s.step} className="relative flex gap-2.5 pb-2.5 last:pb-0.5">
            {!last ? <span aria-hidden className="absolute top-6 bottom-0.5 left-[9px] w-px bg-rule" /> : null}
            <span className={cn("relative z-[1] flex size-5 shrink-0 items-center justify-center rounded-full bg-surface [&_svg]:size-4", current ? "text-ink" : "text-muted")}>
              {current ? <Spinner className="size-3.5" /> : stepIcon(s)}
            </span>
            <span className="min-w-0 flex-1">
              <span className="flex items-start gap-2">
                <span className={cn("min-w-0 flex-1 text-secondary font-semibold [overflow-wrap:anywhere]", current ? "drc-shimmer" : s.status === "done" ? "text-ink" : "text-muted")}>
                  {s.label}
                  {unfinished ? <span className="font-normal text-warn"> (not finished)</span> : null}
                </span>
                {s.status === "done" ? <Icon.Check size={14} strokeWidth={2.25} className="mt-[3px] shrink-0 text-ok" aria-label="Done" /> : null}
              </span>
              {description ? <span className="block text-meta text-muted [overflow-wrap:anywhere]">{description}</span> : null}
            </span>
            {/* The agent's colour marks whose timeline this is, as a hairline at the icon. */}
            {current ? <span aria-hidden className="absolute top-0 left-0 size-5 rounded-full border-[1.5px]" style={{ borderColor: colour }} /> : null}
          </li>
        );
      })}
    </ol>
  );
}

/** One reviewer's part of the run card. */
function AgentWork({ item, live, issuesById, first, latest }: { item: AgentWorkItem; live: boolean; issuesById: Map<string, FindingOut>; first: boolean; latest: boolean }) {
  const done = workIsDone(item);
  // "Working" needs both: the turn is still streaming and this agent has something left.
  const working = live && !done;
  const stopped = !live && !done;
  const [choice, setChoice] = useState<boolean | null>(null);
  const [allIssues, setAllIssues] = useState(false);
  // The latest run's timelines stay open, so the work is there to read; older runs fold to one line.
  const open = choice ?? (working || latest);
  const selectedId = useCanvasStore((s) => s.selection.findingId);
  const issues = item.issues.map((f) => issuesById.get(f.id) ?? f);
  const shownIssues = allIssues ? issues : issues.slice(0, ISSUE_PREVIEW);
  // A run stopped before this agent reported anything: say so rather than "nothing to check".
  const summary = stopped && item.steps.length === 0 ? ["did not start"] : workSummary(item);

  return (
    <section aria-label={`${item.agentName}: review work`} className={cn("px-3.5 py-3", !first && "border-t border-rule")}>
      <header className="flex items-center gap-2.5">
        <AgentAvatar id={item.agentId} name={item.agentName} colour={item.colour} size={24} live={working} labelled={false} />
        <div className="min-w-0 flex-1">
          <p className="truncate text-secondary font-semibold text-ink">{item.agentName}</p>
          <p className="text-meta text-muted tabular-nums">
            {working ? (item.checksTotal > 0 ? `${item.checksDone} of ${item.checksTotal} checks` : "Starting") : capitalise(summary.join(", "))}
          </p>
        </div>
        {stopped ? <Chip tone="warn">Stopped</Chip> : null}
      </header>

      {working && item.checksTotal > 0 ? <ProgressBar className="mt-2.5" value={item.checksDone} max={item.checksTotal} colour={item.colour} label={`${item.agentName} progress`} /> : null}

      {item.steps.length || working ? (
        <button type="button" aria-expanded={open} onClick={() => setChoice(!open)} className="mt-2 -ml-1 inline-flex h-7 items-center gap-1 rounded-control px-1 text-meta font-medium text-muted transition-colors hover:text-ink">
          <span className={working ? "drc-shimmer" : undefined}>{working ? "Thinking…" : `${item.steps.length} ${item.steps.length === 1 ? "step" : "steps"}`}</span>
          <Icon.ChevronDown size={14} className={cn("transition-transform", open && "rotate-180")} />
        </button>
      ) : null}

      {open ? item.steps.length ? <Timeline steps={item.steps} working={working} colour={item.colour} /> : <p className="drc-shimmer mt-1 text-secondary">Getting ready</p> : null}

      {issues.length ? (
        <div className="mt-2">
          <p className="label-caps mb-1">Raised</p>
          <ul className="-mx-2">
            {shownIssues.map((f) => (
              <li key={f.id}>
                <IssueRow finding={f} showAuthor={false} selected={f.id === selectedId} onSelect={(x) => showIssue(x)} />
              </li>
            ))}
          </ul>
          {issues.length > shownIssues.length ? (
            <button type="button" onClick={() => setAllIssues(true)} className="mt-1 h-7 rounded-control px-1 text-meta font-medium text-accent hover:underline">
              Show all {issues.length} issues
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

/**
 * The reviewers' work in one run, as one AI card: a title with the number of
 * issues raised, then each reviewer's timeline and issues.
 */
export function WorkGroup({ items, live, issuesById, latest = false }: { items: AgentWorkItem[]; live: (item: AgentWorkItem) => boolean; issuesById: Map<string, FindingOut>; latest?: boolean }) {
  const working = items.some((w) => live(w) && !workIsDone(w));
  const issues = items.reduce((n, w) => n + w.issues.length, 0);
  const cross = items.every((w) => w.agentId === "cross-discipline");
  return (
    <section aria-label="The agents' work" className="ai-border overflow-hidden rounded-card shadow-none">
      <header className="flex items-baseline justify-between gap-3 px-3.5 pt-3">
        <h3 className="text-secondary font-semibold text-ink">{cross ? "Cross-discipline check" : "Set review"}</h3>
        <span className="shrink-0 text-meta text-muted tabular-nums">{working ? `${items.length} ${items.length === 1 ? "agent" : "agents"} working` : `${issues} ${issues === 1 ? "issue" : "issues"}`}</span>
      </header>
      {items.map((item, i) => (
        <AgentWork key={item.id} item={item} live={live(item)} issuesById={issuesById} first={i === 0} latest={latest} />
      ))}
    </section>
  );
}

/** A single reviewer's work outside a run group (kept for the feed's single items). */
export function AgentWorkCard({ item, live, issuesById }: { item: AgentWorkItem; live: boolean; issuesById: Map<string, FindingOut> }) {
  return <WorkGroup items={[item]} live={() => live} issuesById={issuesById} />;
}
