"use client";
/**
 * The nav bar's account actions: "Log in" and a blue "Start free" for
 * visitors, "Open workspace" for someone already signed in.
 */
import Link from "next/link";
import { marketingButton } from "./buttons";
import { useMarketingSession } from "./session";

export function NavAccount() {
  const session = useMarketingSession();

  if (session.status === "signed-in") {
    return (
      <Link href={session.homeHref} className={marketingButton("primary", "sm", "sm:h-10 sm:px-4 sm:text-secondary")}>
        Open workspace
      </Link>
    );
  }
  return (
    <div className="flex items-center gap-1.5">
      <Link href="/login" className={marketingButton("quiet", "sm", "hidden text-muted hover:text-ink md:inline-flex md:h-10 md:text-secondary")}>
        Log in
      </Link>
      <Link href="/signup" className={marketingButton("primary", "sm", "sm:h-10 sm:px-4 sm:text-secondary")}>
        Start free
      </Link>
    </div>
  );
}
