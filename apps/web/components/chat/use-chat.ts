"use client";
/**
 * The chat controller: sends a message as an AG-UI run, feeds each streamed
 * event to the chat reducer and its side effects, and stops on request.
 *
 * It registers `sendChat` and `stopChat` in the session store, so the top
 * bar, the panels and the Review view can post messages (e.g. "[event]
 * Revision uploaded: ...") or stop the run without holding the controller.
 * The workspace mounts it once; it must outlive the Review view, or switching
 * the right panel to another view would stop a run. A message sent while a
 * reply is still streaming waits and goes out when that run ends.
 */
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";
import { AGENT_RUN_URL } from "@/lib/api/client";
import { qk, useAgents } from "@/lib/api/hooks";
import type { AgentOut, FindingOut, ProjectDetail } from "@/lib/api/types";
import { AgUiHttpError, runAgent } from "@/lib/agui/client";
import { localId, toAgUiMessages } from "@/lib/agui/chat-state";
import { applyEventEffects, type EffectDeps } from "@/lib/agui/effects";
import { buildRunInput, randomHexId } from "@/lib/agui/input";
import { useSession } from "@/lib/agui/session-store";
import { storeActions } from "@/lib/agent-tools/dispatch";
import { buildCanvasContext, useCanvasStore } from "@/lib/store/canvas-store";
import { includedAgentIds } from "@/components/agents/agent-utils";
import { layerNamesFor, revisionIndex } from "@/components/panels/project-utils";

/** Turn a failed run into a message for the chat. */
export function chatErrorMessage(err: unknown): string {
  if (err instanceof AgUiHttpError) return err.message;
  if (err instanceof TypeError) return `Could not reach the agent service at ${AGENT_RUN_URL}. Check that the API is running, then send again.`;
  return err instanceof Error ? err.message : String(err);
}

function effectDeps(queryClient: QueryClient, projectId: string): EffectDeps {
  const canvas = useCanvasStore.getState();
  return {
    tools: storeActions(),
    upsertPresence: canvas.upsertPresence,
    clearPresence: canvas.clearPresence,
    setChangeHighlights: canvas.setChangeHighlights,
    mergeChanges: (changes) => useSession.getState().mergeChanges(changes),
    upsertFinding: (finding: FindingOut) =>
      queryClient.setQueryData<FindingOut[]>(qk.findings(projectId), (old) => {
        if (!old) return [finding];
        return old.some((f) => f.id === finding.id) ? old.map((f) => (f.id === finding.id ? finding : f)) : [finding, ...old];
      }),
    invalidate: (what) => {
      const keys = {
        findings: [qk.findings(projectId)],
        notices: [qk.notices(projectId)],
        project: [qk.project(projectId)],
        latestRun: [qk.latestRun(projectId)],
        rules: [qk.ruleLists(projectId), qk.agents(projectId)],
      }[what];
      for (const queryKey of keys) void queryClient.invalidateQueries({ queryKey });
    },
  };
}

export function useChatController(project: ProjectDetail) {
  const projectId = project.project.id;
  const queryClient = useQueryClient();
  const agents = useAgents(projectId);
  const abortRef = useRef<AbortController | null>(null);
  const queueRef = useRef<string[]>([]);
  const projectRef = useRef(project);
  const agentsRef = useRef<AgentOut[] | undefined>(agents.data);
  const sendRef = useRef<(text: string) => Promise<void>>(async () => {});

  useEffect(() => {
    projectRef.current = project;
  }, [project]);
  useEffect(() => {
    agentsRef.current = agents.data;
  }, [agents.data]);

  const send = useCallback(
    async (raw: string) => {
      const text = raw.trim();
      if (!text) return;
      const session = useSession.getState();
      if (session.chat.running) {
        queueRef.current.push(text);
        session.chatDispatch({ type: "note", id: localId("note"), text: `Queued until the current reply ends: ${text}` });
        return;
      }
      session.chatDispatch({ type: "user", id: randomHexId(), text });
      const runId = randomHexId();
      session.chatDispatch({ type: "runStart", runId });

      const state = useSession.getState();
      const p = projectRef.current;
      const activeId = useCanvasStore.getState().activeSheetRevisionId;
      const active = activeId ? revisionIndex(p).get(activeId) : undefined;
      const input = buildRunInput({
        threadId: state.chat.threadId,
        runId,
        messages: toAgUiMessages(state.chat.items),
        canvas: buildCanvasContext(active?.revision.sheet_number ?? null, layerNamesFor(p, activeId)),
        projectId,
        visitorId: state.visitorId,
        displayName: state.displayName || "Guest",
        includedAgentIds: includedAgentIds(agentsRef.current, state.excludedAgentIds),
      });

      const controller = new AbortController();
      abortRef.current = controller;
      const deps = effectDeps(queryClient, projectId);
      try {
        await runAgent({
          url: AGENT_RUN_URL,
          input,
          signal: controller.signal,
          onEvent: (event) => {
            useSession.getState().chatDispatch({ type: "event", event });
            applyEventEffects(event, useSession.getState().chat, deps);
          },
        });
        useSession.getState().chatDispatch({ type: "runEnd" });
      } catch (err) {
        if (controller.signal.aborted) useSession.getState().chatDispatch({ type: "stopped" });
        else useSession.getState().chatDispatch({ type: "error", id: localId("error"), message: chatErrorMessage(err) });
        useCanvasStore.getState().clearPresence();
      } finally {
        abortRef.current = null;
        void queryClient.invalidateQueries({ queryKey: qk.findings(projectId) });
        const next = queueRef.current.shift();
        if (next) void sendRef.current(next);
      }
    },
    [projectId, queryClient],
  );

  useEffect(() => {
    sendRef.current = send;
  }, [send]);

  const stop = useCallback(() => {
    queueRef.current = [];
    abortRef.current?.abort();
  }, []);

  // Let the rest of the workspace post messages and stop the run; stop any run when leaving the workspace.
  useEffect(() => {
    const post = (text: string) => void sendRef.current(text);
    const session = useSession.getState();
    session.registerSendChat(post);
    session.registerStopChat(stop);
    return () => {
      if (useSession.getState().sendChat === post) useSession.getState().registerSendChat(null);
      if (useSession.getState().stopChat === stop) useSession.getState().registerStopChat(null);
      abortRef.current?.abort();
    };
  }, [stop]);

  return { send, stop };
}
