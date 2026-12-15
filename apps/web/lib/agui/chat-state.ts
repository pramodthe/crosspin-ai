/**
 * Chat state for the Review panel, as a pure reducer over AG-UI events and a
 * few local actions (user message sent, run stopped, errors, notes).
 *
 * The reducer keeps the transcript as a list of items in display order:
 * user and assistant messages, one action line per tool call or `action`
 * event, one work card per reviewer and run (its steps from `agent.step`,
 * its progress from `run.progress`, the issues it raised), the run report
 * card, notice cards, errors and notes. Sources the Coordinator looked up
 * (`knowledge.cited`) ride on its reply as citations. It never calls the
 * network or the canvas; side effects live in `effects.ts`.
 */
import type { AgUiEvent, AgUiMessage, AgentStep, FindingOut, KnowledgeHit, NoticeOut, RevisionChanges, RuleListOut, RunProgressState, RunReport } from "../api/types";

/** The most sources shown under one reply. */
export const MAX_CITATIONS = 8;

export interface ToolCallState {
  id: string;
  name: string;
  args: string;
  ended: boolean;
  result: string | null;
}

/** One stage of a reviewer's work, e.g. "Lookup checks", started or done. */
export interface AgentStepState {
  /** The stage's key, e.g. "read", "lookup", "judged", "cross", "compare", "links". */
  step: string;
  label: string;
  status: "started" | "done";
  /** What came of it, e.g. "7 rules, 9 issues so far"; null when nothing was reported. */
  detail: string | null;
}

/**
 * What one reviewer did in one run: the card the chat shows per agent.
 *
 * `runId` is the server's review run; it is null for work outside a review
 * run (the cross-discipline check after an upload). `turnId` is the chat
 * turn the work belongs to, so the card knows when its turn has ended.
 */
export interface AgentWorkItem {
  kind: "agentWork";
  id: string;
  turnId: string | null;
  runId: string | null;
  agentId: string;
  agentName: string;
  colour: string;
  steps: AgentStepState[];
  checksDone: number;
  checksTotal: number;
  /** The run's state from `run.progress`; null when the work has no run progress. */
  runStatus: RunProgressState["status"] | null;
  /** The issues this agent raised in this run, in the order they arrived. */
  issues: FindingOut[];
}

export type ChatItem =
  | { kind: "user"; id: string; text: string }
  /** `citations`: the sources the Coordinator looked up for this reply, best first; absent when it cited none. */
  | { kind: "assistant"; id: string; text: string; streaming: boolean; citations?: KnowledgeHit[] }
  /** Sources looked up in a turn that ended without a reply to hang them on. */
  | { kind: "citations"; id: string; hits: KnowledgeHit[] }
  | { kind: "tool"; id: string; toolCallId: string }
  | { kind: "action"; id: string; text: string }
  | AgentWorkItem
  | { kind: "findings"; id: string; findings: FindingOut[] }
  | { kind: "report"; id: string; report: RunReport }
  | { kind: "notice"; id: string; notice: NoticeOut }
  | { kind: "changes"; id: string; changes: RevisionChanges[] }
  | { kind: "error"; id: string; message: string }
  | { kind: "note"; id: string; text: string; tone: "info" | "success" | "warning" }
  | { kind: "rules"; id: string; ruleList: RuleListOut; discarded: number; fileName: string };

export interface ChatState {
  threadId: string;
  items: ChatItem[];
  toolCalls: Record<string, ToolCallState>;
  running: boolean;
  runId: string | null;
  /** The latest run progress seen, from `run.progress` or `STATE_SNAPSHOT`. */
  progress: RunProgressState | null;
  /** Sources cited before the reply they belong to has started; the next reply takes them. */
  pendingCitations: KnowledgeHit[];
}

export type ChatAction =
  | { type: "event"; event: AgUiEvent }
  | { type: "user"; id: string; text: string }
  | { type: "runStart"; runId: string }
  | { type: "runEnd" }
  | { type: "stopped" }
  | { type: "error"; id: string; message: string }
  | { type: "note"; id: string; text: string; tone?: "info" | "success" | "warning" }
  | { type: "noticeUpdated"; notice: NoticeOut }
  | { type: "item"; item: ChatItem }
  | { type: "reset"; threadId: string };

export function initialChatState(threadId: string): ChatState {
  return { threadId, items: [], toolCalls: {}, running: false, runId: null, progress: null, pendingCitations: [] };
}

let localCounter = 0;
/** Return a short id that is unique within this page load. */
export function localId(prefix: string): string {
  localCounter += 1;
  return `${prefix}-${Date.now().toString(36)}-${localCounter}`;
}

function upsertItem(items: ChatItem[], item: ChatItem): ChatItem[] {
  const i = items.findIndex((x) => x.id === item.id);
  if (i === -1) return [...items, item];
  const next = items.slice();
  next[i] = item;
  return next;
}

