/**
 * Which agent's detail sheet is open (null when none). Any avatar can open
 * it; the sheet itself is mounted once per screen (`AgentDetailSheet`).
 */
import { create } from "zustand";

export interface AgentSheetState {
  agentId: string | null;
  /** The project whose rules are counted; null on a workspace screen. */
  projectId: string | null;
  open: (agentId: string, projectId?: string | null) => void;
  close: () => void;
}

export const useAgentSheet = create<AgentSheetState>((set) => ({
  agentId: null,
  projectId: null,
  open: (agentId, projectId = null) => set({ agentId, projectId }),
  close: () => set({ agentId: null }),
}));

/** Open an agent's detail sheet, e.g. from an avatar's click handler. */
export function openAgentSheet(agentId: string, projectId?: string | null): void {
  useAgentSheet.getState().open(agentId, projectId);
}
