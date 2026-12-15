/**
 * The session token, kept in the browser, and what to do when the API refuses it.
 *
 * The API gives a token on sign-up, log-in or "try as a guest"; every request
 * sends it back as `Authorization: Bearer <token>`. It lives in localStorage
 * under `drc.session`, so it survives reloads and is shared by the tabs of
 * one browser (a change in one tab reaches the others through the `storage`
 * event). When storage is blocked (private mode, strict settings) the token
 * is kept in memory for this page only.
 *
 * This module has no React in it, so the REST client and the AG-UI client
 * can use it. The hooks are in `./session.ts`.
 */

export const SESSION_KEY = "drc.session";

/** Pages that must never send the person to the log-in page again (no loops). */
const AUTH_PAGES = ["/login", "/signup"];

type Listener = () => void;
const listeners = new Set<Listener>();
let memoryToken: string | null = null;

/** The stored session token; null when signed out (and always on the server). */
export function getSessionToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(SESSION_KEY) || null;
  } catch {
    return memoryToken;
  }
}

/** Store a new session token (null signs out) and tell every subscriber. */
export function setSessionToken(token: string | null): void {
  memoryToken = token;
  if (typeof window !== "undefined") {
    try {
      if (token) window.localStorage.setItem(SESSION_KEY, token);
      else window.localStorage.removeItem(SESSION_KEY);
    } catch {
      /* blocked storage: the in-memory copy above serves this page */
    }
  }
  for (const listener of [...listeners]) listener();
}

/** Forget the session token, e.g. after the API said it has expired. */
export function clearSessionToken(): void {
  setSessionToken(null);
}

/**
 * Call `listener` whenever the token changes, in this tab or another one.
 *
 * @returns A function that stops listening.
 */
export function subscribeSession(listener: Listener): () => void {
  listeners.add(listener);
  const onStorage = (event: StorageEvent) => {
    if (event.key === SESSION_KEY || event.key === null) listener();
  };
  if (typeof window !== "undefined") window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    if (typeof window !== "undefined") window.removeEventListener("storage", onStorage);
  };
}

/** The header that carries the session, or an empty object when signed out. */
export function authHeader(): Record<string, string> {
  const token = getSessionToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/**
 * A `next` value that is safe to go to after logging in: a path on this site.
 *
 * Refuses full addresses and `//host` paths, so a crafted link such as
 * `/login?next=https://evil.example` cannot send the person elsewhere.
 *
 * @param next The raw `next` query value, e.g. "/w/3f2a…?tab=issues".
 * @returns The path, or null when it is missing or not a path on this site.
 */
export function safeNextPath(next: string | null | undefined): string | null {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return null;
  if (AUTH_PAGES.some((page) => next === page || next.startsWith(`${page}?`))) return null;
  return next;
}

/** The log-in page's address, coming back to `next` afterwards, e.g. "/login?next=%2Fw%2F3f2a". */
export function loginUrl(next?: string | null): string {
  const target = safeNextPath(next);
  return target ? `/login?next=${encodeURIComponent(target)}` : "/login";
}

/** The current page as a path with its query, e.g. "/p/3f2a…?sheet=A-101". */
export function currentPath(): string {
  if (typeof window === "undefined") return "/";
  return `${window.location.pathname}${window.location.search}`;
}

/** Go to the log-in page, coming back here afterwards; does nothing on the log-in or sign-up page. */
export function redirectToLogin(): void {
  if (typeof window === "undefined") return;
  if (AUTH_PAGES.includes(window.location.pathname)) return;
  window.location.assign(loginUrl(currentPath()));
}

/**
 * React to a 401 from the API for a request to `path`.
 *
 * A 401 from log-in or sign-up means a wrong password, not an expired
 * session, so nothing happens. From `/auth/me` the token is forgotten and the
 * page decides (the landing page just shows "Log in"). From anything else the
 * token is forgotten and the person is sent to log in.
 */
export function handleUnauthorized(path: string): void {
  if (path.startsWith("/auth/login") || path.startsWith("/auth/signup")) return;
  clearSessionToken();
  if (!path.startsWith("/auth/")) redirectToLogin();
}