function finishStreaming(items: ChatItem[]): ChatItem[] {
  return items.some((x) => x.kind === "assistant" && x.streaming)
    ? items.map((x) => (x.kind === "assistant" && x.streaming ? { ...x, streaming: false } : x))
    : items;
}

/** Add hits to a citation list: no source twice (by chunk), order kept, at most `MAX_CITATIONS`. */
function mergeCitations(current: KnowledgeHit[] | undefined, hits: KnowledgeHit[]): KnowledgeHit[] {
  const out = (current ?? []).slice();
  for (const hit of hits) {
    if (out.length >= MAX_CITATIONS) break;
    if (hit && typeof hit.chunk_id === "string" && !out.some((x) => x.chunk_id === hit.chunk_id)) out.push(hit);
  }
  return out;
}

/** A new reply, carrying any sources cited just before it started. */
function startAssistant(state: ChatState, id: string, text: string): ChatState {
  const item: ChatItem = state.pendingCitations.length
    ? { kind: "assistant", id, text, streaming: true, citations: state.pendingCitations }
    : { kind: "assistant", id, text, streaming: true };
  return { ...state, pendingCitations: [], items: [...state.items, item] };
}

/**
 * Record `knowledge.cited`: a reply being written takes the sources now;
 * otherwise they wait for the next reply. Sources cited for one issue during
 * a review (the event names a `finding_id`) belong to that issue's card,
 * which shows them from `FindingOut.company_citations`, so the chat skips them.
 */
function applyCitations(state: ChatState, value: unknown): ChatState {
  if ((value as { finding_id?: unknown } | null)?.finding_id) return state;
  const raw = (value as { hits?: unknown } | null)?.hits;
  const hits = Array.isArray(raw) ? (raw as KnowledgeHit[]).filter((h) => h && typeof h.chunk_id === "string") : [];
  if (!hits.length) return state;
  const last = state.items[state.items.length - 1];
  if (last && last.kind === "assistant" && last.streaming) {
    return { ...state, items: upsertItem(state.items, { ...last, citations: mergeCitations(last.citations, hits) }) };
  }
  return { ...state, pendingCitations: mergeCitations(state.pendingCitations, hits) };
}

/**
 * At the end of a turn, place sources that no reply followed: on the turn's
 * last reply when it has one, else as an item of their own, so they are never
 * dropped and never leak into the next turn.
 */
function settleCitations(state: ChatState): ChatState {
  if (!state.pendingCitations.length) return state;
  const pending = state.pendingCitations;
  let turnStart = 0;
  for (let i = state.items.length - 1; i >= 0; i--) {
    if (state.items[i].kind === "user") {
      turnStart = i + 1;
      break;
    }
  }
  for (let i = state.items.length - 1; i >= turnStart; i--) {
    const item = state.items[i];
    if (item.kind === "assistant" && item.text.trim()) {
      return { ...state, pendingCitations: [], items: upsertItem(state.items, { ...item, citations: mergeCitations(item.citations, pending) }) };
    }
  }
  return { ...state, pendingCitations: [], items: [...state.items, { kind: "citations", id: localId("citations"), hits: pending }] };
}

function workId(runKey: string | null, agentId: string): string {
  return `work-${runKey ?? "run"}-${agentId}`;
}

function newWork(state: ChatState, runId: string | null, agent: { id: string; name: string; colour: string }): AgentWorkItem {
  return {
    kind: "agentWork",
    // Work outside a review run (no run id) is grouped by the chat turn instead.
    id: workId(runId ?? state.runId, agent.id),
    turnId: state.runId,
    runId,
    agentId: agent.id,
    agentName: agent.name,
    colour: agent.colour,
    steps: [],
    checksDone: 0,
    checksTotal: 0,
    runStatus: null,
    issues: [],
  };
}

/** Record one `agent.step`: a step that started and then finished updates in place. */
function applyAgentStep(state: ChatState, step: AgentStep): ChatState {
  if (!step || !step.agentId || !step.step) return state;
  const id = workId(step.runId ?? state.runId, step.agentId);
  const existing = state.items.find((x): x is AgentWorkItem => x.kind === "agentWork" && x.id === id);
  const work = existing ?? newWork(state, step.runId ?? null, { id: step.agentId, name: step.agentName, colour: step.colour });
  const next: AgentStepState = { step: step.step, label: step.label, status: step.status, detail: step.detail ?? null };
  const i = work.steps.findIndex((s) => s.step === step.step);
  const steps = i === -1 ? [...work.steps, next] : work.steps.map((s, j) => (j === i ? { ...next, detail: next.detail ?? s.detail } : s));
  return { ...state, items: upsertItem(state.items, { ...work, agentName: step.agentName || work.agentName, colour: step.colour || work.colour, steps }) };
}

