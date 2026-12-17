/**
 * A control that is shown but not available yet ("Contact us", "Forgot
 * password?"), with a tooltip saying why. It stays focusable, so keyboard and
 * screen-reader users meet the reason too: the tooltip shows on hover and on
 * focus, and is linked with `aria-describedby`.
 */
import { useId, type ReactNode } from "react";
import { cn } from "@/components/ui/cn";

export function DisabledAction({ children, reason, className, wrapperClassName }: { children: ReactNode; reason: string; className?: string; wrapperClassName?: string }) {
  const id = useId();
  return (
    <span className={cn("group relative inline-flex", wrapperClassName)}>
      <span role="link" aria-disabled="true" tabIndex={0} aria-describedby={id} className={cn("cursor-not-allowed", className)}>
        {children}
      </span>
      <span
        role="tooltip"
        id={id}
        className="pointer-events-none invisible absolute bottom-full left-1/2 z-10 mb-2 -translate-x-1/2 rounded-[8px] bg-ink px-2.5 py-1.5 text-compact font-medium whitespace-nowrap text-white opacity-0 shadow-float transition-opacity group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:opacity-100"
      >
        {reason}
      </span>
    </span>
  );
}
