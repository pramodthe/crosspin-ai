"use client";
/**
 * A panel that slides in from the right edge over the page, for reading
 * something in full without leaving the screen (an agent's details, a run
 * report). Escape or a click on the dimmed page closes it; focus moves in on
 * open and back to where it was on close.
 */
import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Icon } from "./icons";
import { IconButton } from "./overlays";
import { cn } from "./primitives";

export function SideSheet({
  open,
  title,
  onClose,
  header,
  children,
  className,
}: {
  open: boolean;
  /** The panel's name, e.g. "Architecture agent". Read by screen readers; shown as the heading unless `header` is given. */
  title: string;
  onClose: () => void;
  /** Replaces the plain title in the header, e.g. an avatar with a name and a line under it. */
  header?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    panel.current?.focus({ preventScroll: true });
    const onKey = (e: KeyboardEvent) => {
      // A popover or menu opened from inside the sheet answers Escape first.
      if (e.key === "Escape" && !document.querySelector("[data-floating-root]")) onCloseRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      previous?.focus?.();
    };
  }, [open]);

  if (!open || typeof document === "undefined") return null;
  return createPortal(
    <div className="fixed inset-0 z-50 flex justify-end bg-[rgb(21_23_28/0.28)]" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        className={cn("drc-pop-in flex h-full w-full max-w-[460px] flex-col border-l border-rule bg-surface shadow-pop outline-none", className)}
      >
        <div className="flex min-h-16 shrink-0 items-center gap-3 border-b border-rule py-3 pr-3 pl-6">
          <div className="min-w-0 flex-1">{header ?? <h2 className="truncate text-card-title font-semibold text-ink">{title}</h2>}</div>
          <IconButton label="Close" onClick={onClose}>
            <Icon.Close />
          </IconButton>
        </div>
        <div className="scroll-thin min-h-0 flex-1 overflow-y-auto">{children}</div>
      </div>
    </div>,
    document.body,
  );
}
