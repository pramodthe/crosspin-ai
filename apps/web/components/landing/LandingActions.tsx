"use client";
/**
 * The hero's two actions: a blue "Start free" (to sign up), or "Open
 * workspace" for someone already signed in; and "Try the demo", which opens
 * the made-up demo house, as a guest when the visitor has no session yet.
 */
import Link from "next/link";
import { marketingButton } from "@/components/marketing/buttons";
import { useMarketingSession } from "@/components/marketing/session";
import { TryDemoButton } from "@/components/marketing/TryDemoButton";

export function HeroActions() {
  const session = useMarketingSession();
  const signedIn = session.status === "signed-in";
  return (
    <div className="flex flex-col items-center">
      <div className="flex flex-wrap items-start justify-center gap-3">
        <Link href={signedIn ? session.homeHref : "/signup"} className={marketingButton("primary", "lg", "min-w-[148px]")}>
          {signedIn ? "Open workspace" : "Start free"}
        </Link>
        <TryDemoButton className={marketingButton("secondary", "lg", "min-w-[148px]")} />
      </div>
      <p className="mt-4 text-secondary text-muted">{signedIn ? "The demo copy joins your workspace." : "The demo is a made-up house. No sign-up needed."}</p>
    </div>
  );
}
