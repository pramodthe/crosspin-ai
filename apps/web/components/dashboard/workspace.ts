/**
 * The browser's workspace: which one it remembers and how one is made on
 * first use (docs/contract-v2.md section 3, Navigation).
 *
 * There are no accounts in this version. A workspace is a random id; the
 * browser keeps it in localStorage under "drc.workspaceId" and the landing
 * page creates one the first time it is needed. New projects and the demo
 * copy join it. `ensureWorkspace` takes its storage and network as arguments
 * so it can be tested without either; `workspace-browser.ts` supplies the
 * real ones.
 */

export const WORKSPACE_KEY = "drc.workspaceId";

/**
 * Name a new workspace after the person.
 *
 * Args:
 *     displayName: The name the person gave, e.g. "Demo Drafter"; may be empty.
 *
 * Returns:
 *     "Demo Drafter's workspace", or "My workspace" when there is no name
 *     yet (or it is the stand-in "Guest").
 */
export function workspaceNameFor(displayName: string | null | undefined): string {
  const name = (displayName ?? "").trim();
  if (!name || name.toLowerCase() === "guest") return "My workspace";
  return `${name}'s workspace`;
}

export interface WorkspaceDeps {
  /** Read the remembered workspace id; null when there is none or storage is blocked. */
  read: () => string | null;
  /** Remember a workspace id. */
  write: (id: string) => void;
  /** Create a workspace on the server. */
  create: (name: string) => Promise<{ id: string }>;
  /** Check a remembered id still exists: false only when the server says it does not. Leave out to trust it. */
  exists?: (id: string) => Promise<boolean>;
  /** The person's display name, for the new workspace's name. */
  displayName?: string | null;
}

let inFlight: Promise<string> | null = null;

/**
 * Return this browser's workspace id, creating the workspace the first time.
 *
 * A remembered id is reused without creating anything. When `exists` is given
 * and reports the remembered workspace gone (the server's data was reset), a
 * new one is created and remembered in its place. Calls that overlap share
 * one request, so a double click cannot create two workspaces.
 *
 * Args:
 *     deps: Storage and network access; see `WorkspaceDeps`.
 *
 * Returns:
 *     The workspace id.
 *
 * Raises:
 *     Whatever `create` raises (e.g. the API is unreachable). Nothing is
 *     remembered in that case, so the next call tries again.
 */
export function ensureWorkspace(deps: WorkspaceDeps): Promise<string> {
  if (inFlight) return inFlight;
  const work = (async () => {
    const remembered = deps.read();
    if (remembered && (!deps.exists || (await deps.exists(remembered)))) return remembered;
    const created = await deps.create(workspaceNameFor(deps.displayName));
    deps.write(created.id);
    return created.id;
  })();
  inFlight = work;
  const clear = () => {
    if (inFlight === work) inFlight = null;
  };
  work.then(clear, clear);
  return work;
}
