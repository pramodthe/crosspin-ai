/**
 * Workspace session state owned by the shell, panels and chat (W2).
 *
 * Holds who the visitor is (display name and visitor id from localStorage,
 * R1.7), which reviewers are left out of a review (R13.5), the revision
 * changes seen in this session (R10.4), upload progress, and the chat
 * transcript. The workspace registers `sendChat` and `stopChat` so the top
 * bar and the panels can post a message (e.g. "[event] Revision uploaded:
 * A-101 rev B") or stop the run.
 */
import { create } from "zustand";
import type { RevisionChanges } from "../api/types";
import { chatReducer, initialChatState, type ChatAction, type ChatState } from "./chat-state";
import { randomHexId } from "./input";

const NAME_KEY = "drc.displayName";
/** The account the stored display name belongs to. */
const NAME_USER_KEY = "drc.displayNameUser";
const VISITOR_KEY = "drc.visitorId";

/** Read a localStorage value; null when storage is blocked or empty. */
export function readStorage(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** Write a localStorage value; ignored when storage is blocked. */
export function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* private mode or blocked storage: keep the value for this page only */
  }
}

export interface UploadJob {
  id: string;
  label: string;
  stage: "uploading" | "registering" | "reading" | "linking" | "done" | "failed";
  done: number;
  total: number;
  failed: number;
  message: string | null;
}

export interface SessionState {
  identityLoaded: boolean;
  visitorId: string;
  displayName: string;
  excludedAgentIds: string[];
  changes: RevisionChanges[];
  uploads: UploadJob[];
  chat: ChatState;
  sendChat: ((text: string) => void) | null;
  stopChat: (() => void) | null;

  loadIdentity: () => void;
  setDisplayName: (name: string) => void;
  /** Use the signed-in account's name, unless the person changed it for this account. */
  adoptAccountName: (userId: string, name: string) => void;
  toggleAgent: (agentId: string) => void;
  mergeChanges: (changes: RevisionChanges[]) => void;
  upsertUpload: (job: UploadJob) => void;
  dismissUpload: (id: string) => void;
  chatDispatch: (action: ChatAction) => void;
  registerSendChat: (fn: ((text: string) => void) | null) => void;
  registerStopChat: (fn: (() => void) | null) => void;
}

export const useSession = create<SessionState>((set, get) => ({
  identityLoaded: false,
  visitorId: "",
  displayName: "",
  excludedAgentIds: [],
  changes: [],
  uploads: [],
  chat: initialChatState(randomHexId()),
  sendChat: null,
  stopChat: null,

  loadIdentity: () => {
    if (get().identityLoaded) return;
    let visitorId = readStorage(VISITOR_KEY);
    if (!visitorId) {
      visitorId = randomHexId();
      writeStorage(VISITOR_KEY, visitorId);
    }
    set({ identityLoaded: true, visitorId, displayName: readStorage(NAME_KEY) ?? "" });
  },
  setDisplayName: (name) => {
    const clean = name.trim().slice(0, 60);
    writeStorage(NAME_KEY, clean);
    set({ displayName: clean });
  },
  adoptAccountName: (userId, name) => {
    // Keep a name the person changed for this account; take the account's
    // name when someone else signs in on this browser or none is set yet.
    const current = readStorage(NAME_KEY) ?? "";
    if (current && readStorage(NAME_USER_KEY) === userId) return;
    const clean = name.trim().slice(0, 60) || "Guest";
    writeStorage(NAME_KEY, clean);
    writeStorage(NAME_USER_KEY, userId);
    set({ displayName: clean });
  },
  toggleAgent: (agentId) =>
    set((s) => ({
      excludedAgentIds: s.excludedAgentIds.includes(agentId) ? s.excludedAgentIds.filter((x) => x !== agentId) : [...s.excludedAgentIds, agentId],
    })),
  mergeChanges: (changes) =>
    set((s) => {
      const key = (c: RevisionChanges) => `${c.sheet_id}:${c.old_revision_id}:${c.new_revision_id}`;
      const incoming = new Map(changes.map((c) => [key(c), c]));
      return { changes: [...changes, ...s.changes.filter((c) => !incoming.has(key(c)))] };
    }),
  upsertUpload: (job) => set((s) => ({ uploads: [job, ...s.uploads.filter((j) => j.id !== job.id)] })),
  dismissUpload: (id) => set((s) => ({ uploads: s.uploads.filter((j) => j.id !== id) })),
  chatDispatch: (action) => set((s) => ({ chat: chatReducer(s.chat, action) })),
  registerSendChat: (fn) => set({ sendChat: fn }),
  registerStopChat: (fn) => set({ stopChat: fn }),
}));

/** The display name to attach to comments and status changes. */
export function currentName(): string {
  return useSession.getState().displayName || "Guest";
}
