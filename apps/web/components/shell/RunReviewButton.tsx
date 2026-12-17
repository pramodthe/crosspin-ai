"use client";
/**
 * Run review, at the far right of every project bar: the one green action
 * (docs/ui-redesign-v3.md section 2). One click asks the Coordinator to
 * "Check this set before I issue it" with the reviewers that are included;
 * the chevron beside it opens the list of reviewers, each with a switch.
 * While the agents work it becomes Stop.
 *
 * The review runs on the canvas, where the chat lives. From the dashboard or
 * the knowledge page the button opens the canvas with `?review=1`, and the
 * canvas starts the review as soon as the chat is ready.
 */
import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";
import { useAgents, useProject } from "@/lib/api/hooks";
import { useSession } from "@/lib/agui/session-store";
import { AgentAvatar } from "@/components/agents/AgentAvatar";
import { startReview } from "@/components/chat/run-review";
import { Icon } from "@/components/ui/icons";
import { Popover } from "@/components/ui/overlays";
import { Button, cn, Switch } from "@/components/ui/primitives";

function reviewerLine(a: { id: string; rule_count: number; role: string }): string {
  if (a.rule_count > 0) return `${a.rule_count} ${a.rule_count === 1 ? "rule" : "rules"}`;
  if (a.id === "company-assistant") return "No rules yet. Add your checklist under Company knowledge.";
  if (a.id === "cross-discipline") return "Checks new revisions against the other discipline.";
  return a.role;
}

/** Start the review a `?review=1` link asked for, once the chat and the agents are ready. */
function useReviewFromLink(onCanvas: boolean, ready: boolean) {
  const sendChat = useSession((s) => s.sendChat);
  const done = useRef(false);
  useEffect(() => {
    if (!onCanvas || done.current || !sendChat || !ready) return;
    const url = new URL(window.location.href);
    if (url.searchParams.get("review") !== "1") return;
    done.current = true;
    url.searchParams.delete("review");
    window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
    startReview();
  }, [onCanvas, sendChat, ready]);
}

const SEGMENT = "inline-flex h-8 items-center bg-accent text-accent-ink transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-50";

export function RunReviewButton({ projectId, onCanvas }: { projectId: string; onCanvas: boolean }) {
  const router = useRouter();
  const project = useProject(projectId);
  const agents = useAgents(projectId);
  const excluded = useSession((s) => s.excludedAgentIds);
  const toggle = useSession((s) => s.toggleAgent);
  const running = useSession((s) => s.chat.running);
  const reviewers = (agents.data ?? []).filter((a) => a.kind === "reviewer");
  const included = reviewers.filter((a) => !excluded.includes(a.id));
  const sheets = project.data?.sheets.length ?? 0;
  const rules = included.reduce((n, a) => n + a.rule_count, 0);
  const blocked = sheets === 0 || included.length === 0;
  useReviewFromLink(onCanvas, !!agents.data && sheets > 0);

  if (running && onCanvas) {
    return (
      <Button variant="secondary" size="sm" onClick={() => useSession.getState().stopChat?.()}>
        <Icon.Stop size={14} />
        Stop
      </Button>
    );
  }

  const run = () => {
    if (onCanvas) startReview();
    else router.push(`/p/${projectId}?review=1`);
  };

  return (
    <span className="inline-flex shrink-0 overflow-hidden rounded-control">
      <button
        type="button"
        onClick={run}
        disabled={blocked}
        title={sheets === 0 ? "Upload a drawing set first" : included.length === 0 ? "Include at least one reviewer" : undefined}
        aria-label="Run review"
        className={cn(SEGMENT, "gap-1.5 pr-3 pl-2.5 text-secondary font-medium")}
      >
        <Icon.Review size={16} />
        <span className="hidden sm:inline">Run review</span>
      </button>
      <Popover
        align="end"
        label="Choose reviewers"
        className="w-[min(360px,calc(100vw-16px))]"
        trigger={(props) => (
          <button {...props} type="button" aria-label="Choose who reviews" className={cn(SEGMENT, "border-l border-white/25 px-1.5")}>
            <Icon.ChevronDown size={16} />
          </button>
        )}
      >
        {(close) => (
          <div>
            <div className="px-3 pt-3 pb-1.5">
              <h2 className="text-secondary font-semibold">Who reviews</h2>
              <p className="mt-0.5 text-meta text-muted">Each reviewer marks up what it finds under its own name.</p>
            </div>
            <ul className="px-2">
              {reviewers.map((a) => {
                const on = !excluded.includes(a.id);
                return (
                  <li key={a.id}>
                    <label className="flex min-h-11 cursor-pointer items-center gap-2.5 rounded-control px-2 py-1.5 transition-colors hover:bg-surface-2">
                      <AgentAvatar id={a.id} name={a.name} colour={a.colour} size={24} muted={!on} labelled={false} />
                      <span className="min-w-0 flex-1">
                        <span className={cn("block text-secondary leading-5 font-medium", on ? "text-ink" : "text-muted")}>{a.name}</span>
                        <span className="block text-compact text-muted">{reviewerLine(a)}</span>
                      </span>
                      <Switch checked={on} onChange={() => toggle(a.id)} label={`Include the ${a.name}`} />
                    </label>
                  </li>
                );
              })}
            </ul>
            <div className="mt-1.5 border-t border-rule px-3 pt-2.5 pb-3">
              <p className="text-meta text-muted">
                {sheets === 0
                  ? "Upload a drawing set first."
                  : included.length === 0
                    ? "Include at least one reviewer."
                    : `Checks ${sheets} ${sheets === 1 ? "sheet" : "sheets"} against ${rules} ${rules === 1 ? "rule" : "rules"}${onCanvas ? "" : " on the canvas"}. Agents find and flag; a person decides.`}
              </p>
              <Button
                variant="primary"
                size="sm"
                className="mt-2.5 w-full"
                disabled={blocked}
                onClick={() => {
                  close();
                  run();
                }}
              >
                <Icon.Review size={16} />
                {onCanvas ? "Run review" : "Run review on the canvas"}
              </Button>
            </div>
          </div>
        )}
      </Popover>
    </span>
  );
}
