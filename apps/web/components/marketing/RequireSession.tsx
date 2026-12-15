"use client";
/**
 * The session guard for pages inside the app (`app/w/**` and `app/p/**`):
 * renders the page only for someone signed in. Without a session,
 * `useRequireSession()` sends the person to `/login?next=<this page>`; until
 * then, and while the session is checked, a quiet placeholder shows. When the
 * API cannot be reached it says so, with a way to try again.
 */
import { LoaderCircle, RotateCw } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { BrandMark } from "@/components/brand/BrandMark";
import { useSession as useChatSession } from "@/lib/agui/session-store";
import { useRequireSession } from "@/lib/auth";
import { marketingButton } from "./buttons";
import { gateView } from "./gate";

export function RequireSession({ children }: { children: ReactNode }) {
  const session = useRequireSession();
  const view = gateView(session.status);
  const user = session.user;
  const [namedFor, setNamedFor] = useState<string | null>(null);

  // Name comments and status changes after the account before the page mounts,
  // so the page never asks for a name the person gave when signing up.
  useEffect(() => {
    if (!user) return;
    useChatSession.getState().adoptAccountName(user.id, user.name);
    setNamedFor(user.id);
  }, [user]);

  if (view === "page" && user && namedFor === user.id) return <>{children}</>;

  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-5 bg-paper px-4 text-center text-ink">
      <BrandMark size={40} />
      {view === "retry" ? (
        <div role="alert" className="max-w-[36ch]">
          <p className="text-[18px] font-semibold">Could not reach the server</p>
          <p className="mt-1.5 text-[15px] leading-[22px] text-muted">Check that the API is running and your connection is on, then try again.</p>
          <button type="button" onClick={session.refresh} className={marketingButton("secondary", "md", "mt-5")}>
            <RotateCw size={18} strokeWidth={1.75} aria-hidden="true" />
            Try again
          </button>
        </div>
      ) : (
        <p role="status" className="flex items-center gap-2 text-[15px] text-muted">
          <LoaderCircle size={18} strokeWidth={2} className="drc-spin" aria-hidden="true" />
          {session.status === "signed-out" ? "Taking you to log in…" : "Opening your workspace…"}
        </p>
      )}
    </div>
  );
}
