"use client";
/**
 * The pieces of the log-in and sign-up pages: the page shell (a centred
 * white card in the AI gradient frame, on the glow), labelled text fields
 * with inline errors, a password field with show and hide, the form-level
 * error, and "Try the demo as a guest".
 */
import { CircleAlert, Eye, EyeOff, LoaderCircle } from "lucide-react";
import Link from "next/link";
import { forwardRef, useId, useState, type CSSProperties, type InputHTMLAttributes, type ReactNode } from "react";
import { BrandMark } from "@/components/brand/BrandMark";
import { cn } from "@/components/ui/cn";
import { marketingButton } from "./buttons";
import { useTryDemo } from "./session";

const GLOW = { "--glow-x1": "62%", "--glow-y1": "40%", "--glow-r1": "34%", "--glow-x2": "40%", "--glow-y2": "64%", "--glow-r2": "34%" } as CSSProperties;

/** The page around an auth card: the logo top left, the card centred on the glow. */
export function AuthShell({ title, subtitle, children, footer }: { title: string; subtitle: string; children: ReactNode; footer: ReactNode }) {
  return (
    <div data-theme="light" className="flex min-h-dvh flex-col overflow-x-clip bg-white text-ink [color-scheme:light]">
      <header className="mx-auto flex h-16 w-full max-w-[1200px] items-center px-4 sm:h-[72px] sm:px-8">
        <Link href="/" className="flex items-center gap-2.5 rounded-control" aria-label="Design Review Canvas, home">
          <BrandMark size={28} />
          <span className="text-[17px] font-semibold tracking-[-0.01em] text-ink">Design Review Canvas</span>
        </Link>
      </header>
      <main className="relative flex flex-1 items-start justify-center px-4 pt-6 pb-16 sm:items-center sm:pt-4">
        <div aria-hidden="true" className="ai-glow" style={GLOW} />
        <div className="relative z-[1] w-full max-w-[440px]">
          <div className="ai-border p-6 sm:p-9">
            <h1 className="text-[28px] leading-[1.15] font-bold tracking-[-0.02em] text-ink">{title}</h1>
            <p className="mt-2 text-[16px] leading-6 text-muted">{subtitle}</p>
            <div className="mt-7">{children}</div>
          </div>
          <div className="mt-6 text-center text-[15px] text-muted">{footer}</div>
        </div>
      </main>
    </div>
  );
}

const INPUT =
  "block h-12 w-full rounded-control border bg-white px-3.5 text-[16px] text-ink placeholder:text-faint transition-[border-color,box-shadow] outline-none focus-visible:outline-none focus:border-accent focus:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_22%,transparent)]";

interface FieldProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  /** The field's own error, shown under it in red; null when there is none. */
  error?: string | null;
  /** A line under the field when there is no error, e.g. "At least 10 characters." */
  hint?: string;
  /** Something on the label's row, at the right, e.g. "Forgot password?". */
  aside?: ReactNode;
}

/** A labelled text field with an inline error. */
export const TextField = forwardRef<HTMLInputElement, FieldProps>(function TextField({ label, error, hint, aside, id, className, ...rest }, ref) {
  const autoId = useId();
  const fieldId = id ?? autoId;
  const noteId = `${fieldId}-note`;
  return (
    <div className={className}>
      <div className="flex items-baseline justify-between gap-3">
        <label htmlFor={fieldId} className="text-[15px] font-medium text-ink">
          {label}
        </label>
        {aside}
      </div>
      <input
        ref={ref}
        id={fieldId}
        aria-invalid={error ? true : undefined}
        aria-describedby={error || hint ? noteId : undefined}
        className={cn(INPUT, "mt-2", error ? "border-danger" : "border-rule-strong")}
        {...rest}
      />
      <FieldNote id={noteId} error={error} hint={hint} />
    </div>
  );
});

