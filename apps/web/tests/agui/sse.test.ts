import { describe, expect, it, vi } from "vitest";
import { SseParser } from "../../lib/agui/sse";
import { parseAgUiEvent, runAgent, AgUiHttpError } from "../../lib/agui/client";
import type { AgUiEvent } from "../../lib/api/types";

function feed(chunks: string[]): string[] {
  const p = new SseParser();
  const out: string[] = [];
  for (const c of chunks) out.push(...p.push(c));
  out.push(...p.end());
  return out;
}

describe("SseParser", () => {
  it("returns one payload per event separated by a blank line", () => {
    expect(feed(['data: {"a":1}\n\n', 'data: {"b":2}\n\n'])).toEqual(['{"a":1}', '{"b":2}']);
  });

  it("handles several events in one chunk", () => {
    expect(feed(['data: {"a":1}\n\ndata: {"b":2}\n\ndata: {"c":3}\n\n'])).toEqual(['{"a":1}', '{"b":2}', '{"c":3}']);
  });

  it("joins events split across chunk boundaries anywhere", () => {
    const text = 'data: {"type":"TEXT_MESSAGE_CONTENT","delta":"Hello"}\n\ndata: {"type":"RUN_FINISHED"}\n\n';
    const expected = ['{"type":"TEXT_MESSAGE_CONTENT","delta":"Hello"}', '{"type":"RUN_FINISHED"}'];
    for (let cut = 1; cut < text.length; cut++) {
      expect(feed([text.slice(0, cut), text.slice(cut)])).toEqual(expected);
    }
    // one character at a time
    expect(feed(text.split(""))).toEqual(expected);
  });

  it("accepts CRLF line endings, including a CR and LF split across chunks", () => {
    expect(feed(['data: {"a":1}\r\n\r\ndata: {"b":2}\r\n\r\n'])).toEqual(['{"a":1}', '{"b":2}']);
    expect(feed(['data: {"a":1}\r', "\n\r", '\ndata: {"b":2}\r\n\r\n'])).toEqual(['{"a":1}', '{"b":2}']);
    expect(feed(['data: {"a":1}\r\rdata: {"b":2}\r\r'])).toEqual(['{"a":1}', '{"b":2}']);
  });

  it("joins multi-line data with newlines", () => {
    expect(feed(["data: line one\ndata: line two\n\n"])).toEqual(["line one\nline two"]);
  });

  it("ignores comments and other fields, and data without a space", () => {
    expect(feed([": keep-alive\n\nevent: message\nid: 7\ndata:{\"x\":1}\nretry: 1000\n\n"])).toEqual(['{"x":1}']);
  });

  it("flushes a last event that has no blank line at the end", () => {
    expect(feed(['data: {"a":1}\n\ndata: {"b":2}'])).toEqual(['{"a":1}', '{"b":2}']);
  });
});

describe("parseAgUiEvent", () => {
  it("returns typed events and rejects other frames", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    expect(parseAgUiEvent('{"type":"RUN_STARTED","threadId":"t","runId":"r"}')).toEqual({ type: "RUN_STARTED", threadId: "t", runId: "r" });
    expect(parseAgUiEvent("not json")).toBeNull();
    expect(parseAgUiEvent('{"no":"type"}')).toBeNull();
    warn.mockRestore();
  });
});

describe("runAgent", () => {
  function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
    const enc = new TextEncoder();
    return new ReadableStream({
      start(controller) {
        for (const c of chunks) controller.enqueue(enc.encode(c));
        controller.close();
      },
    });
  }

  it("posts the input and emits the streamed events in order", async () => {
    const fetchImpl = vi.fn(async () => new Response(streamOf(['data: {"type":"RUN_STAR', 'TED","threadId":"t","runId":"r"}\r\n\r\ndata: {"type":"RUN_FINISHED","threadId":"t","runId":"r"}\n\n']), { status: 200 }));
    const events: AgUiEvent[] = [];
    const input = { threadId: "t", runId: "r", state: {}, messages: [], tools: [], context: [], forwardedProps: { projectId: "p", visitorId: "v", displayName: "Sam", includedAgentIds: [] } };
    await runAgent({ url: "http://api/run", input, onEvent: (e) => events.push(e), fetchImpl: fetchImpl as unknown as typeof fetch });
    expect(events.map((e) => e.type)).toEqual(["RUN_STARTED", "RUN_FINISHED"]);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://api/run");
    expect(JSON.parse(init.body as string).forwardedProps.displayName).toBe("Sam");
  });

  it("throws the server's detail on an error status", async () => {
    const fetchImpl = vi.fn(async () => new Response(JSON.stringify({ detail: "Run limit reached; try again at 14:05." }), { status: 429 }));
    const input = { threadId: "t", runId: "r", state: {}, messages: [], tools: [], context: [], forwardedProps: { projectId: "p", visitorId: "v", displayName: "", includedAgentIds: [] } };
    await expect(runAgent({ url: "x", input, onEvent: () => {}, fetchImpl: fetchImpl as unknown as typeof fetch })).rejects.toEqual(
      new AgUiHttpError(429, "Run limit reached; try again at 14:05."),
    );
  });
});
