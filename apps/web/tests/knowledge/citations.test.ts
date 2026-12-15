import { describe, expect, it } from "vitest";
import { chatReducer, initialChatState, MAX_CITATIONS, toAgUiMessages, type ChatItem, type ChatState } from "../../lib/agui/chat-state";
import type { AgUiEvent, KnowledgeHit } from "../../lib/api/types";

function run(events: AgUiEvent[], start: ChatState = initialChatState("thread")): ChatState {
  return events.reduce((s, event) => chatReducer(s, { type: "event", event }), start);
}

const hit = (chunk: string, title = chunk): KnowledgeHit =>
  ({ chunk_id: chunk, source_kind: "element", source_id: `el-${chunk}`, title, text: "", score: 0.5, via: "hybrid", path: [], project_id: "p", project_name: "Demo", sheet_revision_id: "rev", sheet_number: "A-101", bbox_pt: null, meta: {} }) as KnowledgeHit;

const cited = (hits: KnowledgeHit[], query = "lintel over W3"): AgUiEvent => ({ type: "CUSTOM", name: "knowledge.cited", value: { query, hits } });

const assistant = (s: ChatState, id: string) => s.items.find((x): x is Extract<ChatItem, { kind: "assistant" }> => x.kind === "assistant" && x.id === id);