/** Find the work card an issue belongs to: same run and author, else the author's card in the current turn. */
function workFor(state: ChatState, finding: FindingOut): AgentWorkItem | undefined {
  const works = state.items.filter((x): x is AgentWorkItem => x.kind === "agentWork" && x.agentId === finding.author_id);
  return (finding.run_id ? works.find((w) => w.runId === finding.run_id) : undefined) ?? works.reverse().find((w) => w.turnId === state.runId && state.runId !== null);
}

function addFinding(state: ChatState, finding: FindingOut, update: boolean): ChatItem[] {
  // Replace the finding wherever it already appears.
  let seen = false;
  const replaced = state.items.map((x) => {
    if (x.kind === "agentWork" && x.issues.some((f) => f.id === finding.id)) {
      seen = true;
      return { ...x, issues: x.issues.map((f) => (f.id === finding.id ? finding : f)) };
    }
    if (x.kind === "findings" && x.findings.some((f) => f.id === finding.id)) {
      seen = true;
      return { ...x, findings: x.findings.map((f) => (f.id === finding.id ? finding : f)) };
    }
    return x;
  });
  if (seen) return replaced;
  // An issue an agent raised goes on that agent's work card.
  const work = finding.author_kind === "agent" ? workFor(state, finding) : undefined;
  if (work) return replaced.map((x) => (x.id === work.id && x.kind === "agentWork" ? { ...x, issues: [...x.issues, finding] } : x));
  // An update to an issue the chat never showed adds nothing.
  if (update) return replaced;
  const last = replaced[replaced.length - 1];
  if (last && last.kind === "findings") {
    return [...replaced.slice(0, -1), { ...last, findings: [...last.findings, finding] }];
  }
  return [...replaced, { kind: "findings", id: `findings-${finding.id}`, findings: [finding] }];
}

function addNotice(items: ChatItem[], notice: NoticeOut): ChatItem[] {
  // The notice arrives both as a `notice_review` tool call and a `notice.drafted` event.
  const id = `notice-${notice.id}`;
  if (items.some((x) => x.id === id)) return items;
  return [...items, { kind: "notice", id, notice }];
}

/** Record run progress: each reviewer's card gets its counts and the run's state, in the run's agent order. */
function setProgress(state: ChatState, run: RunProgressState): ChatState {
  if (!run || !run.id || !Array.isArray(run.agents)) return state;
  let items = state.items;
  for (const a of run.agents) {
    const id = workId(run.id, a.id);
    const existing = items.find((x): x is AgentWorkItem => x.kind === "agentWork" && x.id === id);
    const work = existing ?? newWork(state, run.id, a);
    items = upsertItem(items, { ...work, checksDone: a.checks_done, checksTotal: a.checks_total, runStatus: run.status });
  }
  return { ...state, progress: run, items };
}

function parseNotice(args: string): NoticeOut | null {
  try {
    const parsed = JSON.parse(args) as { notice?: NoticeOut };
    return parsed && parsed.notice && typeof parsed.notice.id === "string" ? parsed.notice : null;
  } catch {
    return null;
  }
}

function reduceEvent(state: ChatState, event: AgUiEvent): ChatState {
  switch (event.type) {
    case "RUN_STARTED":
      return { ...state, running: true, runId: event.runId ?? state.runId };
    case "RUN_FINISHED": {
      const settled = settleCitations(state);
      return { ...settled, running: false, items: finishStreaming(settled.items) };
    }
    case "RUN_ERROR": {
      const settled = settleCitations(state);
      return {
        ...settled,
        running: false,
        items: [...finishStreaming(settled.items), { kind: "error", id: localId("error"), message: event.message || "The agent stopped with an error." }],
      };
    }
    case "TEXT_MESSAGE_START": {
      const id = event.messageId;
      if (state.items.some((x) => x.id === id)) return state;
      return startAssistant(state, id, "");
    }
    case "TEXT_MESSAGE_CONTENT": {
      const id = event.messageId;
      const existing = state.items.find((x) => x.id === id);
      if (existing && existing.kind === "assistant") {
        return { ...state, items: upsertItem(state.items, { ...existing, text: existing.text + (event.delta ?? "") }) };
      }
      return startAssistant(state, id, event.delta ?? "");
    }
    case "TEXT_MESSAGE_END": {
      const existing = state.items.find((x) => x.id === event.messageId);
      if (!existing || existing.kind !== "assistant") return state;
      return { ...state, items: upsertItem(state.items, { ...existing, streaming: false }) };
    }
    case "TOOL_CALL_START": {
      const call: ToolCallState = { id: event.toolCallId, name: event.toolCallName, args: "", ended: false, result: null };
      const itemId = `tool-${event.toolCallId}`;
      return {
        ...state,
        toolCalls: { ...state.toolCalls, [call.id]: call },
        items: state.items.some((x) => x.id === itemId) ? state.items : [...state.items, { kind: "tool", id: itemId, toolCallId: call.id }],
      };
    }
    case "TOOL_CALL_ARGS": {
      const call = state.toolCalls[event.toolCallId];
      if (!call) return state;
      return { ...state, toolCalls: { ...state.toolCalls, [call.id]: { ...call, args: call.args + (event.delta ?? "") } } };
    }
    case "TOOL_CALL_END": {
      const call = state.toolCalls[event.toolCallId];
      if (!call) return state;
      const next: ChatState = { ...state, toolCalls: { ...state.toolCalls, [call.id]: { ...call, ended: true } } };
      if (call.name === "notice_review") {
        const notice = parseNotice(call.args);
        if (notice) next.items = addNotice(next.items, notice);
      }
      return next;
    }
    case "TOOL_CALL_RESULT": {
      const call = state.toolCalls[event.toolCallId];
      if (!call) return state;
      return { ...state, toolCalls: { ...state.toolCalls, [call.id]: { ...call, ended: true, result: event.content ?? null } } };
    }
    case "STATE_SNAPSHOT": {
      const run = event.snapshot?.run;
      return run ? setProgress(state, run) : state;
    }
    // STEP_STARTED / STEP_FINISHED are the Coordinator's phases; the per-agent
    // cards (agent.step) show the same stages with who did them, so they add nothing.
    case "CUSTOM":
      return reduceCustom(state, event.name, event.value);
    default:
      return state;
  }
}

