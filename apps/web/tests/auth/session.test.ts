import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { runAgent } from "../../lib/agui/client";
import { ApiError, api } from "../../lib/api/client";
import type { RunAgentInput } from "../../lib/api/types";
import {
  SESSION_KEY,
  authHeader,
  getSessionToken,
  handleUnauthorized,
  loginUrl,
  safeNextPath,
  setSessionToken,
  subscribeSession,
} from "../../lib/auth/token";

/** A browser window with just what the session code touches. */
function fakeWindow(path = "/p/abc", search = "?sheet=A-101", blocked = false) {
  const store = new Map<string, string>();
  const storage = {
    getItem: (k: string) => {
      if (blocked) throw new Error("blocked");
      return store.get(k) ?? null;
    },
    setItem: (k: string, v: string) => {
      if (blocked) throw new Error("blocked");
      store.set(k, v);
    },
    removeItem: (k: string) => {
      if (blocked) throw new Error("blocked");
      store.delete(k);
    },
  };
  const assign = vi.fn();
  const win = {
    localStorage: storage,
    location: { pathname: path, search, assign },
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  };
  vi.stubGlobal("window", win);
  return { store, assign };
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  vi.unstubAllGlobals();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the session token", () => {
  it("is kept in localStorage under drc.session and tells subscribers", () => {
    const { store } = fakeWindow();
    const seen: (string | null)[] = [];
    const stop = subscribeSession(() => seen.push(getSessionToken()));
    setSessionToken("tok-1");
    expect(store.get(SESSION_KEY)).toBe("tok-1");
    expect(authHeader()).toEqual({ Authorization: "Bearer tok-1" });
    setSessionToken(null);
    expect(store.has(SESSION_KEY)).toBe(false);
    expect(authHeader()).toEqual({});
    stop();
    setSessionToken("tok-2");
    expect(seen).toEqual(["tok-1", null]);
  });

  it("falls back to memory when storage is blocked", () => {
    fakeWindow("/", "", true);
    setSessionToken("tok-mem");
    expect(getSessionToken()).toBe("tok-mem");
    setSessionToken(null);
    expect(getSessionToken()).toBeNull();
  });

  it("is null on the server", () => {
    expect(getSessionToken()).toBeNull();
    expect(authHeader()).toEqual({});
  });
});

describe("where to go after logging in", () => {
  it("accepts only paths on this site", () => {
    expect(safeNextPath("/w/abc?tab=issues")).toBe("/w/abc?tab=issues");
    expect(safeNextPath("https://evil.example")).toBeNull();
    expect(safeNextPath("//evil.example/x")).toBeNull();
    expect(safeNextPath("/\\evil.example")).toBeNull();
    expect(safeNextPath("/login?next=/x")).toBeNull();
    expect(safeNextPath(null)).toBeNull();
    expect(loginUrl("/p/abc?sheet=A-101")).toBe("/login?next=%2Fp%2Fabc%3Fsheet%3DA-101");
    expect(loginUrl("https://evil.example")).toBe("/login");
  });
});

describe("a 401 from the API", () => {
  it("forgets the token and goes to the log-in page, coming back here", () => {
    const { store, assign } = fakeWindow();
    setSessionToken("expired");
    handleUnauthorized("/projects/abc");
    expect(store.has(SESSION_KEY)).toBe(false);
    expect(assign).toHaveBeenCalledWith("/login?next=%2Fp%2Fabc%3Fsheet%3DA-101");
  });

  it("from log-in means a wrong password: nothing happens", () => {
    const { store, assign } = fakeWindow("/login", "");
    setSessionToken("still-good");
    handleUnauthorized("/auth/login");
    expect(store.get(SESSION_KEY)).toBe("still-good");
    expect(assign).not.toHaveBeenCalled();
  });

  it("from /auth/me forgets the token but lets the page decide", () => {
    const { store, assign } = fakeWindow("/", "");
    setSessionToken("expired");
    handleUnauthorized("/auth/me");
    expect(store.has(SESSION_KEY)).toBe(false);
    expect(assign).not.toHaveBeenCalled();
  });

  it("never sends the log-in page to itself", () => {
    const { assign } = fakeWindow("/login", "?next=%2Fw");
    handleUnauthorized("/projects/abc");
    expect(assign).not.toHaveBeenCalled();
  });
});

describe("the REST client", () => {
  it("sends the session header and handles 401", async () => {
    const { assign } = fakeWindow("/w/ws1", "");
    setSessionToken("tok-rest");
    const fetchMock = vi.fn().mockResolvedValueOnce(json(200, { workspace: {}, projects: [] })).mockResolvedValueOnce(json(401, { detail: "Log in to continue." }));
    vi.stubGlobal("fetch", fetchMock);

    await api.workspace("ws1");
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer tok-rest");

    await expect(api.workspace("ws1")).rejects.toEqual(new ApiError(401, "Log in to continue."));
    expect(getSessionToken()).toBeNull();
    expect(assign).toHaveBeenCalledWith("/login?next=%2Fw%2Fws1");
  });

  it("keeps the token from log-in and forgets it on log-out", async () => {
    fakeWindow("/login", "");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { token: "tok-new", user: { id: "u1" } }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await api.login("sam@example.com", "a long password");
    expect(result.token).toBe("tok-new");
    expect(getSessionToken()).toBe("tok-new");
    await api.logout();
    expect((fetchMock.mock.calls[1][1] as RequestInit).headers).toMatchObject({ Authorization: "Bearer tok-new" });
    expect(getSessionToken()).toBeNull();
  });

  it("shows a wrong password as an error without leaving the page", async () => {
    const { assign } = fakeWindow("/login", "");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(401, { detail: "Email or password is wrong." })));
    await expect(api.login("sam@example.com", "nope nope nope")).rejects.toEqual(new ApiError(401, "Email or password is wrong."));
    expect(assign).not.toHaveBeenCalled();
  });
});

describe("the AG-UI client", () => {
  const input = { threadId: "t", runId: "r", state: {}, messages: [], tools: [], context: [], forwardedProps: {} } as unknown as RunAgentInput;

  it("sends the session header", async () => {
    fakeWindow();
    setSessionToken("tok-chat");
    const fetchImpl = vi.fn().mockResolvedValue(new Response("", { status: 200, headers: { "Content-Type": "text/event-stream" } }));
    await runAgent({ url: "http://api/agents/coordinator/run", input, onEvent: () => {}, fetchImpl: fetchImpl as unknown as typeof fetch });
    const headers = (fetchImpl.mock.calls[0][1] as RequestInit).headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer tok-chat");
  });

  it("goes to log in when the session has expired", async () => {
    const { assign } = fakeWindow("/p/abc", "");
    setSessionToken("expired");
    const fetchImpl = vi.fn().mockResolvedValue(json(401, { detail: "Log in to continue." }));
    await expect(runAgent({ url: "http://api/agents/coordinator/run", input, onEvent: () => {}, fetchImpl: fetchImpl as unknown as typeof fetch })).rejects.toMatchObject({ status: 401 });
    expect(getSessionToken()).toBeNull();
    expect(assign).toHaveBeenCalledWith("/login?next=%2Fp%2Fabc");
  });
});
