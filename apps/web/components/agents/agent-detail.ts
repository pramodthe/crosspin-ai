/**
 * Words for the agent detail sheet: when an agent runs, what it reviews, its
 * limits, and its tools grouped by where they act. Pure, so the wording is
 * tested without a browser.
 */
import type { AgentDetail, Discipline } from "@/lib/api/types";

const TRIGGER_TEXT: Record<string, string> = {
  on_request: "When you ask for it: Run review, or a request in the chat",
  on_revision: "When a new revision of a sheet is uploaded",
  on_company_document: "When a company document is added",
};

/** Say when an agent runs, one line per trigger; an unknown trigger is shown in words, e.g. "On schedule". */
export function triggerLines(triggers: string[] | null | undefined): string[] {
  return (triggers ?? []).map((t) => {
    if (TRIGGER_TEXT[t]) return TRIGGER_TEXT[t];
    const words = t.replace(/_/g, " ").trim();
    return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Unknown trigger";
  });
}

const DISCIPLINE_WORD: Record<Discipline, string> = { architectural: "architectural", structural: "structural" };

/**
 * Say what an agent reviews.
 *
 * Returns:
 *     E.g. "Architectural sheets" or "Architectural and structural sheets".
 *     For the chat agent, which reviews nothing itself, a sentence saying so.
 */
export function scopeLine(agent: Pick<AgentDetail, "kind" | "scope">): string {
  const words = (agent.scope?.disciplines ?? []).map((d) => DISCIPLINE_WORD[d] ?? String(d));
  if (!words.length) {
    return agent.kind === "chat" ? "It does not review sheets itself. It answers questions about the set and hands reviews to the reviewers." : "No discipline is set, so it has no sheets to review.";
  }
  const list = words.length === 1 ? words[0] : `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`;
  return `${list.charAt(0).toUpperCase()}${list.slice(1)} sheets`;
}

/** Say an agent's limits in plain words, one line each. */
export function limitLines(limits: AgentDetail["limits"] | null | undefined): string[] {
  if (!limits) return [];
  const out: string[] = [];
  if (typeof limits.max_findings_per_rule === "number") out.push(`Raises at most ${limits.max_findings_per_rule} ${limits.max_findings_per_rule === 1 ? "issue" : "issues"} per rule in one review`);
  if (typeof limits.min_confidence === "number") out.push(`Drops anything it is less than ${Math.round(limits.min_confidence * 100)}% confident in`);
  return out;
}

/** Write a tool's name for people, e.g. "search_knowledge" becomes "Search knowledge". */
export function toolTitle(name: string): string {
  const words = (name ?? "").replace(/_/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Unnamed tool";
}

export interface ToolGroup {
  kind: "server" | "browser";
  title: string;
  /** One line on what tools of this kind can touch. */
  note: string;
  tools: AgentDetail["tools"];
}

/**
 * Group an agent's tools by where they act.
 *
 * Returns:
 *     "Reads and checks" (server tools) then "Acts on the canvas" (browser
 *     tools), each with its tools in the order given. A group with no tools
 *     is left out; empty when the agent has none.
 */
export function toolGroups(tools: AgentDetail["tools"] | null | undefined): ToolGroup[] {
  const list = tools ?? [];
  const groups: ToolGroup[] = [
    { kind: "server", title: "Reads and checks", note: "Run on the server against the project's data.", tools: list.filter((t) => t.kind === "server") },
    { kind: "browser", title: "Acts on the canvas", note: "Run in your browser and change only what you see.", tools: list.filter((t) => t.kind === "browser") },
  ];
  return groups.filter((g) => g.tools.length > 0);
}

/** The line that closes the tools list: the list is the whole allowance. */
export const TOOLS_REFUSED_LINE = "Anything not listed here is refused by the server.";
