"use client";
/**
 * The pages outside the app and the session: whether the visitor is signed
 * in, signing up, logging in, and "Try the demo". A thin layer over
 * `lib/auth` and the auth calls in `lib/api/client.ts`, so the marketing
 * pages depend on one small shape.
 */
import { useMutation } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api/client";
import { getSessionToken, useSession } from "@/lib/auth";

export type MarketingSession = { status: "loading" } | { status: "signed-out" } | { status: "signed-in"; homeHref: string };

/**
 * Return whether the visitor is signed in, and the link to their workspace when they are.
 *
 * Returns:
 *     "loading" until the stored session is checked; "signed-in" with the
 *     first workspace's page (or "/" when they have none); otherwise
 *     "signed-out", including when the API cannot be reached.
 */
export function useMarketingSession(): MarketingSession {
  const session = useSession();
  if (session.status === "loading") return { status: "loading" };
  if (session.status === "signed-in") {
    const first = session.workspaces[0];
    return { status: "signed-in", homeHref: first ? `/w/${first.id}` : "/" };
  }
  return { status: "signed-out" };
}

/**
 * Turn an error from the API into one plain sentence for the visitor.
 *
 * Args:
 *     err: Whatever was thrown, e.g. an `ApiError` or a network `TypeError`.
 *
 * Returns:
 *     The server's message for an `ApiError`; otherwise a sentence saying the
 *     server could not be reached.
 */
export function friendlyError(err: unknown): string {
  if (err instanceof ApiError) return err.message || `The server answered ${err.status}.`;
  return "Could not reach the server. Check your connection and try again.";
}

/**
 * Open the demo house and return its page.
 *
 * With a session the demo copy joins the person's own workspace. Without one
 * (or when the stored session has expired) a guest session is started, which
 * comes with its own demo copy.
 *
 * Returns:
 *     The demo project's page, e.g. "/p/3f2a...".
 *
 * Raises:
 *     ApiError: From the server, e.g. 429 after too many guest starts.
 */
export async function openDemo(): Promise<string> {
  if (getSessionToken()) {
    try {
      return `/p/${(await api.openDemo()).id}`;
    } catch (err) {
      // An expired session was just forgotten (lib/auth/token.ts); carry on as a guest.
      if (!(err instanceof ApiError && err.status === 401)) throw err;
    }
  }
  return `/p/${(await api.guest()).project.id}`;
}

/** Open the demo house: start the request, and know when it is pending or failed. */
export function useTryDemo(): { start: () => void; pending: boolean; error: string | null } {
  const router = useRouter();
  const demo = useMutation({ mutationFn: openDemo, onSuccess: (href) => router.push(href) });
  // Stays pending after success too, while the next page loads.
  return { start: () => demo.mutate(), pending: demo.isPending || demo.isSuccess, error: demo.error ? friendlyError(demo.error) : null };
}

export interface SignUpInput {
  name: string;
  email: string;
  password: string;
}

export interface LogInInput {
  email: string;
  password: string;
}

/**
 * Create an account (with its first workspace) and sign in.
 *
 * Returns:
 *     Where to go next: the new workspace, e.g. "/w/3f2a...".
 *
 * Raises:
 *     ApiError: From the server: 400 for a bad email, short password or empty
 *         name; 409 when the email is taken; 429 after too many attempts.
 */
export async function signUp(input: SignUpInput): Promise<string> {
  const result = await api.signup(input.email, input.password, input.name);
  return `/w/${result.workspace.id}`;
}

/**
 * Log in.
 *
 * Args:
 *     input: Email and password.
 *     next: A safe path to return to, or null for the person's first workspace.
 *
 * Returns:
 *     Where to go next: `next`, else the first workspace, else the landing page.
 *
 * Raises:
 *     ApiError: From the server: 401 "Email or password is wrong."; 429 after
 *         too many attempts.
 */
export async function logIn(input: LogInInput, next: string | null): Promise<string> {
  await api.login(input.email, input.password);
  if (next) return next;
  const me = await api.me();
  return me.workspaces[0] ? `/w/${me.workspaces[0].id}` : "/";
}