describe("chatReducer: knowledge.cited", () => {
  it("puts sources cited before a reply under that reply", () => {
    const s = run([
      { type: "RUN_STARTED", threadId: "thread", runId: "r1" },
      { type: "TOOL_CALL_START", toolCallId: "c1", toolCallName: "search_knowledge" },
      { type: "TOOL_CALL_END", toolCallId: "c1" },
      cited([hit("a"), hit("b")]),
      { type: "TEXT_MESSAGE_START", messageId: "m1", role: "assistant" },
      { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Lintel L3 on S-501 is over W3." },
      { type: "TEXT_MESSAGE_END", messageId: "m1" },
      { type: "RUN_FINISHED", threadId: "thread", runId: "r1" },
    ]);
    expect(assistant(s, "m1")?.citations?.map((h) => h.chunk_id)).toEqual(["a", "b"]);
    expect(s.pendingCitations).toEqual([]);
    expect(s.items.some((x) => x.kind === "citations")).toBe(false);
  });

  it("attaches them when the reply starts with content and no start event", () => {
    const s = run([cited([hit("a")]), { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Here." }]);
    expect(assistant(s, "m1")?.citations?.map((h) => h.chunk_id)).toEqual(["a"]);
  });

  it("adds sources to a reply that is still being written", () => {
    const s = run([
      { type: "TEXT_MESSAGE_START", messageId: "m1", role: "assistant" },
      { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "The checklist says" },
      cited([hit("a")]),
      { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: " every sheet shows the date." },
    ]);
    expect(assistant(s, "m1")).toMatchObject({ text: "The checklist says every sheet shows the date.", citations: [{ chunk_id: "a" }] });
    expect(s.pendingCitations).toEqual([]);
  });

  it("keeps each source once across two searches, in order, up to the limit", () => {
    const many = Array.from({ length: 6 }, (_, i) => hit(`x${i}`));
    const s = run([cited([hit("a"), hit("b")]), cited([hit("b"), hit("c")]), cited(many), { type: "TEXT_MESSAGE_START", messageId: "m1", role: "assistant" }]);
    const ids = assistant(s, "m1")?.citations?.map((h) => h.chunk_id);
    expect(ids).toEqual(["a", "b", "c", "x0", "x1", "x2", "x3", "x4"]);
    expect(ids).toHaveLength(MAX_CITATIONS);
  });

  it("gives a reply without a search no citations", () => {
    const s = run([{ type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Hello." }]);
    expect(assistant(s, "m1")).toEqual({ kind: "assistant", id: "m1", text: "Hello.", streaming: true });
    expect("citations" in assistant(s, "m1")!).toBe(false);
  });

  it("puts sources that no reply followed on the turn's last reply", () => {
    let s = chatReducer(initialChatState("t"), { type: "user", id: "u1", text: "What does our checklist say about dates?" });
    s = run(
      [
        { type: "TEXT_MESSAGE_START", messageId: "m1", role: "assistant" },
        { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Every sheet shows the drawing date." },
        { type: "TEXT_MESSAGE_END", messageId: "m1" },
        cited([hit("a")]),
        { type: "RUN_FINISHED", threadId: "t", runId: "r1" },
      ],
      s,
    );
    expect(assistant(s, "m1")?.citations?.map((h) => h.chunk_id)).toEqual(["a"]);
    expect(s.pendingCitations).toEqual([]);
  });

  it("shows them on their own when the turn had no reply at all", () => {
    let s = chatReducer(initialChatState("t"), { type: "user", id: "u0", text: "Earlier question" });
    s = run([{ type: "TEXT_MESSAGE_CONTENT", messageId: "m0", delta: "Earlier reply." }, { type: "RUN_FINISHED", threadId: "t", runId: "r0" }], s);
    s = chatReducer(s, { type: "user", id: "u1", text: "Have we seen this before?" });
    s = run([cited([hit("a"), hit("b")])], s);
    s = chatReducer(s, { type: "runEnd" });
    const own = s.items[s.items.length - 1];
    expect(own).toMatchObject({ kind: "citations", hits: [{ chunk_id: "a" }, { chunk_id: "b" }] });
    expect(assistant(s, "m0")?.citations).toBeUndefined();
    expect(s.pendingCitations).toEqual([]);
  });

  it("settles them when the run errors or is stopped", () => {
    const errored = run([cited([hit("a")]), { type: "RUN_ERROR", message: "The model did not answer." }]);
    expect(errored.items.map((x) => x.kind)).toEqual(["citations", "error"]);
    const stopped = chatReducer(run([cited([hit("a")])]), { type: "stopped" });
    expect(stopped.items.map((x) => x.kind)).toEqual(["citations", "note"]);
    expect(stopped.pendingCitations).toEqual([]);
  });

  it("does not carry waiting sources into the next turn", () => {
    let s = run([cited([hit("a")])]);
    s = chatReducer(s, { type: "runStart", runId: "turn2" });
    s = run([{ type: "TEXT_MESSAGE_CONTENT", messageId: "m2", delta: "New turn." }], s);
    expect(assistant(s, "m2")?.citations).toBeUndefined();
  });

  it("ignores an event with no usable hits", () => {
    const start = initialChatState("t");
    expect(run([{ type: "CUSTOM", name: "knowledge.cited", value: null }], start)).toBe(start);
    expect(run([{ type: "CUSTOM", name: "knowledge.cited", value: { query: "x", hits: [] } }], start)).toBe(start);
    expect(run([{ type: "CUSTOM", name: "knowledge.cited", value: { query: "x", hits: [{ title: "no id" }] } }], start)).toBe(start);
    expect(run([{ type: "CUSTOM", name: "knowledge.cited", value: { query: "x", hits: "nope" } }], start)).toBe(start);
  });

  it("leaves citations out of the messages sent back to the agent", () => {
    let s = chatReducer(initialChatState("t"), { type: "user", id: "u1", text: "What is linked to W3?" });
    s = run([cited([hit("a")]), { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Its schedule row." }], s);
    expect(toAgUiMessages(s.items)).toEqual([
      { id: "u1", role: "user", content: "What is linked to W3?" },
      { id: "m1", role: "assistant", content: "Its schedule row." },
    ]);
  });

  it("starts each thread with nothing waiting", () => {
    expect(initialChatState("t").pendingCitations).toEqual([]);
    expect(chatReducer(run([cited([hit("a")])]), { type: "reset", threadId: "t2" }).pendingCitations).toEqual([]);
  });
});

describe("chatReducer: company citations for an issue", () => {
  it("leaves sources cited for one issue during a review to that issue's card", () => {
    const forIssue: AgUiEvent = { type: "CUSTOM", name: "knowledge.cited", value: { query: "D4 has no schedule row", finding_id: "f1", agent_id: "architecture", hits: [hit("entity:e1")] } };
    const s = run([
      { type: "RUN_STARTED", threadId: "thread", runId: "r1" },
      forIssue,
      { type: "TEXT_MESSAGE_START", messageId: "m1", role: "assistant" },
      { type: "TEXT_MESSAGE_CONTENT", messageId: "m1", delta: "Review finished." },
      { type: "TEXT_MESSAGE_END", messageId: "m1" },
      { type: "RUN_FINISHED", threadId: "thread", runId: "r1" },
    ]);
    expect(assistant(s, "m1")?.citations).toBeUndefined();
    expect(s.pendingCitations).toEqual([]);
  });
});
