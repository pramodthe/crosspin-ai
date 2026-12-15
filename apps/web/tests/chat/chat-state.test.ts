import { describe, expect, it } from "vitest";
import { chatReducer, initialChatState, toAgUiMessages, type AgentWorkItem, type ChatState } from "../../lib/agui/chat-state";
import type { AgentOut, AgentStep, AgUiEvent, FindingOut, NoticeOut, RunProgressState } from "../../lib/api/types";
import { agentStatusLine, workingAgentIds, workSummary } from "../../components/agents/agent-utils";


function run(events: AgUiEvent[], start: ChatState = initialChatState("thread")): ChatState {
  return events.reduce((s, event) => chatReducer(s, { type: "event", event }), start);
}

const finding = (id: string, title = "D4 has no schedule row"): FindingOut =>
  ({ id, title, colour: "#2563eb", author_name: "Architecture", status: "open", evidence: [] }) as unknown as FindingOut;

const notice = { id: "n1", subject: "A-101 rev B: change affecting S-501", body: "Sheet A-101 was revised", status: "draft" } as unknown as NoticeOut;

describe("chatReducer: text", () => {
  it("streams text deltas into one assistant message", () => {
    const s = run([
      { type: "RUN_STARTED", threadId: "thread", runId: "r1" },
      { type: "TEXT_MESSAGE_START", messageId: "m1", role: "assistant" },
      { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Checking " },
      { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "the set." },
    ]);
    expect(s.running).toBe(true);
    expect(s.items).toEqual([{ kind: "assistant", id: "m1", text: "Checking the set.", streaming: true }]);
    const done = run([{ type: "TEXT_MESSAGE_END", messageId: "m1" }, { type: "RUN_FINISHED", threadId: "thread", runId: "r1" }], s);
    expect(done.items[0]).toMatchObject({ streaming: false });
    expect(done.running).toBe(false);
  });

  it("creates the message if content arrives before its start", () => {
    const s = run([{ type: "TEXT_MESSAGE_CONTENT", messageId: "m9", delta: "Hi" }]);
    expect(s.items).toEqual([{ kind: "assistant", id: "m9", text: "Hi", streaming: true }]);
  });

  it("sends only user and assistant text as prior messages", () => {
    let s = chatReducer(initialChatState("t"), { type: "user", id: "u1", text: "Is W3 in the schedule?" });
    s = run(
      [
        { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Yes, on A-501." },
        { type: "TOOL_CALL_START", toolCallId: "c1", toolCallName: "canvas_highlight" },
        { type: "TEXT_MESSAGE_START", messageId: "m2", role: "assistant" },
      ],
      s,
    );
    expect(toAgUiMessages(s.items)).toEqual([
      { id: "u1", role: "user", content: "Is W3 in the schedule?" },
      { id: "m1", role: "assistant", content: "Yes, on A-501." },
    ]);
  });
});

describe("chatReducer: tool calls", () => {
  it("accumulates argument deltas and adds one action item per call", () => {
    const s = run([
      { type: "TOOL_CALL_START", toolCallId: "c1", toolCallName: "canvas_go_to" },
      { type: "TOOL_CALL_ARGS", toolCallId: "c1", delta: '{"sheetRevision' },
      { type: "TOOL_CALL_ARGS", toolCallId: "c1", delta: 'Id":"rev-a101"}' },
      { type: "TOOL_CALL_END", toolCallId: "c1" },
    ]);
    expect(s.toolCalls.c1).toEqual({ id: "c1", name: "canvas_go_to", args: '{"sheetRevisionId":"rev-a101"}', ended: true, result: null });
    expect(s.items).toEqual([{ kind: "tool", id: "tool-c1", toolCallId: "c1" }]);
  });

  it("records server tool results", () => {
    const s = run([
      { type: "TOOL_CALL_START", toolCallId: "c2", toolCallName: "query_elements" },
      { type: "TOOL_CALL_ARGS", toolCallId: "c2", delta: '{"tag":"W3"}' },
      { type: "TOOL_CALL_END", toolCallId: "c2" },
      { type: "TOOL_CALL_RESULT", messageId: "x", toolCallId: "c2", content: "[1 element]" },
    ]);
    expect(s.toolCalls.c2.result).toBe("[1 element]");
  });

  it("ignores args for an unknown call", () => {
    const s = run([{ type: "TOOL_CALL_ARGS", toolCallId: "nope", delta: "{}" }]);
    expect(s.toolCalls).toEqual({});
  });

  it("shows one notice card for notice_review and notice.drafted together", () => {
    const s = run([
      { type: "CUSTOM", name: "notice.drafted", value: notice },
      { type: "TOOL_CALL_START", toolCallId: "c3", toolCallName: "notice_review" },
      { type: "TOOL_CALL_ARGS", toolCallId: "c3", delta: JSON.stringify({ notice }) },
      { type: "TOOL_CALL_END", toolCallId: "c3" },
    ]);
    expect(s.items.filter((x) => x.kind === "notice")).toHaveLength(1);
  });
});

describe("chatReducer: reviewers' work cards", () => {
  const RUN = "run1";
  const progress = (done: number, status: RunProgressState["status"] = "running"): RunProgressState => ({
    id: RUN,
    status,
    agents: [
      { id: "architecture", name: "Architecture agent", colour: "#0891b2", checks_done: done, checks_total: 40, findings: 1 },
      { id: "company-assistant", name: "Company assistant", colour: "#16a34a", checks_done: 0, checks_total: 0, findings: 0 },
    ],
  });
  const step = (agentId: string, name: string, status: AgentStep["status"], detail: string | null = null, runId: string | null = RUN): AgUiEvent => ({
    type: "CUSTOM",
    name: "agent.step",
    value: { runId, agentId, agentName: agentId === "architecture" ? "Architecture agent" : "Cross-discipline check", colour: "#0891b2", step: name, label: `${name} checks`, status, detail } satisfies AgentStep,
  });
  const works = (s: ChatState) => s.items.filter((x): x is AgentWorkItem => x.kind === "agentWork");

  it("makes one card per reviewer from run.progress and STATE_SNAPSHOT, updated in place", () => {
    const s = run([
      { type: "CUSTOM", name: "run.progress", value: progress(5) },
      { type: "STATE_SNAPSHOT", snapshot: { run: progress(14) } },
      { type: "CUSTOM", name: "run.progress", value: progress(40, "finished") },
    ]);
    expect(works(s).map((w) => [w.agentId, w.checksDone, w.checksTotal, w.runStatus])).toEqual([
      ["architecture", 40, 40, "finished"],
      ["company-assistant", 0, 0, "finished"],
    ]);
    expect(s.progress?.agents[0].checks_done).toBe(40);
    expect(s.items.some((x) => (x.kind as string) === "progress")).toBe(false);
  });

  it("records agent.step on the agent's card: started then done updates in place", () => {
    const s = run([
      step("architecture", "read", "done", "5 sheets: A-101, A-201"),
      step("architecture", "lookup", "started"),
      step("architecture", "lookup", "done", "9 rules, 9 issues so far"),
    ]);
    expect(works(s)).toHaveLength(1);
    expect(works(s)[0].steps).toEqual([
      { step: "read", label: "read checks", status: "done", detail: "5 sheets: A-101, A-201" },
      { step: "lookup", label: "lookup checks", status: "done", detail: "9 rules, 9 issues so far" },
    ]);
  });

  it("keeps a started step's detail when it finishes without one", () => {
    const s = run([step("architecture", "judged", "started", "12 checks sent to the model"), step("architecture", "judged", "done")]);
    expect(works(s)[0].steps).toEqual([{ step: "judged", label: "judged checks", status: "done", detail: "12 checks sent to the model" }]);
  });

  it("groups steps by run and by agent", () => {
    const s = run([
      { type: "CUSTOM", name: "run.progress", value: progress(0) },
      step("architecture", "lookup", "started"),
      step("cross-discipline", "cross", "started"),
      step("architecture", "lookup", "started", null, "run2"),
    ]);
    expect(works(s).map((w) => [w.runId, w.agentId, w.steps.length])).toEqual([
      ["run1", "architecture", 1],
      ["run1", "company-assistant", 0],
      ["run1", "cross-discipline", 1],
      ["run2", "architecture", 1],
    ]);
  });

  it("groups steps that have no run id by the chat turn", () => {
    let s = chatReducer(initialChatState("t"), { type: "runStart", runId: "turn1" });
    s = run([step("cross-discipline", "compare", "started", null, null), step("cross-discipline", "compare", "done", "A-101 rev B", null)], s);
    s = chatReducer(s, { type: "runStart", runId: "turn2" });
    s = run([step("cross-discipline", "compare", "started", null, null)], s);
    expect(works(s).map((w) => [w.id, w.turnId, w.runId, w.steps[0].status])).toEqual([
      ["work-turn1-cross-discipline", "turn1", null, "done"],
      ["work-turn2-cross-discipline", "turn2", null, "started"],
    ]);
  });

  it("puts an issue on its author's card for that run, and updates it there", () => {
    const f = { ...finding("f1"), author_kind: "agent", author_id: "architecture", run_id: RUN } as FindingOut;
    const s = run([
      { type: "CUSTOM", name: "run.progress", value: progress(3) },
      { type: "CUSTOM", name: "finding.created", value: f },
      { type: "CUSTOM", name: "finding.created", value: f },
      { type: "CUSTOM", name: "finding.updated", value: { ...f, status: "resolved" } },
    ]);
    expect(works(s)[0].issues.map((x) => [x.id, x.status])).toEqual([["f1", "resolved"]]);
    expect(s.items.some((x) => x.kind === "findings")).toBe(false);
  });

  it("shows an updated issue on the card of the agent working in this turn", () => {
    // The cross-discipline check runs outside a review run: its issue arrives as an update with another run id.
    let s = chatReducer(initialChatState("t"), { type: "runStart", runId: "turn1" });
    const f = { ...finding("f9", "W3 is now 1800 wide"), author_kind: "agent", author_id: "cross-discipline", run_id: "server-run" } as FindingOut;
    s = run([step("cross-discipline", "links", "done", "1 issue", null), { type: "CUSTOM", name: "finding.updated", value: f }], s);
    expect(works(s)[0].issues.map((x) => x.id)).toEqual(["f9"]);
  });

  it("ignores the Coordinator's STEP events, which the cards replace", () => {
    const s = run([
      { type: "STEP_STARTED", stepName: "lookup_checks" },
      { type: "STEP_FINISHED", stepName: "lookup_checks" },
    ]);
    expect(s.items).toEqual([]);
  });
});

describe("chatReducer: findings, report, errors", () => {
  it("groups issues that have no work card into one list and updates them in place", () => {
    const s = run([
      { type: "CUSTOM", name: "finding.created", value: finding("f1") },
      { type: "CUSTOM", name: "finding.created", value: finding("f2", "W5 row has no tag") },
      { type: "CUSTOM", name: "finding.updated", value: { ...finding("f1"), status: "dismissed" } },
      { type: "CUSTOM", name: "finding.updated", value: finding("f3", "Never shown") },
    ]);
    const groups = s.items.filter((x) => x.kind === "findings");
    expect(groups).toHaveLength(1);
    expect(groups[0].kind === "findings" && groups[0].findings.map((f) => [f.id, f.status])).toEqual([
      ["f1", "dismissed"],
      ["f2", "open"],
    ]);
  });

  it("adds an action line, a report card, and an error", () => {
    const s = run([
      { type: "CUSTOM", name: "action", value: { text: "Moved to A-101" } },
      { type: "CUSTOM", name: "run.report", value: { run_id: "run1", agents: [], models: [], not_completed: [], not_run: [], scope_statement: "Checked 5 sheets against 7 rules." } },
      { type: "RUN_ERROR", message: "The model service is unavailable." },
    ]);
    expect(s.items.map((x) => x.kind)).toEqual(["action", "report", "error"]);
    expect(s.running).toBe(false);
  });

  it("marks a stopped run and keeps the transcript", () => {
    let s = run([{ type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Working" }]);
    s = chatReducer(s, { type: "stopped" });
    expect(s.running).toBe(false);
    expect(s.items[0]).toMatchObject({ kind: "assistant", streaming: false });
    expect(s.items[1]).toMatchObject({ kind: "note", tone: "warning" });
  });
});

describe("agents at work", () => {
  const agent = (id: string, kind: AgentOut["kind"], rule_count = 0): AgentOut => ({ id, name: id, role: "", colour: "#000", rule_count, kind });
  const stepEvent = (status: AgentStep["status"]): AgUiEvent => ({
    type: "CUSTOM",
    name: "agent.step",
    value: { runId: "run1", agentId: "architecture", agentName: "Architecture agent", colour: "#0891b2", step: "lookup", label: "Lookup checks", status, detail: null },
  });

  it("lists the Coordinator and the reviewers with a step under way while a turn runs", () => {
    let s = chatReducer(initialChatState("t"), { type: "runStart", runId: "turn1" });
    expect(workingAgentIds(s)).toEqual(["coordinator"]);
    s = run([stepEvent("started")], s);
    expect(workingAgentIds(s)).toEqual(["coordinator", "architecture"]);
    s = run([stepEvent("done")], s);
    expect(workingAgentIds(s)).toEqual(["coordinator"]);
    s = chatReducer(s, { type: "runEnd" });
    expect(workingAgentIds(s)).toEqual([]);
  });

  it("writes each agent's roster status", () => {
    let s = chatReducer(initialChatState("t"), { type: "runStart", runId: "turn1" });
    s = run(
      [
        {
          type: "CUSTOM",
          name: "run.progress",
          value: { id: "run1", status: "running", agents: [{ id: "architecture", name: "Architecture agent", colour: "#0891b2", checks_done: 14, checks_total: 40, findings: 2 }] },
        },
      ],
      s,
    );
    const open = { ...finding("f1"), author_kind: "agent", author_id: "architecture" } as FindingOut;
    expect(agentStatusLine(agent("coordinator", "chat"), { included: true, chat: s, findings: [] })).toBe("Working");
    expect(agentStatusLine(agent("architecture", "reviewer", 10), { included: true, chat: s, findings: [open] })).toBe("Checking 14 of 40");
    expect(agentStatusLine(agent("architecture", "reviewer", 10), { included: false, chat: s, findings: [open] })).toBe("Not included");
    const idle = chatReducer(s, { type: "runEnd" });
    expect(agentStatusLine(agent("architecture", "reviewer", 10), { included: true, chat: idle, findings: [open] })).toBe("1 open issue");
    expect(agentStatusLine(agent("architecture", "reviewer", 10), { included: true, chat: idle, findings: [] })).toBe("Ready, 10 rules");
    expect(agentStatusLine(agent("cross-discipline", "reviewer"), { included: true, chat: idle, findings: undefined })).toBe("Ready");
  });

  it("summarises a finished card without calling an unchecked set clean", () => {
    const base = { issues: [], checksTotal: 0, steps: [{ step: "read", label: "Read the element index", status: "done" as const, detail: "no sheets in scope" }] };
    expect(workSummary(base)).toEqual(["nothing to check"]);
    expect(workSummary({ ...base, checksTotal: 38, steps: [...base.steps, { step: "lookup", label: "Lookup checks", status: "done" as const, detail: null }] })).toEqual(["no issues raised", "2 steps"]);
    expect(workSummary({ ...base, issues: [finding("f1")], checksTotal: 38 })).toEqual(["1 issue", "1 step"]);
  });
});
