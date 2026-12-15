"use client";
/**
 * The Review feed's items (docs/ui-redesign-v3.md section 2). Every item says
 * who it is from, with that author's avatar and name: a person's message, a
 * Coordinator reply (with citation chips for the sources it looked up), the
 * Coordinator's tool calls as a "Thinking…" timeline (reference 1), the
 * reviewers' work card, the run report, notice and changes cards, proposed
 * rules, errors and notes. Cards an agent wrote wear the AI gradient frame.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { api } from "@/lib/api/client";
import { qk } from "@/lib/api/hooks";
import type { AgentOut, FindingOut, RevisionChanges, RuleListOut } from "@/lib/api/types";
import type { ChatItem, ToolCallState } from "@/lib/agui/chat-state";
import { describeToolCall, type SheetLabel } from "@/lib/agent-tools/describe";
import { changesToHighlights } from "@/lib/agui/effects";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { useSession } from "@/lib/agui/session-store";
import { agentIdentity } from "@/lib/agents/identity";
import { AgentAvatar, PersonAvatar } from "@/components/agents/AgentAvatar";
import { CHECKLIST_REVIEW_MESSAGE, COORDINATOR_ID } from "@/components/agents/agent-utils";
import { IssueRow } from "@/components/issues/IssueRow";
import { showIssue } from "@/components/issues/issue-utils";
import { useLayout } from "@/components/panels/layout-store";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { Button, Chip, cn, ErrorText, Spinner } from "@/components/ui/primitives";
import { WorkGroup } from "./AgentWorkCard";
import { CitationChips } from "./Citations";
import { Markdown } from "./Markdown";
import { NoticeCard } from "./NoticeCard";
import { ReportCard } from "./RunCards";

/** Looks an agent up by id for its name and colour; falls back to the built-in identity. */
export type AgentLookup = (id: string) => { id: string; name: string; colour: string };

export function agentLookup(agents: AgentOut[] | undefined): AgentLookup {
  return (id) => {
    const a = agents?.find((x) => x.id === id);
    const who = agentIdentity(id, a);
    return { id, name: who.name, colour: who.colour };
  };
}

/** A small "who did what" line: a 20 px avatar, the name in ink, then what they did. */
function ActionLine({ avatar, name, children, working = false, tone = "default" }: { avatar: ReactNode; name: string; children: ReactNode; working?: boolean; tone?: "default" | "warn" }) {
  return (
    <p className="flex items-start gap-2.5 text-[15px] leading-6">
      <span className="mt-0.5 flex shrink-0">{avatar}</span>
      <span className={cn("min-w-0 break-words", tone === "warn" ? "text-warn" : "text-muted")}>
        <span className="font-semibold text-ink">{name}</span> <span className={working ? "drc-shimmer" : undefined}>{children}</span>
      </span>
    </p>
  );
}

/** A line from the app itself (not an agent): a note or a warning. */
function SystemLine({ text, tone }: { text: string; tone: "info" | "success" | "warning" }) {
  return (
    <p className={cn("flex items-start gap-2.5 text-[15px] leading-6", tone === "warning" ? "text-warn" : "text-muted")}>
      <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center">{tone === "warning" ? <Icon.Warning size={18} /> : tone === "success" ? <Icon.Check size={18} className="text-ok" strokeWidth={2.25} /> : <Icon.Info size={18} className="text-faint" />}</span>
      <span className="min-w-0 break-words">{text}</span>
    </p>
  );
}

/** The header of a card an agent wrote: its avatar, then its name and what it did. */
function AgentHeader({ who, children, end }: { who: { id: string; name: string; colour: string }; children: ReactNode; end?: ReactNode }) {
  return (
    <header className="flex items-center gap-3 px-5 pt-4 pb-3">
      <AgentAvatar id={who.id} name={who.name} colour={who.colour} size={32} labelled={false} />
      <div className="min-w-0 flex-1">
        <p className="truncate text-[16px] leading-6 font-semibold text-ink">{who.name}</p>
        <p className="text-[14px] leading-5 text-muted">{children}</p>
      </div>
      {end}
    </header>
  );
}

/**
 * The Coordinator's tool calls of one turn as a timeline (reference 1): each
 * step an icon, a bold line on what it did, and a thin line joining them;
 * the step under way shimmers, finished steps get a tick.
 */
