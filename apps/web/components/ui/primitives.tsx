"use client";
/**
 * The UI kit's basic controls (docs/ui-redesign-v3.md section 1): buttons,
 * chips, count badges, a segmented control, a switch, text fields, a progress
 * bar, a spinner, empty states, inline errors and panel headings.
 *
 * Inter throughout: 16 px body, 14 secondary, 12 meta, 18 card titles, 22
 * panel titles, 32 page titles. Section labels inside cards are uppercase
 * 12 px with 0.06 em tracking (`LABEL`), as in the owner's references.
 * Radii by role: controls `rounded-control`, cards `rounded-card`, floating
 * things `rounded-float`, pills and avatars fully round. Focus uses the
 * global `:focus-visible` outline from app/globals.css.
 */
import {
  forwardRef,
  useRef,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type KeyboardEvent,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";
import { cn } from "./cn";
import { Icon } from "./icons";

export { cn };

// ---------------------------------------------------------------------------
// Buttons
// ---------------------------------------------------------------------------

export type ButtonVariant = "primary" | "secondary" | "ghost" | "ai" | "danger" | "success";
export type ButtonSize = "xs" | "sm" | "md" | "lg";

const BUTTON_VARIANT: Record<ButtonVariant, string> = {
  // Interface blue: the default call to action (links, send, create).
  primary: "bg-accent text-accent-ink border-transparent hover:bg-accent-hover active:bg-accent-hover",
  secondary: "bg-surface text-ink border-rule-strong hover:bg-surface-2 active:bg-sunken",
  ghost: "bg-transparent text-muted border-transparent hover:bg-sunken hover:text-ink active:bg-rule",
  // Kept so older callers still compile; renders like primary.
  ai: "bg-accent text-accent-ink border-transparent hover:bg-accent-hover active:bg-accent-hover",
  danger: "bg-surface text-danger border-rule-strong hover:bg-danger-soft active:bg-danger-soft",
  // Green: the one action that moves the work forward (Run review), as in the references.
  success: "bg-ok text-ok-ink border-transparent hover:bg-ok-hover active:bg-ok-hover",
};
const BUTTON_SIZE: Record<ButtonSize, string> = {
  xs: "h-8 px-2.5 text-[13px] gap-1.5",
  sm: "h-9 px-3 text-[14px] gap-1.5",
  md: "h-10 px-4 text-[15px] gap-2",
  // Page-level actions beside a 32 px page title.
  lg: "h-11 px-5 text-[16px] gap-2",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Show a spinner and block clicks while work is in progress. */
  busy?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "sm", busy, className, children, disabled, type = "button", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      className={cn(
        "inline-flex shrink-0 select-none items-center justify-center rounded-control border font-medium whitespace-nowrap transition-[background-color,border-color,color,filter] duration-100 disabled:cursor-not-allowed disabled:opacity-45",
        BUTTON_VARIANT[variant],
        BUTTON_SIZE[size],
        className,
      )}
      {...rest}
    >
      {busy ? <Spinner className="size-3.5" /> : null}
      {children}
    </button>
  );
});

/** Class names for a link that should look like a button, e.g. "Open in email". */
export function buttonClass(variant: ButtonVariant = "secondary", size: ButtonSize = "sm", className?: string): string {
  return cn(
    "inline-flex shrink-0 select-none items-center justify-center rounded-control border font-medium whitespace-nowrap transition-[background-color,border-color,color] duration-100",
    BUTTON_VARIANT[variant],
    BUTTON_SIZE[size],
    className,
  );
}

// ---------------------------------------------------------------------------
// Chips and badges
// ---------------------------------------------------------------------------

export type Tone = "neutral" | "accent" | "ok" | "warn" | "danger";
const CHIP_TONE: Record<Tone, string> = {
  neutral: "bg-sunken text-muted",
  accent: "bg-accent-soft text-accent",
  ok: "bg-ok-soft text-ok",
  warn: "bg-warn-soft text-warn",
  danger: "bg-danger-soft text-danger",
};

