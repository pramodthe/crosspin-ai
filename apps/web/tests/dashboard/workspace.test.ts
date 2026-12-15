import { describe, expect, it, vi } from "vitest";
import { ensureWorkspace, workspaceNameFor, type WorkspaceDeps } from "../../components/dashboard/workspace";

/** A stand-in for localStorage and the API: counts what was created. */
function fakeDeps(over: Partial<WorkspaceDeps> = {}) {
  const store: { id: string | null } = { id: null };
  let made = 0;
  const create = vi.fn(async (name: string) => {
    made += 1;
    return { id: `ws-${made}`, name };
  });
  const deps: WorkspaceDeps = {
    read: () => store.id,
    write: (id) => {
      store.id = id;
    },
    create,
    ...over,
  };
  return { deps, store, create };
}

describe("workspaceNameFor", () => {
  it("names the workspace after the person", () => {
    expect(workspaceNameFor("Demo Drafter")).toBe("Demo Drafter's workspace");
    expect(workspaceNameFor("  Sam  ")).toBe("Sam's workspace");
  });

  it("falls back to My workspace without a name", () => {
    expect(workspaceNameFor("")).toBe("My workspace");
    expect(workspaceNameFor(null)).toBe("My workspace");
    expect(workspaceNameFor(undefined)).toBe("My workspace");
    expect(workspaceNameFor("Guest")).toBe("My workspace");
  });
});

describe("ensureWorkspace", () => {
  it("creates a workspace on first use and remembers it", async () => {
    const { deps, store, create } = fakeDeps({ displayName: "Demo Drafter" });
    await expect(ensureWorkspace(deps)).resolves.toBe("ws-1");
    expect(create).toHaveBeenCalledTimes(1);
    expect(create).toHaveBeenCalledWith("Demo Drafter's workspace");
    expect(store.id).toBe("ws-1");
  });

  it("reuses the remembered workspace afterwards without creating another", async () => {
    const { deps, create } = fakeDeps();
    const first = await ensureWorkspace(deps);
    const second = await ensureWorkspace(deps);
    const third = await ensureWorkspace(deps);
    expect([first, second, third]).toEqual(["ws-1", "ws-1", "ws-1"]);
    expect(create).toHaveBeenCalledTimes(1);
  });

  it("creates only one workspace when two calls overlap", async () => {
    const { deps, create } = fakeDeps();
    const [a, b] = await Promise.all([ensureWorkspace(deps), ensureWorkspace(deps)]);
    expect(a).toBe("ws-1");
    expect(b).toBe("ws-1");
    expect(create).toHaveBeenCalledTimes(1);
  });

  it("keeps a remembered workspace that still exists", async () => {
    const exists = vi.fn(async () => true);
    const { deps, store, create } = fakeDeps({ exists });
    store.id = "ws-old";
    await expect(ensureWorkspace(deps)).resolves.toBe("ws-old");
    expect(exists).toHaveBeenCalledWith("ws-old");
    expect(create).not.toHaveBeenCalled();
  });

  it("replaces a remembered workspace the server no longer has", async () => {
    const { deps, store, create } = fakeDeps({ exists: async () => false });
    store.id = "ws-gone";
    await expect(ensureWorkspace(deps)).resolves.toBe("ws-1");
    expect(create).toHaveBeenCalledTimes(1);
    expect(store.id).toBe("ws-1");
  });

  it("remembers nothing when creating fails, so the next call tries again", async () => {
    const { deps, store } = fakeDeps();
    const failing: WorkspaceDeps = { ...deps, create: vi.fn(async () => Promise.reject(new Error("API unreachable"))) };
    await expect(ensureWorkspace(failing)).rejects.toThrow("API unreachable");
    expect(store.id).toBeNull();
    await expect(ensureWorkspace(deps)).resolves.toBe("ws-1");
  });
});