function reduceCustom(state: ChatState, name: string, value: unknown): ChatState {
  switch (name) {
    case "finding.created":
      return value ? { ...state, items: addFinding(state, value as FindingOut, false) } : state;
    case "finding.updated":
      return value ? { ...state, items: addFinding(state, value as FindingOut, true) } : state;
    case "agent.step":
      return value ? applyAgentStep(state, value as AgentStep) : state;
    case "run.progress":
      return value ? setProgress(state, value as RunProgressState) : state;
    case "run.report": {
      const report = value as RunReport;
      if (!report || !report.run_id) return state;
      return { ...state, items: upsertItem(state.items, { kind: "report", id: `report-${report.run_id}`, report }) };
    }
    case "action": {
      const text = (value as { text?: string } | null)?.text;
      return text ? { ...state, items: [...state.items, { kind: "action", id: localId("action"), text }] } : state;
    }
    case "changes.detected": {
      const changes = Array.isArray(value) ? (value as RevisionChanges[]) : [];
      return changes.length ? { ...state, items: [...state.items, { kind: "changes", id: localId("changes"), changes }] } : state;
    }
    case "notice.drafted":
      return value ? { ...state, items: addNotice(state.items, value as NoticeOut) } : state;
    case "knowledge.cited":
      return applyCitations(state, value);
    default:
      return state;
  }
}

/** Apply one action to the chat state and return the new state. */
export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.type) {
    case "event":
      return reduceEvent(state, action.event);
    case "user":
      return { ...state, items: [...state.items, { kind: "user", id: action.id, text: action.text }] };
    case "runStart":
      return { ...state, running: true, runId: action.runId, progress: null, pendingCitations: [] };
    case "runEnd": {
      const settled = settleCitations(state);
      return { ...settled, running: false, items: finishStreaming(settled.items) };
    }
    case "stopped": {
      const settled = settleCitations(state);
      return {
        ...settled,
        running: false,
        items: [...finishStreaming(settled.items), { kind: "note", id: localId("note"), text: "Stopped. Issues already raised are kept.", tone: "warning" }],
      };
    }
    case "error": {
      const settled = settleCitations(state);
      return { ...settled, running: false, items: [...finishStreaming(settled.items), { kind: "error", id: action.id, message: action.message }] };
    }
    case "note":
      return { ...state, items: [...state.items, { kind: "note", id: action.id, text: action.text, tone: action.tone ?? "info" }] };
    case "noticeUpdated":
      return {
        ...state,
        items: state.items.map((x) => (x.kind === "notice" && x.notice.id === action.notice.id ? { ...x, notice: action.notice } : x)),
      };
    case "item":
      return { ...state, items: upsertItem(state.items, action.item) };
    case "reset":
      return initialChatState(action.threadId);
  }
}

/** Return the prior conversation as AG-UI messages: user and assistant text only. */
export function toAgUiMessages(items: ChatItem[]): AgUiMessage[] {
  const out: AgUiMessage[] = [];
  for (const item of items) {
    if (item.kind === "user") out.push({ id: item.id, role: "user", content: item.text });
    else if (item.kind === "assistant" && item.text.trim()) out.push({ id: item.id, role: "assistant", content: item.text });
  }
  return out;
}
