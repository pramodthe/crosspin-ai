"use client";
/**
 * A small modal dialog: dimmed backdrop, Escape to close (when allowed),
 * focus moved into the dialog on open and returned on close.
 */
import { useEffect, useRef, type ReactNode } from "react";
import { cn } from "./primitives";

export function Dialog({
  open,
  title,
  description,
  onClose,
  children,
  className,
  dismissable = true,
}: {
  open: boolean;
  title: string;
  /** One quiet line under the title. */
  description?: ReactNode;
  onClose?: () => void;
  children: ReactNode;
  className?: string;
  /** False when the person must answer, e.g. the first display-name prompt. */
  dismissable?: boolean;
}) {
  const panel = useRef<HTMLDivElement>(null);
  // Keep the latest onClose without re-running the focus effect on every parent render.
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    const first = panel.current?.querySelector<HTMLElement>("input, textarea, select, button");
    first?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && dismissable) onCloseRef.current?.();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      previous?.focus?.();
    };
  }, [open, dismissable]);

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[rgb(21_23_28/0.32)] p-4" onMouseDown={(e) => e.target === e.currentTarget && dismissable && onClose?.()}>
      <div ref={panel} role="dialog" aria-modal="true" aria-label={title} className={cn("drc-pop-in w-full max-w-[440px] rounded-float border border-rule bg-surface p-6 shadow-pop", className)}>
        <h2 className="text-[22px] leading-7 font-semibold tracking-[-0.01em] text-ink">{title}</h2>
        {description ? <p className="mt-1.5 text-[15px] leading-relaxed text-muted">{description}</p> : null}
        <div className="mt-5">{children}</div>
      </div>
    </div>
  );
}
