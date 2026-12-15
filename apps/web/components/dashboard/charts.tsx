"use client";
/**
 * The dashboard's two charts, drawn as plain SVG and HTML (no chart library).
 *
 * `IssuesOverTime`: issues raised and resolved per day (per week on the
 * 90-day range) as thin paired columns, with the busiest day labelled in
 * place. `SplitTable`: one row per agent or per sheet, a bar split into open,
 * resolved and dismissed beside the three figures, so the bar never has to be
 * read on its own.
 *
 * Colour: "raised" is the neutral slate and
 * "resolved" the status green (checked for colour-blind separation and
 * contrast in both themes); an agent's row uses the agent's own colour; a
 * sheet's row is slate. Open is the solid colour, resolved a light tint of it
 * and dismissed a grey hatch, so the three parts differ by lightness and
 * texture, not by hue alone. Text never wears a series colour. Every value is
 * also in the card's table view.
 */
import { useMemo, useState, type KeyboardEvent, type ReactNode } from "react";
import type { Dashboard } from "@/lib/api/types";
import { Tooltip } from "@/components/ui/overlays";
import { cn } from "@/components/ui/primitives";
import { bucketLabel, bucketSeries, dayLabel, fillDays, formatCount, labelIndexes, niceTicks, plural, splitTotal, splitWidths, type Split } from "./derive";
import { ChartCard, EmptyPanel, LegendKey, useMeasuredWidth } from "./parts";

/** Series colours as CSS variables, with their own steps for the dark surface. */
export const SERIES_VARS =
  "[--series-raised:#3d4452] [--series-resolved:#12855a] [--series-neutral:#5d6575] dark:[--series-raised:#b4bcc8] dark:[--series-resolved:#2fa372] dark:[--series-neutral:#a3abb8]";
const RAISED = "var(--series-raised)";
const RESOLVED = "var(--series-resolved)";

const PLOT_H = 220;
const TOP = 44; // room for the two-line label over the busiest column
const AXIS_H = 28; // the date labels under the plot
const LEFT = 34; // the count labels beside it
const RIGHT = 8;
const TIP_W = 156;

/** A column: square at the baseline, rounded at the top (the data end). */
function columnPath(x: number, baseline: number, width: number, height: number): string {
  const r = Math.min(4, width / 2, height);
  const top = baseline - height;
  return `M${x} ${baseline}V${top + r}Q${x} ${top} ${x + r} ${top}H${x + width - r}Q${x + width} ${top} ${x + width} ${top + r}V${baseline}Z`;
}

