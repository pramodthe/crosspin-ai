"use client";
/**
 * The Review tab (docs/ui-redesign-v3.md section 2; reference 1; R11, R12,
 * R19): the conversation with the Coordinator and everything the agents do,
 * each item attributed to its author, then the prompt box with the
 * suggestion chips and the standing notice.
 *
 * The Coordinator's tool calls gather into one "Thinking…" timeline per turn;
 * the reviewers' work of one run gathers into one AI card.
 *
 * The chat controller itself lives in the workspace (it must keep running
 * when this view is swapped for another); this view sends and stops through
 * the session store.
 */
import { useCallback, useEffect, useMemo, useRef } from "react";
import { useAgents, useFindings } from "@/lib/api/hooks";
import type { FindingOut, ProjectDetail } from "@/lib/api/types";
import type { AgentWorkItem, ChatItem } from "@/lib/agui/chat-state";
import { useSession } from "@/lib/agui/session-store";
import { CollapseRight } from "@/components/panels/CollapseRight";
import { labelFor, revisionIndex } from "@/components/panels/project-utils";
import { StandingNotice } from "@/components/ui/notices";
import { cn, PanelHeader } from "@/components/ui/primitives";
import { Composer } from "./Composer";
import { WorkGroup } from "./AgentWorkCard";
import { CoordinatorSteps, FeedItem, isLine, isStep, type FeedContext } from "./FeedItems";
import { Suggestions } from "./Suggestions";

/**
 * Group the feed for display: work cards that follow one another (the
 * reviewers of one run) become one group, and so do the Coordinator's tool
 * calls and actions; every other item stands alone.
 */
export function groupFeed(items: ChatItem[]): ChatItem[][] {
  const out: ChatItem[][] = [];
  for (const item of items) {
    const last = out[out.length - 1];
    if (item.kind === "agentWork" && last && last[0].kind === "agentWork") last.push(item);
    else if (isStep(item) && last && isStep(last[0])) last.push(item);
    else out.push([item]);
  }
  return out;
}

export function ReviewView({ project }: { project: ProjectDetail }) {
  const projectId = project.project.id;
  const chat = useSession((s) => s.chat);
  const me = useSession((s) => s.displayName) || "Guest";
  const agents = useAgents(projectId);
  const findings = useFindings(projectId);
  const scroller = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);

  const index = useMemo(() => revisionIndex(project), [project]);
  const sheetLabel = useCallback((id: string) => labelFor(index.get(id)), [index]);
  const issuesById = useMemo(() => new Map<string, FindingOut>((findings.data ?? []).map((f) => [f.id, f])), [findings.data]);

  // Follow new content unless the person has scrolled up to read.
  const last = chat.items[chat.items.length - 1];
  const lastSize = last && last.kind === "assistant" ? last.text.length : 0;
  const hasItems = chat.items.length > 0;
  const hasItemsRef = useRef(hasItems);
  useEffect(() => {
    hasItemsRef.current = hasItems;
    const el = scroller.current;
    // The empty state reads from the top; a conversation follows its newest item.
    if (el && stickToBottom.current && hasItems) el.scrollTop = el.scrollHeight;
  }, [hasItems, chat.items.length, lastSize]);

  // Cards (work, report, notice) grow after they are added; keep following them.
  const content = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = scroller.current;
    const inner = content.current;
    if (!el || !inner || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      if (stickToBottom.current && hasItemsRef.current) el.scrollTop = el.scrollHeight;
    });
    ro.observe(inner);
    return () => ro.disconnect();
  }, []);

  // Any new request (typed or a suggestion chip) jumps back to the latest reply.
  const send = useCallback((text: string) => {
    stickToBottom.current = true;
    useSession.getState().sendChat?.(text);
  }, []);
  const stop = useCallback(() => useSession.getState().stopChat?.(), []);

  const ctx: FeedContext = {
    toolCalls: chat.toolCalls,
    sheetLabel,
    agents: agents.data,
    projectId,
    running: chat.running,
    turnId: chat.runId,
    me,
    issuesById,
  };
  const empty = chat.items.length === 0;
  const noSheets = project.sheets.length === 0 && project.unassigned_revisions.length === 0;
  const groups = useMemo(() => groupFeed(chat.items), [chat.items]);
  const lastWork = groups.map((g) => g[0].kind).lastIndexOf("agentWork");
  const reviewers = (agents.data ?? []).filter((a) => a.kind === "reviewer").length;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PanelHeader
        leading={<CollapseRight />}
        title="Review"
        count={chat.running ? <span className="drc-shimmer font-medium">Working…</span> : reviewers ? `${reviewers} reviewers` : null}
      />

      <div
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget;
          stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
        }}
        className="scroll-thin min-h-0 flex-1 overflow-y-auto px-5 py-5"
        aria-live="polite"
        aria-busy={chat.running}
      >
        <div ref={content}>
          {empty ? (
            noSheets ? (
              <div>
                <p className="text-[18px] leading-7 font-semibold text-ink">Upload a drawing set to begin</p>
                <p className="mt-2 text-[16px] leading-relaxed text-muted">Use Upload PDF in the sheet menu at the top, or drop a PDF on the drawing. Once the sheets are read, ask the agents here to review them.</p>
              </div>
            ) : (
              <div>
                <p className="text-[18px] leading-7 font-semibold text-ink">Ask the agents to review this set</p>
                <p className="mt-2 text-[16px] leading-relaxed text-muted">The Coordinator answers here and works on the drawing as it does. Each reviewer marks up what it finds under its own name.</p>
                <div className="mt-5">
                  <Suggestions project={project} send={send} disabled={chat.running} collapsible={false} />
                </div>
              </div>
            )
          ) : (
            groups.map((group, i) => {
              const prev = groups[i - 1];
              const first = group[0];
              const tight = prev && isLine(first) && isLine(prev[prev.length - 1]);
              return (
                <div key={first.id} className={cn("empty:hidden", i === 0 ? null : tight ? "mt-2" : "mt-6")}>
                  {first.kind === "agentWork" ? (
                    <WorkGroup items={group as AgentWorkItem[]} live={(w) => chat.running && w.turnId === chat.runId} issuesById={issuesById} latest={i === lastWork} />
                  ) : isStep(first) ? (
                    <CoordinatorSteps items={group} ctx={ctx} />
                  ) : (
                    <FeedItem item={first} ctx={ctx} />
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>

      <div className="shrink-0 px-4 pt-3 pb-4">
        {!empty ? <Suggestions project={project} send={send} disabled={chat.running} collapsible /> : null}
        <Composer running={chat.running} onSend={send} onStop={stop} />
        <StandingNotice className="mt-2.5 px-1" />
      </div>
    </div>
  );
}
