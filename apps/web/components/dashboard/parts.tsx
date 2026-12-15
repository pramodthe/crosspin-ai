"use client";
/**
 * Small building blocks of the dashboard and knowledge pages: the panel (a
 * white card, or a plain section on the page background), a panel that can
 * show its chart as a table, the time-range control, empty and loading
 * states, and the error panel.
 *
 * Type follows docs/ui-redesign-v3.md section 1: card titles 18 px, body 15
 * to 16 px, secondary 14 px.
 */
import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { Icon } from "@/components/ui/icons";
import { IconButton } from "@/components/ui/overlays";
import { Button, cn, DISPLAY, SegmentedControl } from "@/components/ui/primitives";
import { errorMessage } from "@/components/panels/upload-flow";
import { RANGES, type RangeDays } from "./derive";

/**
 * A panel of a page: a 20 px display title, an optional muted line under it
 * and actions on the right, then the content.
 *
 * Args:
 *     variant: "card" is a flat white card with a rule border, for charts and
 *         tables; "plain" sits on the page background with no frame, for lists
 *         beside the charts, so the page is not a wall of identical boxes.
 */
export function Card({
  title,
  subtitle,
  actions,
  children,
  className,
  bodyClassName,
  id,
  variant = "card",
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
  id?: string;
  variant?: "card" | "plain";
}) {
  const plain = variant === "plain";
  return (
    <section id={id} aria-labelledby={id ? `${id}-title` : undefined} className={cn("flex min-w-0 flex-col", plain ? null : "rounded-card border border-rule bg-surface", className)}>
      <header className={cn("flex items-start justify-between gap-3", plain ? "pb-3" : "px-5 pt-5 pb-4 sm:px-6")}>
        <div className="min-w-0">
          <h2 id={id ? `${id}-title` : undefined} className={cn(DISPLAY, "text-[18px] leading-[26px] text-ink")}>
            {title}
          </h2>
          {subtitle ? <p className="mt-1 text-[15px] leading-snug text-muted">{subtitle}</p> : null}
        </div>
        {actions ? <div className="flex shrink-0 items-center gap-2 pt-0.5">{actions}</div> : null}
      </header>
      <div className={cn("min-w-0 flex-1", plain ? null : "px-5 pb-5 sm:px-6", bodyClassName)}>{children}</div>
    </section>
  );
}

/**
 * A card holding a chart, with a button that swaps the chart for the same
 * numbers as a table, so no value is reachable only by hovering.
 */
export function ChartCard({ title, subtitle, legend, table, children, className }: { title: ReactNode; subtitle?: ReactNode; legend?: ReactNode; table: ReactNode; children: ReactNode; className?: string }) {
  const [asTable, setAsTable] = useState(false);
  return (
    <Card
      title={title}
      subtitle={subtitle}
      className={className}
      actions={
        <>
          {!asTable ? legend : null}
          <IconButton label={asTable ? "Show the chart" : "Show as a table"} size={32} active={asTable} aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}>
            <Icon.Table size={16} />
          </IconButton>
        </>
      }
    >
      {asTable ? table : children}
    </Card>
  );
}

/** One entry of a chart legend: a swatch and its name. The name is in text colour; the swatch carries the series colour. */
export function LegendKey({ colour, children, className }: { colour: string; children: ReactNode; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-[13px] whitespace-nowrap text-muted", className)}>
      <span aria-hidden className="size-2.5 rounded-[3px]" style={{ background: colour }} />
      {children}
    </span>
  );
}

/** Choose how far back the dashboard looks: 7, 30 or 90 days. */
export function TimeRange({ value, onChange }: { value: RangeDays; onChange: (days: RangeDays) => void }) {
  return (
    <SegmentedControl
      label="Time range"
      className="w-[252px] shrink-0"
      value={String(value)}
      onChange={(v) => onChange(Number(v) as RangeDays)}
      options={RANGES.map((d) => ({ value: String(d), label: `${d} days` }))}
    />
  );
}

/** A grey block standing in for content that is loading. */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden className={cn("drc-pulse rounded-[6px] bg-sunken", className)} />;
}

/** A card-shaped placeholder: a title line and a block the height of what will load. */
export function SkeletonCard({ className, bodyClassName }: { className?: string; bodyClassName?: string }) {
  return (
    <div aria-hidden className={cn("rounded-card border border-rule bg-surface px-5 pt-5 pb-5 sm:px-6", className)}>
      <Skeleton className="h-5 w-40" />
      <Skeleton className="mt-2 h-3.5 w-60 max-w-full" />
      <Skeleton className={cn("mt-5 h-40 w-full", bodyClassName)} />
    </div>
  );
}

/**
 * What went wrong and what to do about it, in place of content that failed to load.
 *
 * Args:
 *     what: The thing that failed, e.g. "The dashboard". Starts the sentence.
 *     error: The thrown value; its message is shown.
 *     onRetry: Runs when the person presses Try again.
 */
export function ErrorPanel({ what, error, onRetry, className }: { what: string; error: unknown; onRetry?: () => void; className?: string }) {
  return (
    <div role="alert" className={cn("flex flex-col items-start gap-3 rounded-card border border-rule bg-surface px-5 py-5 sm:flex-row sm:items-center sm:px-6", className)}>
      <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-danger-soft text-danger">
        <Icon.Warning />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-[17px] font-semibold text-ink">{what} could not be loaded</p>
        <p className="mt-0.5 text-[15px] leading-snug text-muted">{errorMessage(error)}. Check that the API is running, then try again.</p>
      </div>
      {onRetry ? (
        <Button size="md" onClick={onRetry}>
          <Icon.Retry size={14} />
          Try again
        </Button>
      ) : null}
    </div>
  );
}

/**
 * What a panel will show once there is something to show, and the one action
 * that makes it appear. Sits inside a panel in place of its content.
 *
 * Args:
 *     title: What is missing, e.g. "No reviews yet".
 *     children: What will appear and how, in one or two sentences.
 *     action: The button or link that makes it appear, e.g. "Open the canvas".
 *     size: "md" fills a chart's space (at least 220 px tall); "sm" is a short block for a list.
 */
export function EmptyPanel({ title, children, action, size = "sm", className }: { title: ReactNode; children: ReactNode; action?: ReactNode; size?: "sm" | "md"; className?: string }) {
  return (
    <div className={cn("flex flex-col items-start justify-center rounded-card bg-surface-2 px-6", size === "md" ? "min-h-[220px] py-8" : "py-6", className)}>
      <p className="text-[17px] leading-6 font-semibold text-ink">{title}</p>
      <p className="mt-1.5 max-w-[56ch] text-[15px] leading-relaxed text-muted">{children}</p>
      {action ? <div className="mt-4 flex flex-wrap items-center gap-2">{action}</div> : null}
    </div>
  );
}

/** A quiet line inside a panel when there is nothing to show yet; it says what will fill it. */
export function EmptyLine({ children, className }: { children: ReactNode; className?: string }) {
  return <p className={cn("rounded-control bg-surface-2 px-4 py-3.5 text-[15px] leading-relaxed text-muted", className)}>{children}</p>;
}

/** Follow an element's width in pixels (0 until it is measured), so a chart can size its marks to the space it has. */
export function useWidth(ref: RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    setWidth(el.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => setWidth(Math.round(entries[0].contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return width;
}

/** A hook form of `useWidth` that also makes the ref. */
export function useMeasuredWidth<T extends HTMLElement>(): [RefObject<T | null>, number] {
  const ref = useRef<T | null>(null);
  return [ref, useWidth(ref)];
}