export function IssuesOverTime({ dashboard, className, emptyAction }: { dashboard: Dashboard; className?: string; emptyAction?: ReactNode }) {
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const [active, setActive] = useState<number | null>(null);

  const buckets = useMemo(() => bucketSeries(fillDays(dashboard.issues_over_time, dashboard.days, dashboard.generated_at)), [dashboard.issues_over_time, dashboard.days, dashboard.generated_at]);
  const weekly = buckets.length > 0 && buckets[0].start !== buckets[0].end;
  const raised = buckets.reduce((n, b) => n + b.raised, 0);
  const resolved = buckets.reduce((n, b) => n + b.resolved, 0);
  const peak = Math.max(0, ...buckets.map((b) => Math.max(b.raised, b.resolved)));
  const ticks = niceTicks(peak);
  const top = ticks[ticks.length - 1];
  const empty = raised + resolved === 0;

  const plotW = Math.max(0, width - LEFT - RIGHT);
  const band = buckets.length ? plotW / buckets.length : 0;
  const barW = Math.max(2, Math.min(18, Math.floor((band - Math.min(12, band * 0.3) - 2) / 2)));
  const baseline = TOP + PLOT_H;
  const y = (v: number) => (v <= 0 ? 0 : Math.max(2, (v / top) * PLOT_H));
  const labels = labelIndexes(buckets.length, Math.max(2, Math.floor(plotW / (weekly ? 72 : 60))));
  // Label one pair only: the busiest one (the newest when several tie).
  const peakIndex = buckets.reduce((best, b, i) => (b.raised + b.resolved > 0 && b.raised + b.resolved >= (best < 0 ? 0 : buckets[best].raised + buckets[best].resolved) ? i : best), -1);

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!buckets.length) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      const from = active ?? buckets.length - 1;
      setActive(Math.max(0, Math.min(buckets.length - 1, from + (e.key === "ArrowRight" ? 1 : -1))));
    } else if (e.key === "Escape") setActive(null);
  };

  const period = `the last ${dashboard.days} days`;
  const current = active != null ? buckets[active] : null;
  const tipX = active != null ? LEFT + band * (active + 0.5) : 0;
  const total = TOP + PLOT_H + AXIS_H;

  return (
    <ChartCard
      className={className}
      title="Issues over time"
      subtitle={empty ? `Nothing raised or resolved in ${period}` : `${plural(raised, "issue")} raised and ${formatCount(resolved)} resolved in ${period}${weekly ? ", by week" : ", by day"}`}
      legend={
        empty ? null : (
          <span className={cn("mr-1 hidden items-center gap-4 sm:flex", SERIES_VARS)}>
            <LegendKey colour={RAISED}>Raised</LegendKey>
            <LegendKey colour={RESOLVED}>Resolved</LegendKey>
          </span>
        )
      }
      table={
        <div className="scroll-thin max-h-[292px] overflow-y-auto">
          <table className="w-full text-left text-[14px] tabular-nums">
            <thead className="sticky top-0 bg-surface text-[13px] text-muted">
              <tr>
                <th scope="col" className="py-2 pr-3 font-medium">
                  {weekly ? "Week" : "Day"}
                </th>
                <th scope="col" className="w-24 py-2 text-right font-medium">
                  Raised
                </th>
                <th scope="col" className="w-24 py-2 text-right font-medium">
                  Resolved
                </th>
              </tr>
            </thead>
            <tbody>
              {buckets
                .slice()
                .reverse()
                .map((b) => (
                  <tr key={b.start} className="border-t border-rule">
                    <td className="py-2 pr-3 text-ink">{bucketLabel(b)}</td>
                    <td className={cn("py-2 text-right", b.raised ? "text-ink" : "text-faint")}>{b.raised}</td>
                    <td className={cn("py-2 text-right", b.resolved ? "text-ink" : "text-faint")}>{b.resolved}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      }
    >
      <div ref={ref}>
      {empty ? (
        <EmptyPanel size="md" title={dashboard.totals.reviews ? `Nothing new in ${period}` : "No reviews yet"} action={emptyAction}>
          {dashboard.totals.reviews
            ? "Each day an issue is raised or resolved gets a pair of columns here. Choose a longer time range above to see older reviews."
            : "Run a review on the canvas. Each day issues are raised or resolved gets a pair of columns here, so you can see the set getting cleaner."}
        </EmptyPanel>
      ) : (
        <>
          <div
            role="group"
            tabIndex={0}
            aria-label={`Issues raised and resolved per ${weekly ? "week" : "day"} in ${period}: ${raised} raised, ${resolved} resolved. Use the left and right arrow keys to read each ${weekly ? "week" : "day"}.`}
            onKeyDown={onKey}
            onBlur={() => setActive(null)}
            onPointerLeave={() => setActive(null)}
            className={cn("relative rounded-control outline-offset-4", SERIES_VARS)}
            style={{ height: total }}
          >
            {width > 0 ? (
              <svg width={width} height={total} className="block" aria-hidden="true">
                {ticks.map((t) => {
                  const ty = baseline - (t / top) * PLOT_H;
                  return (
                    <g key={t}>
                      <line x1={LEFT} x2={width - RIGHT} y1={ty} y2={ty} stroke={t === 0 ? "var(--rule-strong)" : "var(--rule)"} strokeWidth={1} shapeRendering="crispEdges" strokeDasharray={t === 0 ? undefined : "2 3"} />
                      <text x={LEFT - 10} y={ty + 4} textAnchor="end" fontSize={12} fill="var(--faint)">
                        {formatCount(t)}
                      </text>
                    </g>
                  );
                })}

                {active != null ? <rect x={LEFT + band * active} y={TOP - 8} width={band} height={PLOT_H + 8} fill="var(--sunken)" rx={4} /> : null}

                {buckets.map((b, i) => {
                  const cx = LEFT + band * (i + 0.5);
                  const dim = active != null && active !== i;
                  return (
                    <g key={b.start} opacity={dim ? 0.4 : 1}>
                      {b.raised > 0 ? <path d={columnPath(cx - barW - 1, baseline, barW, y(b.raised))} fill={RAISED} /> : null}
                      {b.resolved > 0 ? <path d={columnPath(cx + 1, baseline, barW, y(b.resolved))} fill={RESOLVED} /> : null}
                    </g>
                  );
                })}

                {/* The busiest pair, labelled in place: what was raised, then what was resolved. */}
                {peakIndex >= 0 && active == null
                  ? (() => {
                      const b = buckets[peakIndex];
                      const cx = LEFT + band * (peakIndex + 0.5);
                      const lines = [`${formatCount(b.raised)} raised`, b.resolved ? `${formatCount(b.resolved)} resolved` : null].filter(Boolean) as string[];
                      const textW = Math.max(...lines.map((l) => l.length)) * 6.6;
                      // Centred over the pair, kept inside the plot.
                      const x = Math.min(width - RIGHT - textW / 2, Math.max(LEFT + textW / 2, cx));
                      const yTop = baseline - y(Math.max(b.raised, b.resolved)) - 8 - (lines.length - 1) * 16;
                      return (
                        <g>
                          {lines.map((l, k) => (
                            <text key={l} x={x} y={yTop + k * 16} textAnchor="middle" fontSize={13} fontWeight={k === 0 ? 600 : 500} fill={k === 0 ? "var(--ink)" : "var(--muted)"} stroke="var(--surface)" strokeWidth={4} strokeLinejoin="round" paintOrder="stroke">
                              {l}
                            </text>
                          ))}
                        </g>
                      );
                    })()
                  : null}

                {labels.map((i) => {
                  const cx = LEFT + band * (i + 0.5);
                  const text = dayLabel(weekly ? buckets[i].start : buckets[i].end);
                  const half = text.length * 3.4;
                  return (
                    <text key={i} x={Math.min(width - RIGHT - half, Math.max(LEFT + half, cx))} y={baseline + 19} textAnchor="middle" fontSize={12} fill="var(--faint)">
                      {text}
                    </text>
                  );
                })}

                {/* One hit area per column pair, as tall as the plot: the pointer only has to be over the right day. */}
                {buckets.map((b, i) => (
                  <rect key={b.start} x={LEFT + band * i} y={0} width={band} height={total} fill="transparent" onPointerEnter={() => setActive(i)} onPointerDown={() => setActive(i)} />
                ))}
              </svg>
            ) : null}

            {current ? (
              <div
                role="status"
                className="pointer-events-none absolute z-10 rounded-control border border-rule bg-surface px-3 py-2.5 shadow-float"
                // Beside the hovered columns, not over them: to the right while there is room, else to the left.
                style={{ left: tipX + band / 2 + 6 + TIP_W <= width ? tipX + band / 2 + 6 : Math.max(0, tipX - band / 2 - 6 - TIP_W), top: TOP - 8, width: TIP_W }}
              >
                <p className="text-[12px] text-muted">{weekly ? `Week of ${bucketLabel(current)}` : bucketLabel(current)}</p>
                <TipRow colour={RAISED} label="Raised" value={current.raised} />
                <TipRow colour={RESOLVED} label="Resolved" value={current.resolved} />
              </div>
            ) : null}
          </div>
          <div className={cn("mt-2 flex items-center gap-4 sm:hidden", SERIES_VARS)}>
            <LegendKey colour={RAISED}>Raised</LegendKey>
            <LegendKey colour={RESOLVED}>Resolved</LegendKey>
          </div>
        </>
      )}
      </div>
    </ChartCard>
  );
}

/** One line of the chart tooltip: a short stroke in the series colour, the name, then the value in ink. */
function TipRow({ colour, label, value }: { colour: string; label: string; value: number }) {
  return (
    <p className="mt-1.5 flex items-center gap-2 text-[13px] leading-4">
      <span aria-hidden className="h-1 w-3 shrink-0 rounded-full" style={{ background: colour }} />
      <span className="flex-1 text-muted">{label}</span>
      <span className="font-semibold text-ink tabular-nums">{formatCount(value)}</span>
    </p>
  );
}

// ---------------------------------------------------------------------------
// Split rows: issues by agent, issues by sheet
// ---------------------------------------------------------------------------

export interface SplitRow extends Split {
  key: string;
  /** What the row is, in words, for the bar's tooltip and accessible name, e.g. "Architecture agent". */
  name: string;
  /** The row's label cell: an avatar and a name, or a sheet number. */
  label: ReactNode;
  /** The bar's colour: an agent's colour for an agent row. Leave out for the neutral slate. */
  colour?: string;
}

const NEUTRAL = "var(--series-neutral)";
/** Dismissed issues: a grey hatch, the same for every row, so it never reads as a lighter open part. */
const HATCH = "repeating-linear-gradient(135deg, var(--rule-strong) 0 2px, transparent 2px 4.5px)";

/** How a bar's three parts are drawn, from one colour: solid, a light tint of it, and the grey hatch. */
function partColours(colour: string): [string, string, string] {
  return [colour, `color-mix(in srgb, ${colour} 32%, var(--surface))`, HATCH];
}

function SplitBar({ row, largest }: { row: SplitRow; largest: number }) {
  const w = splitWidths(row, largest);
  const [open, resolved, dismissed] = partColours(row.colour ?? NEUTRAL);
  const parts = [
    { key: "open", width: w.open, colour: open },
    { key: "resolved", width: w.resolved, colour: resolved },
    { key: "dismissed", width: w.dismissed, colour: dismissed },
  ].filter((p) => p.width > 0);
  const summary = `${row.name}: ${row.open} open, ${row.resolved} resolved, ${row.dismissed} dismissed`;
  return (
    <Tooltip label={summary}>
      <div role="img" aria-label={summary} tabIndex={0} className="flex h-5 min-w-0 flex-1 items-center rounded-[4px]">
        {/* The gaps between parts are the card showing through: no outlines needed. */}
        <div className="flex h-2.5 w-full gap-0.5">
          {parts.map((p, i) => (
            <span key={p.key} className={cn("h-full min-w-[3px]", i === 0 && "rounded-l-full", i === parts.length - 1 && "rounded-r-full")} style={{ width: `${p.width}%`, background: p.colour }} />
          ))}
        </div>
      </div>
    </Tooltip>
  );
}

/**
 * Rows of open, resolved and dismissed issues with a split bar each.
 *
 * Args:
 *     rows: One per agent or sheet, in display order.
 *     heading: The first column's heading, e.g. "Agent".
 *     swatch: The colour the column-heading swatches use to show how the bar
 *         is split. Leave out for the neutral slate; pass ink for agent rows,
 *         where each bar has its own colour.
 *     layout: "columns" puts the three figures in columns beside each bar;
 *         "stacked" (for a narrow column) puts the total beside the name and
 *         the three figures in words under the bar.
 */
export function SplitTable({ rows, heading, swatch = NEUTRAL, layout = "columns" }: { rows: SplitRow[]; heading: string; swatch?: string; layout?: "columns" | "stacked" }) {
  const largest = Math.max(0, ...rows.map(splitTotal));
  const [open, resolved, dismissed] = partColours(swatch);
  const head = (label: string, colour: string) => (
    <span role="columnheader" className="flex w-14 shrink-0 items-center justify-end gap-1.5 sm:w-[80px]">
      <span aria-hidden className="size-2.5 shrink-0 rounded-[2px]" style={{ background: colour }} />
      {label}
    </span>
  );
  if (layout === "stacked") {
    return (
      <div className={cn("text-[14px]", SERIES_VARS)}>
        <ul aria-label="How the bars are split" className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-rule pb-2.5">
          <li>
            <LegendKey colour={open}>Open</LegendKey>
          </li>
          <li>
            <LegendKey colour={resolved}>Resolved</LegendKey>
          </li>
          <li>
            <LegendKey colour={dismissed}>Dismissed</LegendKey>
          </li>
        </ul>
        <ul aria-label={`Issues by ${heading.toLowerCase()}`}>
          {rows.map((row) => {
            const parts = [row.resolved ? `${formatCount(row.resolved)} resolved` : null, row.dismissed ? `${formatCount(row.dismissed)} dismissed` : null].filter(Boolean);
            return (
              <li key={row.key} className="border-b border-rule py-3 last:border-b-0 last:pb-0">
                <div className="flex items-center justify-between gap-3">
                  <div className="min-w-0 flex-1">{row.label}</div>
                  <span className="shrink-0 text-[16px] font-semibold text-ink tabular-nums">{formatCount(splitTotal(row))}</span>
                </div>
                <div className="mt-1.5">
                  <SplitBar row={row} largest={largest} />
                </div>
                <p className="mt-1 text-[13px] text-muted tabular-nums">
                  <span className={row.open ? "font-medium text-ink" : undefined}>{formatCount(row.open)} open</span>
                  {parts.length ? `, ${parts.join(", ")}` : ""}
                </p>
              </li>
            );
          })}
        </ul>
      </div>
    );
  }
  return (
    <div role="table" aria-label={`Issues by ${heading.toLowerCase()}`} className={cn("text-[14px]", SERIES_VARS)}>
      <div role="row" className="flex items-center gap-2 border-b border-rule pb-2 text-[12px] font-medium text-muted sm:gap-3">
        <span role="columnheader" className="min-w-0 flex-1">
          {heading}
        </span>
        {head("Open", open)}
        {head("Resolved", resolved)}
        {head("Dismissed", dismissed)}
      </div>
      {rows.map((row) => (
        <div key={row.key} role="row" className="flex items-center gap-2 border-b border-rule py-2.5 last:border-b-0 sm:gap-3">
          {/* Label above its bar: the name is never cut short in a narrow card. */}
          <div role="cell" className="flex min-w-0 flex-1 flex-col gap-1.5">
            <div className="min-w-0">{row.label}</div>
            <SplitBar row={row} largest={largest} />
          </div>
          <Figure value={row.open} strong />
          <Figure value={row.resolved} />
          <Figure value={row.dismissed} />
        </div>
      ))}
    </div>
  );
}

function Figure({ value, strong = false }: { value: number; strong?: boolean }) {
  return (
    <span role="cell" className={cn("w-14 shrink-0 text-right text-[14px] tabular-nums sm:w-[80px]", value === 0 ? "text-faint" : strong ? "font-semibold text-ink" : "text-ink")}>
      {formatCount(value)}
    </span>
  );
}
