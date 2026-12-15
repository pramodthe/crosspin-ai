/**
 * AG-UI client: posts a `RunAgentInput` to the coordinator and streams the
 * typed events back (docs/contract.md section 4).
 *
 * Uses `fetch` and reads the server-sent event stream itself, so it can be
 * stopped at any moment with an `AbortSignal` (R11.8). Sends the session
 * token like every API request; a 401 forgets it and goes to the log-in page.
 */
import type { AgUiEvent, RunAgentInput } from "../api/types";
import { authHeader, handleUnauthorized } from "../auth/token";
import { SseParser } from "./sse";

/** The stream could not be started: the server answered with an error status. */
export class AgUiHttpError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export interface RunAgentOptions {
  url: string;
  input: RunAgentInput;
  onEvent: (event: AgUiEvent) => void;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}

/** Parse one SSE data payload into an AG-UI event; null if it is not one. */
export function parseAgUiEvent(data: string): AgUiEvent | null {
  try {
    const value: unknown = JSON.parse(data);
    if (value && typeof value === "object" && typeof (value as { type?: unknown }).type === "string") {
      return value as AgUiEvent;
    }
  } catch {
    /* fall through */
  }
  console.warn("[agui] ignored a frame that is not an AG-UI event");
  return null;
}

/**
 * Start a run and call `onEvent` for every event until the stream ends.
 *
 * Resolves when the server closes the stream. Rejects with `AgUiHttpError`
 * when the server refuses the request, with a `TypeError` when it cannot be
 * reached, and with an `AbortError` when `signal` is aborted.
 */
export async function runAgent({ url, input, onEvent, signal, fetchImpl }: RunAgentOptions): Promise<void> {
  const doFetch = fetchImpl ?? fetch;
  const res = await doFetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream", ...authHeader() },
    body: JSON.stringify(input),
    signal,
  });
  if (!res.ok) {
    if (res.status === 401) handleUnauthorized(new URL(url, "http://localhost").pathname);
    let detail = res.statusText || `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data && typeof data.detail === "string") detail = data.detail;
    } catch {
      /* not JSON */
    }
    throw new AgUiHttpError(res.status, detail);
  }
  if (!res.body) throw new AgUiHttpError(res.status, "The agent service sent no stream.");

  const parser = new SseParser();
  const decoder = new TextDecoder();
  const reader = res.body.getReader();
  const emit = (frames: string[]) => {
    for (const frame of frames) {
      const event = parseAgUiEvent(frame);
      if (event) onEvent(event);
    }
  };
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      emit(parser.push(decoder.decode(value, { stream: true })));
    }
    emit(parser.push(decoder.decode()));
    emit(parser.end());
  } finally {
    reader.releaseLock();
  }
}
