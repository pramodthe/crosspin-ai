/**
 * Build the `RunAgentInput` sent to the coordinator with every message.
 */
import type { AgUiMessage, CanvasContext, RunAgentInput } from "../api/types";

export interface RunInputParts {
  threadId: string;
  runId: string;
  /** The prior conversation plus the new user message, text only. */
  messages: AgUiMessage[];
  canvas: CanvasContext;
  projectId: string;
  visitorId: string;
  displayName: string;
  includedAgentIds: string[];
}

/**
 * Assemble the request body for `POST /agents/coordinator/run`.
 *
 * Returns:
 *     The input with the canvas state as the one `canvas_state` context entry
 *     (a JSON string) and the visitor, project and chosen agents in
 *     `forwardedProps`. `tools` is always empty: browser tools are known to
 *     the server.
 */
export function buildRunInput(p: RunInputParts): RunAgentInput {
  return {
    threadId: p.threadId,
    runId: p.runId,
    state: {},
    messages: p.messages,
    tools: [],
    context: [{ description: "canvas_state", value: JSON.stringify(p.canvas) }],
    forwardedProps: {
      projectId: p.projectId,
      visitorId: p.visitorId,
      displayName: p.displayName,
      includedAgentIds: p.includedAgentIds,
    },
  };
}

/** Return a random 32-hex-character id, like the server's ids. */
export function randomHexId(): string {
  const bytes = new Uint8Array(16);
  if (typeof crypto !== "undefined" && crypto.getRandomValues) crypto.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}
