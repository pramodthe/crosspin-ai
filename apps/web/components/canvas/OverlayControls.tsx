"use client";
/** The overlay card (top right of the canvas): opacity per sheet with its tint, how well the two line up, and re-align. */
import type { SheetRevisionOut } from "@/lib/api/types";
import type { OverlayState } from "@/lib/store/canvas-store";
import { CloseIcon } from "./CanvasIcons";
import { revisionLabel } from "./scene-items";
import { Tip } from "./ui";

export interface OverlayControlsProps {
  overlay: OverlayState;
  baseRev: SheetRevisionOut | null;
  otherRev: SheetRevisionOut | null;
  onOpacity: (index: 0 | 1, value: number) => void;
  onRealign: () => void;
  onClose: () => void;
}

const METHOD: Record<OverlayState["alignment"]["method"], string> = {
  grid: "Lined up on grid intersections",
  manual: "Lined up on the points you picked",
  sheet_position: "Lined up by position on the sheet",
};

export default function OverlayControls({ overlay, baseRev, otherRev, onOpacity, onRealign, onClose }: OverlayControlsProps) {
  const a = overlay.alignment;
  const rows: { index: 0 | 1; rev: SheetRevisionOut | null }[] = [
    { index: 0, rev: baseRev },
    { index: 1, rev: otherRev },
  ];
  const scaleOff = Math.abs(a.scale_factor - 1) > 0.02;
  return (
    <section aria-label="Overlay" className="pointer-events-auto w-[288px] max-w-full rounded-float bg-surface p-4 text-[12.5px] text-ink shadow-float dark:ring-1 dark:ring-rule">
      <div className="flex items-center justify-between">
        <h2 className="text-[15px] font-semibold leading-tight">Overlay</h2>
        <Tip label="Close the overlay" side="bottom" align="end">
          <button type="button" onClick={onClose} aria-label="Close the overlay" className="-mr-1.5 -mt-1 flex size-8 items-center justify-center rounded-full text-muted transition-colors hover:bg-sunken hover:text-ink">
            <CloseIcon />
          </button>
        </Tip>
      </div>

      <div className="mt-3 space-y-2.5">
        {rows.map(({ index, rev }) => {
          const name = revisionLabel(rev) || (index === 0 ? "Base sheet" : "Sheet on top");
          const value = Math.round(overlay.opacity[index] * 100);
          return (
            <label key={index} className="flex items-center gap-2.5">
              <span className="size-2.5 shrink-0 rounded-full" style={{ background: overlay.tints[index] }} aria-hidden="true" />
              <span className="w-[84px] shrink-0 truncate font-medium" title={name}>
                {name}
              </span>
              <input
                type="range"
                min={0}
                max={100}
                value={value}
                onChange={(e) => onOpacity(index, Number(e.target.value) / 100)}
                className="h-1 min-w-0 flex-1 cursor-pointer"
                style={{ accentColor: overlay.tints[index] }}
                aria-label={`Opacity of ${name}`}
              />
              <span className="w-9 text-right tabular-nums text-muted">{value}%</span>
            </label>
          );
        })}
      </div>

      <div className="mt-3.5 border-t border-rule pt-3 leading-relaxed text-muted">
        {a.needs_manual_points ? (
          <p className="text-warn">Fewer than two matching grid intersections were found. Pick two matching points on each sheet to line them up.</p>
        ) : (
          <>
            <p>
              {METHOD[a.method] ?? "Lined up"}
              {a.matched_labels.length ? ` (${a.matched_labels.join(", ")})` : ""}
            </p>
            <p>
              Largest mismatch <span className="font-medium tabular-nums text-ink">{a.max_mismatch_mm === null ? "not measurable" : `${a.max_mismatch_mm.toFixed(1)} mm`}</span>
            </p>
            {scaleOff ? <p className="text-warn">Scale factor {a.scale_factor.toFixed(3)}: one sheet may have the wrong scale.</p> : null}
          </>
        )}
        {a.warning ? <p className="mt-2 rounded-control bg-warn-soft px-2.5 py-1.5 text-warn">{a.warning}</p> : null}
      </div>

      <button type="button" onClick={onRealign} className="mt-3 h-8 w-full rounded-control border border-rule-strong text-[12.5px] font-medium text-ink transition-colors hover:bg-sunken">
        {a.needs_manual_points ? "Pick points to line up" : "Line up by picking points"}
      </button>
    </section>
  );
}