export function CoordinatorSteps({ items, ctx }: { items: ChatItem[]; ctx: FeedContext }) {
  const who = agentLookup(ctx.agents)(COORDINATOR_ID);
  const steps = items.flatMap((item) => {
    if (item.kind === "action") return [{ id: item.id, text: item.text.charAt(0).toUpperCase() + item.text.slice(1), state: "done" as const }];
    if (item.kind !== "tool") return [];
    const call = ctx.toolCalls[item.toolCallId];
    if (!call) return [];
    const text = describeToolCall(call.name, call.args, call.ended, ctx.sheetLabel);
    const state = call.ended ? ("done" as const) : ctx.running ? ("working" as const) : ("stopped" as const);
    return [{ id: item.id, text: text.charAt(0).toUpperCase() + text.slice(1), state }];
  });
  if (!steps.length) return null;
  const working = steps.some((s) => s.state === "working");
  return (
    <section aria-label={`${who.name}: what it did`}>
      <p className="flex items-center gap-2.5 text-[15px] leading-6">
        <AgentAvatar id={who.id} name={who.name} colour={who.colour} size={20} live={working} labelled={false} />
        <span className="font-semibold text-ink">{who.name}</span>
        <span className={working ? "drc-shimmer" : "text-muted"}>{working ? "Thinking…" : `${steps.length} ${steps.length === 1 ? "step" : "steps"}`}</span>
      </p>
      <ol className="mt-2 ml-0.5">
        {steps.map((s, i) => (
          <li key={s.id} className="relative flex gap-3 pb-2.5 last:pb-0">
            {i < steps.length - 1 ? <span aria-hidden className="absolute top-6 bottom-0 left-[9px] w-px bg-rule" /> : null}
            <span className="relative z-[1] mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-surface text-muted">
              {s.state === "working" ? <Spinner className="size-3.5" /> : s.state === "done" ? <Icon.Check size={16} strokeWidth={2.25} className="text-ok" /> : <Icon.Minus size={16} className="text-warn" />}
            </span>
            <span className={cn("min-w-0 flex-1 text-[15px] leading-6 [overflow-wrap:anywhere]", s.state === "working" ? "drc-shimmer font-medium" : s.state === "stopped" ? "text-warn" : "text-ink")}>
              {s.text}
              {s.state === "stopped" ? " (not finished)" : ""}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function ChangesCard({ changes, who }: { changes: RevisionChanges[]; who: { id: string; name: string; colour: string } }) {
  return (
    <section aria-label="Revision changes" className="ai-border overflow-hidden rounded-card shadow-none">
      <AgentHeader who={who}>compared the revisions</AgentHeader>
      <ul className="border-t border-rule px-2 py-2">
        {changes.map((c) => {
          const n = c.element_changes.length + c.regions.length;
          return (
            <li key={`${c.sheet_id}-${c.new_revision_id}`}>
              <button
                type="button"
                className="flex min-h-11 w-full items-center gap-2.5 rounded-control px-3 text-left transition-colors hover:bg-surface-2 active:bg-sunken"
                onClick={() => {
                  const h = changesToHighlights([c]);
                  const s = useCanvasStore.getState();
                  s.setChangeHighlights(h);
                  if (!s.overlayVisibility.changes) s.setOverlayVisibility("changes", true);
                  s.focus(h[0]?.sheetRevisionId ?? c.new_revision_id, h[0]?.bboxPt ?? null);
                }}
              >
                <span className="text-[15px] font-semibold tabular-nums">{c.sheet_number}</span>
                <span className="inline-flex items-center gap-1 text-[14px] text-muted tabular-nums">
                  Rev {c.old_revision ?? "–"}
                  <Icon.ArrowRight size={14} className="text-faint" />
                  Rev {c.new_revision ?? "–"}
                </span>
                <span className="flex-1" />
                <span className="text-[14px] text-muted tabular-nums">
                  {n} {n === 1 ? "change" : "changes"}
                </span>
                <Icon.Target size={16} className="text-faint" />
              </button>
            </li>
          );
        })}
      </ul>
      <footer className="border-t border-rule px-5 py-2.5">
        <button type="button" onClick={() => useLayout.getState().showRight("changes")} className="inline-flex h-8 items-center gap-1.5 rounded-control text-[15px] font-medium text-accent hover:underline">
          See every change
          <Icon.ArrowRight size={16} />
        </button>
      </footer>
    </section>
  );
}

/** The checklist's proposed rules, to confirm before the Company assistant uses them (R16.4). */
function RuleProposalCard({ ruleList, discarded, fileName, projectId, who }: { ruleList: RuleListOut; discarded: number; fileName: string; projectId: string; who: { id: string; name: string; colour: string } }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const pending = ruleList.rules.filter((r) => !r.confirmed);
  const [done, setDone] = useState(pending.length === 0);
  const n = ruleList.rules.length;
  const confirm = useMutation({
    mutationFn: () => Promise.all(pending.map((r) => api.patchRule(r.id, { confirmed: true }))),
    onSuccess: () => {
      setDone(true);
      void queryClient.invalidateQueries({ queryKey: qk.ruleLists(projectId) });
      void queryClient.invalidateQueries({ queryKey: qk.agents(projectId) });
      useSession.getState().sendChat?.(CHECKLIST_REVIEW_MESSAGE);
    },
  });
  return (
    <section aria-label="Proposed rules" className="ai-border overflow-hidden rounded-card shadow-none">
      <AgentHeader who={who} end={done ? <Chip tone="ok">Confirmed</Chip> : null}>
        proposed {n} {n === 1 ? "rule" : "rules"} from <span className="text-ink [overflow-wrap:anywhere]">{fileName}</span>
      </AgentHeader>
      <div className="border-t border-rule px-5 py-3">
        <p className="text-[15px] leading-snug text-muted">
          Each rule quotes its line in the document.
          {discarded ? ` ${discarded} were discarded because the quote was not found word for word.` : ""} Confirm them before reviews use them.
        </p>
        <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="mt-1.5 -ml-1 inline-flex h-8 items-center gap-1 rounded-control px-1 text-[15px] font-medium text-ink transition-colors hover:bg-surface-2">
          <Icon.ChevronRight size={16} className={cn("text-muted transition-transform", open && "rotate-90")} />
          {open ? "Hide the rules" : "Read the rules"}
        </button>
        {open ? (
          <ol className="mt-1 space-y-2.5 pb-1">
            {ruleList.rules.map((r, i) => (
              <li key={r.id} className="flex gap-2 text-[14px] leading-snug">
                <span className="w-4 shrink-0 text-right text-faint tabular-nums">{i + 1}</span>
                <span className="min-w-0">
                  <span className="block text-ink">{r.text}</span>
                  {r.source_quote ? (
                    <span className="mt-0.5 block text-muted">
                      “{r.source_quote}”{r.source_page != null ? `, page ${r.source_page}` : ""}
                    </span>
                  ) : null}
                </span>
              </li>
            ))}
          </ol>
        ) : null}
        <ErrorText className="mt-2">{confirm.error ? errorMessage(confirm.error) : null}</ErrorText>
      </div>
      <footer className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 border-t border-rule px-5 py-3">
        {done ? (
          !confirm.isSuccess ? (
            <Button size="sm" onClick={() => useSession.getState().sendChat?.(CHECKLIST_REVIEW_MESSAGE)}>
              Check the set against it
            </Button>
          ) : (
            <span className="text-[14px] text-muted">The set is being checked against it.</span>
          )
        ) : (
          <>
            <Button size="sm" variant="primary" busy={confirm.isPending} onClick={() => confirm.mutate()}>
              Confirm all {pending.length} and check the set
            </Button>
            <button type="button" onClick={() => useLayout.getState().showRight("knowledge")} className="text-[14px] font-medium text-accent hover:underline">
              Review one by one
            </button>
          </>
        )}
      </footer>
    </section>
  );
}

/** Issues that arrived outside any reviewer's work card: listed with their authors. */
function LooseIssues({ findings, issuesById }: { findings: FindingOut[]; issuesById: Map<string, FindingOut> }) {
  const selectedId = useCanvasStore((s) => s.selection.findingId);
  const [all, setAll] = useState(false);
  const list = findings.map((f) => issuesById.get(f.id) ?? f);
  const shown = all ? list : list.slice(0, 6);
  return (
    <section aria-label="Issues" className="rounded-card border border-rule bg-surface px-2 py-2">
      <ul>
        {shown.map((f) => (
          <li key={f.id}>
            <IssueRow finding={f} selected={f.id === selectedId} onSelect={(x) => showIssue(x)} />
          </li>
        ))}
      </ul>
      {list.length > shown.length ? (
        <button type="button" onClick={() => setAll(true)} className="h-9 rounded-control px-2 text-[15px] font-medium text-accent hover:underline">
          Show all {list.length} issues
        </button>
      ) : null}
    </section>
  );
}

export interface FeedContext {
  toolCalls: Record<string, ToolCallState>;
  sheetLabel: SheetLabel;
  agents: AgentOut[] | undefined;
  projectId: string;
  /** Whether a reply is streaming now, and for which turn. */
  running: boolean;
  turnId: string | null;
  /** The person's display name, for their messages. */
  me: string;
  /** The current issues by id, so rows show today's status rather than the status when they arrived. */
  issuesById: Map<string, FindingOut>;
}

/** True for the Coordinator's tool calls and actions, which the feed gathers into one timeline. */
export function isStep(item: ChatItem): boolean {
  return item.kind === "tool" || item.kind === "action";
}

/** True for the small one-line items, which sit closer together than messages and cards. */
export function isLine(item: ChatItem): boolean {
  return item.kind === "note" || (item.kind === "user" && item.text.startsWith("[event]"));
}

export function FeedItem({ item, ctx }: { item: ChatItem; ctx: FeedContext }) {
  const who = agentLookup(ctx.agents);
  const coordinator = who(COORDINATOR_ID);
  const coordinatorAvatar = <AgentAvatar id={coordinator.id} name={coordinator.name} colour={coordinator.colour} size={20} labelled={false} />;

  switch (item.kind) {
    case "user": {
      if (item.text.startsWith("[event]")) {
        const text = item.text.replace(/^\[event\]\s*/, "");
        const upload = /^Revision uploaded:\s*/i.exec(text);
        return (
          <ActionLine avatar={<PersonAvatar name={ctx.me} size={20} labelled={false} />} name={ctx.me}>
            {upload ? `uploaded a new revision: ${text.slice(upload[0].length)}` : text}
          </ActionLine>
        );
      }
      return (
        <div className="flex flex-col items-end">
          <p className="max-w-[88%] rounded-[16px] rounded-br-[6px] bg-sunken px-4 py-3 text-[16px] leading-relaxed whitespace-pre-wrap text-ink [overflow-wrap:anywhere]">{item.text}</p>
        </div>
      );
    }
    case "assistant":
      if (!item.text && !item.streaming) return null;
      return (
        // A reply is text, not a card: the agent's avatar and name, then what it said.
        <div>
          <p className="flex items-center gap-2.5 text-[15px] leading-6 font-semibold text-ink">
            <AgentAvatar id={coordinator.id} name={coordinator.name} colour={coordinator.colour} size={20} live={item.streaming} labelled={false} />
            {coordinator.name}
          </p>
          <div className="mt-1.5 min-w-0 [overflow-wrap:anywhere]">
            {item.text ? <Markdown text={item.text} /> : <p className="drc-shimmer text-[16px] leading-relaxed">Thinking…</p>}
            {item.citations?.length ? <CitationChips hits={item.citations} projectId={ctx.projectId} /> : null}
          </div>
        </div>
      );
    case "citations":
      return (
        <div>
          <ActionLine avatar={coordinatorAvatar} name={coordinator.name}>
            looked these up in the knowledge base
          </ActionLine>
          <CitationChips hits={item.hits} projectId={ctx.projectId} className="pl-[30px]" />
        </div>
      );
    case "tool":
    case "action":
      return <CoordinatorSteps items={[item]} ctx={ctx} />;
    case "agentWork":
      return <WorkGroup items={[item]} live={(w) => ctx.running && w.turnId === ctx.turnId} issuesById={ctx.issuesById} />;
    case "findings":
      return <LooseIssues findings={item.findings} issuesById={ctx.issuesById} />;
    case "report":
      return <ReportCard report={item.report} agents={ctx.agents} />;
    case "notice": {
      const author = who("cross-discipline");
      return <NoticeCard notice={item.notice} projectId={ctx.projectId} authorName={author.name} authorColour={author.colour} />;
    }
    case "changes":
      return <ChangesCard changes={item.changes} who={who("cross-discipline")} />;
    case "rules":
      return <RuleProposalCard ruleList={item.ruleList} discarded={item.discarded} fileName={item.fileName} projectId={ctx.projectId} who={who("company-assistant")} />;
    case "error":
      return <ErrorText>{item.message}</ErrorText>;
    case "note":
      return <SystemLine text={item.text} tone={item.tone} />;
  }
}
