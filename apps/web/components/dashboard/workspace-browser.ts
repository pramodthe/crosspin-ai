/**
 * The browser's workspace through the real API and localStorage: read the
 * remembered id, remember one, and create the workspace on first use. The
 * rules live in `workspace.ts`.
 */
import { api, ApiError } from "@/lib/api/client";
import { readStorage, writeStorage } from "@/lib/agui/session-store";
import { ensureWorkspace, WORKSPACE_KEY } from "./workspace";

const NAME_KEY = "drc.displayName";

/** The remembered workspace id in this browser; null when there is none. */
export function rememberedWorkspaceId(): string | null {
  return readStorage(WORKSPACE_KEY) || null;
}

/** Remember a workspace in this browser, unless it already remembers one (a shared link must not replace your own). */
export function rememberWorkspaceIfNone(workspaceId: string): void {
  if (!rememberedWorkspaceId()) writeStorage(WORKSPACE_KEY, workspaceId);
}

/**
 * Return this browser's workspace id through the real API and localStorage,
 * creating the workspace on first use.
 *
 * A remembered workspace the server no longer has is replaced; one that
 * cannot be checked (the API did not answer) is kept, so a brief outage does
 * not leave the person with a second, empty workspace.
 */
export function ensureBrowserWorkspace(): Promise<string> {
  return ensureWorkspace({
    read: rememberedWorkspaceId,
    write: (id) => writeStorage(WORKSPACE_KEY, id),
    create: (name) => api.createWorkspace(name),
    exists: async (id) => {
      try {
        await api.workspace(id);
        return true;
      } catch (err) {
        return !(err instanceof ApiError && err.status === 404);
      }
    },
    displayName: readStorage(NAME_KEY),
  });
}

/**
 * Return this browser's workspace id, or null when the API has no workspaces
 * at all (an older server answers 404 or 405 to creating one). Projects then
 * work as they did before workspaces: on their own, with no home.
 *
 * Raises:
 *     Any other failure, e.g. the API is unreachable, so the person is told.
 */
export async function workspaceIfSupported(): Promise<string | null> {
  try {
    return await ensureBrowserWorkspace();
  } catch (err) {
    if (err instanceof ApiError && (err.status === 404 || err.status === 405)) return null;
    throw err;
  }
}
