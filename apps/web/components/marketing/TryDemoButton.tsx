"use client";
/**
 * "Try the demo": opens the made-up demo house. Without a session it first
 * starts a guest session, so the visitor needs no account; with one, the demo
 * copy joins their own workspace. Errors show under the button.
 */
import { LoaderCircle } from "lucide-react";
import { cn } from "@/components/ui/cn";
import { useTryDemo } from "./session";

export function TryDemoButton({ className, label = "Try the demo" }: { className?: string; label?: string }) {
  const demo = useTryDemo();
  return (
    <span className="relative inline-flex flex-col items-center">
      <button type="button" className={cn(className)} onClick={demo.start} disabled={demo.pending} aria-busy={demo.pending || undefined}>
        {demo.pending ? <LoaderCircle size={18} strokeWidth={2} className="drc-spin" aria-hidden="true" /> : null}
        {label}
      </button>
      {demo.error ? (
        <span role="alert" className="mt-2 max-w-[320px] text-center text-secondary leading-5 text-danger">
          {demo.error}
        </span>
      ) : null}
    </span>
  );
}
