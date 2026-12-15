/**
 * Session hooks for pages: who is signed in, and a guard for pages inside the app.
 *
 *   const session = useRequireSession();          // in app/w/** and app/p/** layouts
 *   if (session.status !== "signed-in") return <Loading />;
 *   session.user.name; session.workspaces[0].id;
 *
 * `useSession()` reads the stored token and asks `GET /auth/me` who it
 * belongs to (cached for a minute; it refetches when the token changes, in
 * this tab or another). `useRequireSession()` does the same and sends a
 * signed-out person to `/login?next=<this page>`. `signOut()` ends the
 * session and goes to the log-in page with a full reload, so nothing of the
 * previous person stays in the page's cache.
 */
"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useSyncExternalStore } from "react";
import { api, ApiError } from "../api/client";
import type { Me, UserOut, WorkspaceMembership } from "../api/types";
import { clearSessionToken, currentPath, getSessionToken, loginUrl, subscribeSession } from "./token";

/**
 * Where the session stands:
 * - "loading": the token or the person is still being read (render a placeholder);
 * - "signed-in": `user` and `workspaces` are set;
 * - "signed-out": no token, or the API refused it;
 * - "error": the API could not be reached; `error` says why, `refresh()` tries again.
 */
export type SessionStatus = "loading" | "signed-in" | "signed-out" | "error";

export interface SessionState {
  status: SessionStatus;
  /** The session token; null when signed out or not read yet. */
  token: string | null;
  user: UserOut | null;
  /** The person's workspaces, in the order they joined them; empty until signed in. */
  workspaces: WorkspaceMembership[];
  error: Error | null;
  /** Ask the API again, e.g. after creating a workspace. */
  refresh: () => void;
}

/** Query key of `GET /auth/me` for one token. */
export const meQueryKey = (token: string | null) => ["auth", "me", token ?? "none"] as const;

const NO_WORKSPACES: WorkspaceMembership[] = [];

/** The stored token, kept up to date; undefined while the page is still hydrating. */
export function useSessionToken(): string | null | undefined {
  return useSyncExternalStore<string | null | undefined>(subscribeSession, getSessionToken, () => undefined);
}

/** Who is signed in, for any page (the landing page uses it to show "Open the app"). */
export function useSession(): SessionState {
  const token = useSessionToken();
  const me = useQuery<Me>({
    queryKey: meQueryKey(token ?? null),
    queryFn: () => api.me(),
    enabled: !!token,
    staleTime: 60_000,
    retry: (failures, error) => !(error instanceof ApiError && error.status < 500) && failures < 2,
  });
  const refresh = () => void me.refetch();
  const base = { token: token ?? null, refresh };

  if (token === undefined) return { ...base, status: "loading", user: null, workspaces: NO_WORKSPACES, error: null };
  if (!token) return { ...base, status: "signed-out", user: null, workspaces: NO_WORKSPACES, error: null };
  if (me.data) return { ...base, status: "signed-in", user: me.data.user, workspaces: me.data.workspaces, error: null };
  if (me.error) {
    // 401 also cleared the token (lib/api/client.ts); any other error is worth a retry.
    const refused = me.error instanceof ApiError && me.error.status === 401;
    return { ...base, status: refused ? "signed-out" : "error", user: null, workspaces: NO_WORKSPACES, error: me.error };
  }
  return { ...base, status: "loading", user: null, workspaces: NO_WORKSPACES, error: null };
}

/**
 * The session of a page that needs one: sends a signed-out person to
 * `/login?next=<this page>` and otherwise behaves like `useSession()`.
 *
 * Render the page only when `status === "signed-in"`; show a placeholder
 * for "loading" (and briefly for "signed-out", while the redirect happens),
 * and a retry for "error".
 */
export function useRequireSession(): SessionState {
  const session = useSession();
  const router = useRouter();
  useEffect(() => {
    if (session.status === "signed-out") router.replace(loginUrl(currentPath()));
  }, [session.status, router]);
  return session;
}

/**
 * End the session and go to `redirectTo` (the log-in page by default).
 *
 * The token is forgotten even when the API cannot be reached. The page is
 * reloaded, which empties every cache of the previous person's data.
 */
export async function signOut(redirectTo = "/login"): Promise<void> {
  try {
    await api.logout();
  } finally {
    clearSessionToken();
    if (typeof window !== "undefined") window.location.assign(redirectTo);
  }
}