/** A small rounded label: a status, a kind, an assignee. */
export function Chip({ tone = "neutral", children, className, title }: { tone?: Tone; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={cn("inline-flex h-6 max-w-full shrink-0 items-center gap-1 rounded-full px-2.5 text-[12px] font-medium whitespace-nowrap", CHIP_TONE[tone], className)}>
      {children}
    </span>
  );
}

/** A count in a pill, e.g. open issues on a rail icon. Pass `colour` for an agent's colour; "solid" is the interface blue used for open issues. */
export function CountBadge({ count, colour, tone = "neutral", className, label }: { count: number; colour?: string; tone?: Tone | "ink" | "solid"; className?: string; label?: string }) {
  return (
    <span
      aria-label={label}
      className={cn(
        "inline-flex h-[18px] min-w-[18px] shrink-0 items-center justify-center rounded-full px-1 text-[11px] leading-none font-semibold tabular-nums",
        colour ? "text-white" : tone === "ink" ? "bg-ink text-surface" : tone === "solid" ? "bg-accent text-accent-ink" : CHIP_TONE[tone],
        className,
      )}
      style={colour ? { background: colour } : undefined}
    >
      {count > 99 ? "99+" : count}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Segmented control
// ---------------------------------------------------------------------------

export interface SegmentOption<T extends string> {
  value: T;
  label: ReactNode;
  count?: number;
}

/**
 * Choose one of a few options shown side by side, e.g. Sheets | Layers.
 *
 * Arrow keys move between the options, as in a radio group.
 */
export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
  label,
  className,
  size = "md",
}: {
  value: T;
  onChange: (value: T) => void;
  options: SegmentOption<T>[];
  /** What is being chosen, for screen readers, e.g. "Left panel". */
  label: string;
  className?: string;
  size?: "sm" | "md";
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    e.preventDefault();
    const i = options.findIndex((o) => o.value === value);
    const next = (i + (e.key === "ArrowRight" ? 1 : options.length - 1)) % options.length;
    onChange(options[next].value);
    refs.current[next]?.focus();
  };
  return (
    <div role="radiogroup" aria-label={label} onKeyDown={onKey} className={cn("flex rounded-control bg-sunken p-1", className)}>
      {options.map((o, i) => {
        const on = o.value === value;
        return (
          <button
            key={o.value}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="radio"
            aria-checked={on}
            tabIndex={on ? 0 : -1}
            onClick={() => onChange(o.value)}
            className={cn(
              "flex min-w-0 flex-1 items-center justify-center gap-1.5 rounded-[6px] px-2.5 font-medium whitespace-nowrap transition-colors duration-100",
              size === "md" ? "h-9 text-[14px]" : "h-8 text-[13px]",
              on ? "bg-surface text-ink shadow-[0_1px_2px_rgb(17_24_39/0.12)]" : "text-muted hover:text-ink",
            )}
          >
            <span className="truncate">{o.label}</span>
            {o.count != null ? <span className={cn("text-[12px] tabular-nums", on ? "text-muted" : "text-faint")}>{o.count}</span> : null}
          </button>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Switch and checkbox
// ---------------------------------------------------------------------------

/** An on/off switch on its own. Give it an `aria-label` or wrap it in a label. */
export function Switch({
  checked,
  onChange,
  disabled,
  label,
  className,
}: {
  checked: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
  /** Read by screen readers, e.g. "Include the Architecture agent". */
  label: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={(e) => {
        e.stopPropagation();
        onChange(!checked);
      }}
      className={cn(
        "relative inline-flex h-[18px] w-8 shrink-0 items-center rounded-full transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-45",
        checked ? "bg-accent" : "bg-rule-strong",
        className,
      )}
    >
      <span className={cn("absolute size-3.5 rounded-full bg-white shadow-[0_1px_2px_rgb(0_0_0/0.25)] transition-transform duration-150", checked ? "translate-x-4" : "translate-x-0.5")} />
    </button>
  );
}

/** A row with a label on the left and a switch on the right; the whole row is clickable. */
export function Toggle({
  checked,
  onChange,
  label,
  hint,
  disabled,
  leading,
}: {
  checked: boolean;
  onChange: (on: boolean) => void;
  label: ReactNode;
  /** Small text at the right, before the switch, e.g. a count. */
  hint?: ReactNode;
  disabled?: boolean;
  /** Something before the label, e.g. a colour dot. */
  leading?: ReactNode;
}) {
  return (
    <label className={cn("flex min-h-11 cursor-pointer items-center gap-3 rounded-control px-2.5 text-[15px] hover:bg-surface-2", disabled && "cursor-not-allowed opacity-50")}>
      {leading}
      <span className="min-w-0 flex-1 truncate text-ink">{label}</span>
      {hint ? <span className="shrink-0 text-[12px] text-faint tabular-nums">{hint}</span> : null}
      <input type="checkbox" className="peer sr-only" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span
        aria-hidden
        className={cn(
          "relative inline-flex h-[18px] w-8 shrink-0 items-center rounded-full transition-colors duration-150 peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-[var(--focus)]",
          checked ? "bg-accent" : "bg-rule-strong",
        )}
      >
        <span className={cn("absolute size-3.5 rounded-full bg-white shadow-[0_1px_2px_rgb(0_0_0/0.25)] transition-transform duration-150", checked ? "translate-x-4" : "translate-x-0.5")} />
      </span>
    </label>
  );
}

export function Checkbox({ checked, onChange, label, disabled }: { checked: boolean; onChange: (on: boolean) => void; label: ReactNode; disabled?: boolean }) {
  return (
    <label className={cn("flex cursor-pointer items-start gap-2.5 text-[13px] leading-snug", disabled && "cursor-not-allowed opacity-50")}>
      <span className="relative mt-px flex size-4 shrink-0 items-center justify-center">
        <input type="checkbox" className="peer absolute inset-0 cursor-pointer appearance-none rounded-[5px] border border-rule-strong bg-surface checked:border-accent checked:bg-accent disabled:cursor-not-allowed" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
        <Icon.Check size={11} className="pointer-events-none relative text-surface opacity-0 peer-checked:opacity-100" strokeWidth={2.2} />
      </span>
      <span className="min-w-0 text-muted">{label}</span>
    </label>
  );
}

// ---------------------------------------------------------------------------
// Text fields
// ---------------------------------------------------------------------------

const FIELD =
  "w-full rounded-control border border-rule-strong bg-surface px-3 text-[15px] text-ink placeholder:text-faint transition-colors hover:border-faint focus:border-accent focus:outline-none focus:ring-3 focus:ring-accent/15 focus-visible:outline-none disabled:opacity-60";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(function Input({ className, ...rest }, ref) {
  return <input ref={ref} className={cn(FIELD, "h-10", className)} {...rest} />;
});

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(function Textarea({ className, ...rest }, ref) {
  return <textarea ref={ref} className={cn(FIELD, "py-2 leading-snug", className)} {...rest} />;
});

export function Select({ className, children, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <span className="relative block">
      <select className={cn(FIELD, "h-10 appearance-none pr-9", className)} {...rest}>
        {children}
      </select>
      <Icon.ChevronDown size={16} className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-muted" />
    </span>
  );
}

export function Label({ children, htmlFor, className }: { children: ReactNode; htmlFor?: string; className?: string }) {
  return (
    <label htmlFor={htmlFor} className={cn("mb-1.5 block text-[14px] font-medium text-ink", className)}>
      {children}
    </label>
  );
}

// ---------------------------------------------------------------------------
// Progress, spinner, empty and error states
// ---------------------------------------------------------------------------

/** A slim progress bar. Pass `colour` to draw it in an agent's colour. */
export function ProgressBar({ value, max, colour, className, label }: { value: number; max: number; colour?: string; className?: string; label?: string }) {
  const pct = max > 0 ? Math.min(100, Math.round((value / max) * 100)) : 0;
  return (
    <div role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={max} aria-valuenow={value} className={cn("h-1 w-full overflow-hidden rounded-full bg-sunken", className)}>
      <div className="h-full rounded-full transition-[width] duration-300" style={{ width: `${pct}%`, background: colour ?? "var(--accent)" }} />
    </div>
  );
}

export function Spinner({ className }: { className?: string }) {
  return <span aria-hidden className={cn("drc-spin inline-block size-3.5 shrink-0 rounded-full border-[1.5px] border-current border-r-transparent", className)} />;
}

/**
 * Class names for titles (page, panel and card titles, big numbers): Inter
 * semibold, tracked in a little. Never for body text.
 */
export const DISPLAY = "font-semibold tracking-[-0.01em]";

/**
 * Class names for a section label inside a card or panel, as in the
 * references: "SUMMARY", "RECOMMENDED ACTIONS", "LESSONS LEARNED".
 */
export const LABEL = "label-caps";

/** A quiet message for an empty list. Say what to do next; pass a button as `action` when one click does it. */
export function EmptyState({ icon, title, children, action, className }: { icon?: ReactNode; title?: ReactNode; children?: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <div className={cn("flex flex-col items-center px-6 py-12 text-center", className)}>
      {icon ? <div className="mb-4 flex size-12 items-center justify-center rounded-full bg-sunken text-muted">{icon}</div> : null}
      {title ? <p className={cn(DISPLAY, "text-[18px] leading-6 text-ink")}>{title}</p> : null}
      {children ? <p className={cn("max-w-[40ch] text-[15px] leading-relaxed text-muted", title ? "mt-2" : null)}>{children}</p> : null}
      {action ? <div className="mt-5">{action}</div> : null}
    </div>
  );
}

/** A loading line for a panel. */
export function LoadingLine({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("flex items-center justify-center gap-2 px-4 py-12 text-[14px] text-muted", className)}>
      <Spinner /> {children}
    </div>
  );
}

/** An inline error message with the reason. Renders nothing when there is none. */
export function ErrorText({ children, className }: { children: ReactNode; className?: string }) {
  if (!children) return null;
  return (
    <p role="alert" className={cn("flex gap-2 rounded-control bg-danger-soft px-3 py-2.5 text-[14px] leading-snug text-danger", className)}>
      <Icon.Warning size={16} className="mt-px shrink-0" />
      <span className="min-w-0">{children}</span>
    </p>
  );
}

/**
 * The header of a right-panel view, as in the references: a 22 px title, an
 * optional count ("13 items") and a muted line under it, actions on the right.
 */
export function PanelHeader({
  title,
  count,
  description,
  leading,
  children,
  className,
}: {
  title: ReactNode;
  count?: ReactNode;
  description?: ReactNode;
  /** Something before the title, e.g. the button that folds the panel away. */
  leading?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("shrink-0 border-b border-rule px-5 pt-4 pb-4", className)}>
      <div className="flex min-h-9 items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2">
          {leading}
          <h2 className={cn(DISPLAY, "min-w-0 truncate text-[22px] leading-7 text-ink")}>{title}</h2>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {count != null ? <span className="text-[14px] text-muted tabular-nums">{count}</span> : null}
          {children}
        </div>
      </div>
      {description ? <p className="mt-1 text-[15px] leading-snug text-muted">{description}</p> : null}
    </div>
  );
}

/** A section label inside a panel (uppercase, as in the references), with optional actions on the right. */
export function SectionTitle({ children, actions, className }: { children: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <div className={cn("flex min-h-8 items-center justify-between gap-2", className)}>
      <h3 className={cn(LABEL, "min-w-0 truncate")}>{children}</h3>
      {actions ? <div className="flex shrink-0 items-center gap-1">{actions}</div> : null}
    </div>
  );
}
