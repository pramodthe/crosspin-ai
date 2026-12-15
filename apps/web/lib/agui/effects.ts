/**
 * Side effects of AG-UI events outside the chat transcript.
 *
 * Browser tool calls run on the canvas when they end; new findings go
 * straight into the findings query so their pins appear at once; agent
 * presence frames and change highlights go to the canvas store. Everything
 * is injected, so tests can check the calls without React or a network.
 */
import type { AgUiEvent, AgentPresence, FindingOut, RevisionChanges } from "../api/types";
import { dispatchBrowserTool, isBrowserTool, type BrowserToolActions } from "../agent-tools/dispatch";
import type { ChangeHighlight } from "../store/canvas-store";
import type { ChatState } from "./chat-state";

export interface EffectDeps {
  tools: BrowserToolActions;
  upsertPresence: (p: AgentPresence) => void;
  clearPresence: () => void;
  setChangeHighlights: (changes: ChangeHighlight[]) => void;
  /** Insert or replace a finding in the cached findings list. */
  upsertFinding: (finding: FindingOut) => void;
  /** Remember detected changes for the changes panel. */
  mergeChanges: (changes: RevisionChanges[]) => void;
  /** Refetch server data after the run changed it. */
  invalidate: (what: "findings" | "notices" | "project" | "latestRun" | "rules") => void;
}

/** Turn revision changes into canvas change highlights. */
export function changesToHighlights(changes: RevisionChanges[]): ChangeHighlight[] {
  const out: ChangeHighlight[] = [];
  for (const c of changes) {
    for (const e of c.element_changes ?? []) {
      out.push({
        sheetRevisionId: e.kind === "removed" ? c.old_revision_id : c.new_revision_id,
        bboxPt: e.bbox_pt,
        label: e.description || `${e.tag ?? e.element_type} ${e.kind}`,
        kind: e.kind,
      });
    }
    for (const r of c.regions ?? []) {
      out.push({
        sheetRevisionId: r.kind === "removed" ? c.old_revision_id : c.new_revision_id,
        bboxPt: r.bbox_pt,
        label: r.near_tag ? `Line work ${r.kind} near ${r.near_tag}` : `Line work ${r.kind}`,
        kind: r.kind,
      });
    }
  }
  return out;
}

/**
 * Run the side effects of one event.
 *
 * Args:
 *     event: The event just received.
 *     state: The chat state after the event was reduced (holds tool call args).
 *     deps: Where the effects go.
 */
export function applyEventEffects(event: AgUiEvent, state: ChatState, deps: EffectDeps): void {
  switch (event.type) {
    case "TOOL_CALL_END": {
      const call = state.toolCalls[event.toolCallId];
      if (!call) return;
      // Server tools (query_elements, start_review, ...) only get an action line.
      if (isBrowserTool(call.name)) dispatchBrowserTool(call.name, call.args, call.id, deps.tools);
      return;
    }
    case "RUN_FINISHED":
    case "RUN_ERROR":
      deps.clearPresence();
      deps.invalidate("findings");
      return;
    case "CUSTOM":
      switch (event.name) {
        case "finding.created":
        case "finding.updated":
          if (event.value) deps.upsertFinding(event.value as FindingOut);
          return;
        case "agent.presence":
          if (event.value) deps.upsertPresence(event.value as AgentPresence);
          return;
        case "changes.detected": {
          const changes = Array.isArray(event.value) ? (event.value as RevisionChanges[]) : [];
          if (!changes.length) return;
          deps.mergeChanges(changes);
          deps.setChangeHighlights(changesToHighlights(changes));
          return;
        }
        case "notice.drafted":
          deps.invalidate("notices");
          return;
        case "run.report":
          deps.invalidate("latestRun");
          deps.invalidate("rules");
          return;
        default:
          return;
      }
    default:
      return;
  }
}