function FieldNote({ id, error, hint }: { id: string; error?: string | null; hint?: string }) {
  if (error)
    return (
      <p id={id} className="mt-2 flex items-start gap-1.5 text-[14px] leading-5 text-danger">
        <CircleAlert size={16} strokeWidth={2} className="mt-0.5 shrink-0" aria-hidden="true" />
        {error}
      </p>
    );
  if (hint)
    return (
      <p id={id} className="mt-2 text-[14px] leading-5 text-muted">
        {hint}
      </p>
    );
  return null;
}

/** A password field with a show and hide button inside it. */
export const PasswordField = forwardRef<HTMLInputElement, Omit<FieldProps, "type">>(function PasswordField({ label, error, hint, aside, id, className, ...rest }, ref) {
  const autoId = useId();
  const fieldId = id ?? autoId;
  const noteId = `${fieldId}-note`;
  const [shown, setShown] = useState(false);
  return (
    <div className={className}>
      <div className="flex items-baseline justify-between gap-3">
        <label htmlFor={fieldId} className="text-[15px] font-medium text-ink">
          {label}
        </label>
        {aside}
      </div>
      <div className="relative mt-2">
        <input
          ref={ref}
          id={fieldId}
          type={shown ? "text" : "password"}
          aria-invalid={error ? true : undefined}
          aria-describedby={error || hint ? noteId : undefined}
          className={cn(INPUT, "pr-12", error ? "border-danger" : "border-rule-strong")}
          {...rest}
        />
        <button
          type="button"
          onClick={() => setShown((s) => !s)}
          aria-label={shown ? "Hide password" : "Show password"}
          aria-pressed={shown}
          aria-controls={fieldId}
          className="absolute top-1/2 right-1.5 flex size-9 -translate-y-1/2 items-center justify-center rounded-[8px] text-muted transition-colors hover:bg-surface-2 hover:text-ink"
        >
          {shown ? <EyeOff size={20} strokeWidth={1.75} aria-hidden="true" /> : <Eye size={20} strokeWidth={1.75} aria-hidden="true" />}
        </button>
      </div>
      <FieldNote id={noteId} error={error} hint={hint} />
    </div>
  );
});

/** The form's own error (from the server), above the submit button. */
export function FormError({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <div role="alert" className="flex items-start gap-2.5 rounded-control border border-danger/25 bg-danger-soft px-3.5 py-3 text-[15px] leading-[22px] text-danger">
      <CircleAlert size={18} strokeWidth={2} className="mt-0.5 shrink-0" aria-hidden="true" />
      <div>{children}</div>
    </div>
  );
}

/** The blue submit button, with a spinner while the request runs. */
export function SubmitButton({ busy, children }: { busy: boolean; children: ReactNode }) {
  return (
    <button type="submit" disabled={busy} aria-busy={busy || undefined} className={marketingButton("primary", "lg", "w-full")}>
      {busy ? <LoaderCircle size={18} strokeWidth={2} className="drc-spin" aria-hidden="true" /> : null}
      {children}
    </button>
  );
}

/** "or", then "Try the demo as a guest", with its error under it. */
export function GuestOption() {
  const demo = useTryDemo();
  return (
    <div className="mt-6">
      <div className="flex items-center gap-3 text-[14px] text-muted" aria-hidden="true">
        <span className="h-px flex-1 bg-rule" />
        or
        <span className="h-px flex-1 bg-rule" />
      </div>
      <button type="button" onClick={demo.start} disabled={demo.pending} aria-busy={demo.pending || undefined} className={marketingButton("secondary", "lg", "mt-6 w-full")}>
        {demo.pending ? <LoaderCircle size={18} strokeWidth={2} className="drc-spin" aria-hidden="true" /> : null}
        Try the demo as a guest
      </button>
      {demo.error ? (
        <p role="alert" className="mt-3 text-center text-[14px] leading-5 text-danger">
          {demo.error}
        </p>
      ) : (
        <p className="mt-3 text-center text-[14px] leading-5 text-muted">A made-up house. Guest access lasts 7 days.</p>
      )}
    </div>
  );
}
