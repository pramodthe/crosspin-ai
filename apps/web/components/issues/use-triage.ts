"use client";
/**
 * The React side of issue triage: runs a triage action against the cached
 * issue list (TanStack Query) so the interface updates at once, and reports
 * a failure as a message to show next to the controls.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { api } from "@/lib/api/client";
import { qk } from "@/lib/api/hooks";
import type { FindingOut } from "@/lib/api/types";
import { currentName } from "@/lib/agui/session-store";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { errorMessage } from "@/components/panels/upload-flow";
import { STATUS_LABEL } from "./issue-utils";
import { runTriage, type TriageAction } from "./triage";

export interface IssueTriage {
  /** Carry out an action on an issue; resolves when the server has answered. */
  triage: (finding: FindingOut, action: TriageAction) => Promise<void>;
  /** The kind of action in flight, for busy states; null when idle. */
  pending: TriageAction["type"] | null;
  /** Why the last action failed; null when it worked. */
  error: string | null;
}

export function useIssueTriage(projectId: string): IssueTriage {
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<TriageAction["type"] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const triage = useCallback(
    async (finding: FindingOut, action: TriageAction) => {
      setError(null);
      setPending(action.type);
      const key = qk.findings(projectId);
      // Stop a poll that is in the air from overwriting the optimistic value.
      await queryClient.cancelQueries({ queryKey: key });
      try {
        const saved = await runTriage(finding, action, currentName(), {
          patchFinding: api.patchFinding,
          writeFinding: (f) => queryClient.setQueryData<FindingOut[]>(key, (old) => old?.map((x) => (x.id === f.id ? f : x))),
        });
        if (action.type === "status") {
          useCanvasStore.getState().pushEvent({
            kind: "finding_status",
            detail: `"${saved.title}" marked ${STATUS_LABEL[saved.status].toLowerCase()} by ${currentName()}${action.disableRule ? "; its rule was turned off" : ""}`,
          });
          if (action.disableRule) {
            void queryClient.invalidateQueries({ queryKey: qk.ruleLists(projectId) });
            void queryClient.invalidateQueries({ queryKey: qk.agents(projectId) });
          }
        }
      } catch (err) {
        setError(errorMessage(err));
      } finally {
        setPending(null);
        void queryClient.invalidateQueries({ queryKey: key });
      }
    },
    [projectId, queryClient],
  );

  return { triage, pending, error };
}
