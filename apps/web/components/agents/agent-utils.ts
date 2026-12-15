/**
 * Small helpers about the project's agents shared by the top bar, the chat
 * and the panels: which reviewers a review includes, and the one-line status
 * shown next to each agent.
 */
import type { AgentOut, FindingOut } from "@/lib/api/types";
import type { ChatItem, ChatState } from "@/lib/agui/chat-state";

export const COORDINATOR_ID = "coordinator";
export const REVIEW_MESSAGE = "Check this set before I issue it";
export const CHECKLIST_REVIEW_MESSAGE = "Check this set against our company checklist.";

/** Return the ids of the reviewers to include in a review: every reviewer not left out. */
export function includedAgentIds(agents: AgentOut[] | undefined, excluded: string[]): string[] {
  return (agents ?? []).filter((a) => a.kind === "reviewer" && !excluded.includes(a.id)).map((a) => a.id);
}

type WorkItem = Extract<ChatItem, { kind: "agentWork" }>;

/** True when a work card's agent has nothing left to do: its run ended, or every step it started is done. */
export function workIsDone(item: WorkItem): boolean {
  if (item.runStatus && item.runStatus !== "running") return true;
  if (item.steps.some((s) => s.status === "started")) return false;
  if (item.checksTotal > 0) return item.checksDone >= item.checksTotal;
  return item.steps.length > 0;
}

/**
 * Return the ids of the agents working right now, for the live rings.
 *
 * The Coordinator works for the whole turn; a reviewer works while its card
 * in the current turn still has a step under way or checks left.
 */
export function workingAgentIds(chat: ChatState): string[] {
  if (!chat.running) return [];
  const ids = new Set<string>([COORDINATOR_ID]);
  for (const item of chat.items) {
    if (item.kind === "agentWork" && item.turnId === chat.runId && !workIsDone(item)) ids.add(item.agentId);
  }
  return Array.from(ids);
}

/**
 * Write the one-line status shown under an agent's name in the roster.
 *
 * Args:
 *     agent: The agent.
 *     opts.included: False when the person left this reviewer out.
 *     opts.chat: The chat state, for live progress.
 *     opts.findings: The project's issues, to count this agent's open ones; undefined while loading.
 *
 * Returns:
 *     E.g. "Ready", "Checking 14 of 40", "Lookup checks", "9 open issues", "Not included".
 */
export function agentStatusLine(agent: AgentOut, opts: { included: boolean; chat: ChatState; findings: FindingOut[] | undefined }): string {
  const { chat } = opts;
  if (agent.kind === "chat") return chat.running ? "Working" : "Ready";
  if (!opts.included) return "Not included";
  if (chat.running) {
    const work = chat.items.find((x): x is WorkItem => x.kind === "agentWork" && x.turnId === chat.runId && x.agentId === agent.id);
    if (work && !workIsDone(work)) {
      if (work.checksTotal > 0 && work.checksDone < work.checksTotal) return `Checking ${work.checksDone} of ${work.checksTotal}`;
      const current = work.steps.find((s) => s.status === "started");
      return current ? current.label : "Working";
    }
  }
  const open = (opts.findings ?? []).filter((f) => f.author_kind === "agent" && f.author_id === agent.id && f.status === "open").length;
  if (open > 0) return `${open} open ${open === 1 ? "issue" : "issues"}`;
  if (agent.rule_count > 0) return `Ready, ${agent.rule_count} ${agent.rule_count === 1 ? "rule" : "rules"}`;
  return "Ready";
}

/**
 * Summarise a finished work card in a few words.
 *
 * Returns:
 *     The parts shown after the agent's name, e.g. ["9 issues", "3 steps"].
 *     An agent that had nothing to check says so instead of "no issues",
 *     which would read as a clean result.
 */
export function workSummary(item: Pick<WorkItem, "issues" | "steps" | "checksTotal">): string[] {
  const n = item.issues.length;
  const steps = `${item.steps.length} ${item.steps.length === 1 ? "step" : "steps"}`;
  if (n > 0) return [`${n} ${n === 1 ? "issue" : "issues"}`, steps];
  if (item.checksTotal === 0 && item.steps.every((s) => s.step === "read")) return ["nothing to check"];
  return ["no issues raised", steps];
}
