"use client";
/**
 * Small building blocks for the canvas's floating chrome: the lifted
 * surfaces, the round icon button and its tooltip, and the shared styles of
 * the tool forms.
 *
 * Everything that floats over the canvas is `bg-surface` with `shadow-float`.
 * These live with the canvas so it does
 * not depend on the shell's components while both are being rebuilt.
 */
import type { ButtonHTMLAttributes, ReactNode } from "react";

/** Join class names, skipping empty ones. */
export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

/** A pill that floats over the canvas. In the dark theme a hairline ring keeps its edge crisp against the dark canvas. */
export const FLOAT_PILL = "pointer-events-auto flex items-center rounded-full bg-surface shadow-float dark:ring-1 dark:ring-rule";
/** A card that floats over the canvas (tool forms, hints, messages). */
export const FLOAT_CARD = "pointer-events-auto rounded-card bg-surface shadow-float dark:ring-1 dark:ring-rule";

export const BTN_PRIMARY =
  "inline-flex h-8 items-center justify-center rounded-control bg-ink px-3 text-[12.5px] font-medium text-surface transition-opacity hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-40";
export const BTN_GHOST =
  "inline-flex h-8 items-center justify-center rounded-control px-3 text-[12.5px] font-medium text-muted transition-colors hover:bg-sunken hover:text-ink disabled:opacity-40";
export const BTN_DANGER =
  "inline-flex h-8 items-center justify-center rounded-control bg-danger-soft px-3 text-[12.5px] font-medium text-danger transition-opacity hover:opacity-85 disabled:opacity-40";
/** A text field. Focus shows the app-wide focus ring (`:focus-visible` in globals.css), so it adds none of its own. */
export const FIELD = "w-full rounded-control border border-rule-strong bg-surface px-2.5 text-[13.5px] text-ink placeholder:text-faint";

export interface TipProps {
  /** What the control does, e.g. "Measure". */
  label: string;
  /** Its keyboard shortcut, e.g. "M". */
  keys?: string;
  /** Which side of the control the tooltip opens on. Default "top". */
  side?: "top" | "bottom";
  /** How the tooltip lines up with the control; use "start" or "end" near a canvas edge. Default "center". */
  align?: "start" | "center" | "end";
  children: ReactNode;
}

/**
 * Show a small tooltip with a name and shortcut when the control inside is hovered or focused.
 *
 * The tooltip is decoration for sighted mouse and keyboard users (it is
 * `aria-hidden`); give the control itself an `aria-label`.
 */
export function Tip({ label, keys, side = "top", align = "center", children }: TipProps) {
  return (
    <span className="group/tip relative inline-flex">
      {children}
      <span
        aria-hidden="true"
        className={cx(
          "pointer-events-none absolute z-50 flex items-center gap-1.5 whitespace-nowrap rounded-control bg-ink px-2 py-1.5 text-[11.5px] font-medium leading-none text-surface opacity-0 shadow-float",
          "transition-opacity duration-100 group-hover/tip:opacity-100 group-hover/tip:delay-300 group-has-[:focus-visible]/tip:opacity-100",
          side === "top" ? "bottom-full mb-2.5" : "top-full mt-2.5",
          align === "center" ? "left-1/2 -translate-x-1/2" : align === "start" ? "left-0" : "right-0",
        )}
      >
        {label}
        {keys ? <kbd className="rounded-[4px] bg-surface/20 px-1 py-0.5 font-sans text-[10.5px] leading-none">{keys}</kbd> : null}
      </span>
    </span>
  );
}

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "title"> {
  /** The accessible name and the tooltip's text. */
  label: string;
  /** Keyboard shortcut shown in the tooltip, e.g. "V". */
  keys?: string;
  /** Pressed state for a tool or a toggle; leave undefined for a plain action. */
  active?: boolean;
  tipSide?: TipProps["side"];
  tipAlign?: TipProps["align"];
  children: ReactNode;
}

/** A 36 px round icon button with a tooltip, for the floating pills. */
export function IconButton({ label, keys, active, tipSide, tipAlign, className, children, ...rest }: IconButtonProps) {
  return (
    <Tip label={label} keys={keys} side={tipSide} align={tipAlign}>
      <button
        type="button"
        aria-label={label}
        aria-pressed={active}
        aria-keyshortcuts={keys && keys.length === 1 ? keys : undefined}
        className={cx(
          "flex size-9 items-center justify-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-35",
          active ? "bg-accent-soft text-accent" : "text-muted hover:bg-sunken hover:text-ink disabled:hover:bg-transparent disabled:hover:text-muted",
          className,
        )}
        {...rest}
      >
        {children}
      </button>
    </Tip>
  );
}

/** A thin upright divider between groups in a pill. */
export function PillDivider() {
  return <span aria-hidden="true" className="mx-1 h-5 w-px shrink-0 bg-rule" />;
}

/** A small spinning ring for "working" states. */
export function Spinner({ size = 12 }: { size?: number }) {
  return <span aria-hidden="true" className="drc-spin inline-block shrink-0 rounded-full border-[1.5px] border-rule-strong border-t-muted" style={{ width: size, height: size }} />;
}
