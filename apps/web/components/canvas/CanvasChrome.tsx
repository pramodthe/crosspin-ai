"use client";
/**
 * The canvas's floating chrome (docs/ui-redesign-v3.md section 2): the tool pill
 * (bottom centre), the zoom pill (bottom left), the read-out pill (bottom
 * right) and the sheet chip (top left). Nothing here is docked; each piece
 * is a lifted pill over the drawing.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { ProjectDetail, SheetRevisionOut } from "@/lib/api/types";
import type { ScreenView } from "@/lib/coords/screen";
import { distinctScales, viewAt } from "@/lib/coords/sheet-world";
import { useCanvasStore, type Tool } from "@/lib/store/canvas-store";
import { AreaIcon, CalibrateIcon, CheckIcon, ChevronDownIcon, FitIcon, MeasureIcon, MinusIcon, MoveIcon, OverlayIcon, PinIcon, PlusIcon, SelectIcon, SnapIcon } from "./CanvasIcons";
import { findSheet, formatScale, revisionLabel } from "./scene-items";
import { FLOAT_PILL, IconButton, PillDivider, Spinner, Tip, cx } from "./ui";

/** Screen px per page point when the sheet is shown at its printed size (100%). */
export const PAPER_PX_PER_PT = 96 / 72;

export interface ToolDef {
  tool: Tool;
  label: string;
  /** The single key that picks the tool. */
  keys: string;
  icon: ReactNode;
  /** One line on how to use it, shown while the tool is active. */
  hint: string;
}

export const TOOL_DEFS: ToolDef[] = [
  { tool: "pan", label: "Move", keys: "V", icon: <MoveIcon />, hint: "Drag to move around. Scroll or pinch to zoom." },
  { tool: "select", label: "Select", keys: "S", icon: <SelectIcon />, hint: "Click an element to select it. Shift-click adds to the selection." },
  { tool: "measure", label: "Measure", keys: "M", icon: <MeasureIcon />, hint: "Click two points to measure. Hold Alt (Option) to turn snapping off." },
  { tool: "area", label: "Area", keys: "A", icon: <AreaIcon />, hint: "Click the corners. Double-click, or click the first point, to finish." },
  { tool: "pin", label: "Pin", keys: "P", icon: <PinIcon />, hint: "Click where the pin goes." },
  { tool: "calibrate", label: "Calibrate", keys: "C", icon: <CalibrateIcon />, hint: "Click two points a known distance apart, such as the ends of a dimension." },
];

/** Return the tool a key picks, e.g. "m" -> "measure"; null for other keys. */
export function toolForKey(key: string): Tool | null {
  const k = key.toUpperCase();
  return TOOL_DEFS.find((t) => t.keys === k)?.tool ?? null;
}

export interface ToolPillProps {
  tool: Tool;
  onTool: (tool: Tool) => void;
  snapEnabled: boolean;
  onSnap: (on: boolean) => void;
  /** False when no sheet is open: every tool but Move is unavailable. */
  hasSheet: boolean;
}

/** The tool pill: Move, Select, Measure, Area, Pin, Calibrate, then the snap toggle. */
export function ToolPill({ tool, onTool, snapEnabled, onSnap, hasSheet }: ToolPillProps) {
  return (
    <div role="toolbar" aria-label="Canvas tools" className={cx(FLOAT_PILL, "gap-0.5 p-1")}>
      {TOOL_DEFS.map((t) => (
        <IconButton key={t.tool} label={t.label} keys={t.keys} active={tool === t.tool} disabled={!hasSheet && t.tool !== "pan"} onClick={() => onTool(t.tool)}>
          {t.icon}
        </IconButton>
      ))}
      <PillDivider />
      <IconButton label={snapEnabled ? "Snap to lines: on" : "Snap to lines: off"} active={snapEnabled} onClick={() => onSnap(!snapEnabled)}>
        <SnapIcon />
      </IconButton>
    </div>
  );
}

export interface ZoomPillProps {
  getView: () => ScreenView;
  /** Called with a function to run after every pan or zoom; returns how to stop. */
  subscribeView: (fn: () => void) => () => void;
  disabled: boolean;
  /** Leave out the plus and minus buttons (a narrow canvas); scrolling, pinching and the + and − keys still zoom. */
  mini?: boolean;
  /** Zoom by a factor about the canvas centre, e.g. 1.5. */
  onZoom: (factor: number) => void;
  /** Go to 100% (the sheet at its printed size). */
  onActual: () => void;
  onFit: () => void;
}

function percent(zoom: number): number {
  return Math.round((zoom / PAPER_PX_PER_PT) * 100);
}

/** The zoom pill: out, the percentage (click for 100%), in, fit. */
export function ZoomPill({ getView, subscribeView, disabled, mini, onZoom, onActual, onFit }: ZoomPillProps) {
  const [pct, setPct] = useState(() => percent(getView().zoom));
  // The number follows the view live; it only re-renders when the whole percentage changes.
  useEffect(() => {
    const update = () => setPct(percent(getView().zoom));
    update();
    return subscribeView(update);
  }, [getView, subscribeView]);

  return (
    <div role="group" aria-label="Zoom" className={cx(FLOAT_PILL, "gap-0.5 p-1")}>
      {mini ? null : (
        <IconButton label="Zoom out" keys="−" tipAlign="start" disabled={disabled} onClick={() => onZoom(1 / 1.5)}>
          <MinusIcon />
        </IconButton>
      )}
      <Tip label="Zoom to 100%" keys="⇧0" align={mini ? "start" : "center"}>
        <button
          type="button"
          aria-label={`Zoom ${pct}%. Zoom to 100%`}
          disabled={disabled}
          onClick={onActual}
          className="h-9 w-[54px] rounded-full text-center text-[12.5px] font-medium tabular-nums text-ink transition-colors hover:bg-sunken disabled:opacity-35 disabled:hover:bg-transparent"
        >
          {pct}%
        </button>
      </Tip>
      {mini ? null : (
        <IconButton label="Zoom in" keys="+" disabled={disabled} onClick={() => onZoom(1.5)}>
          <PlusIcon />
        </IconButton>
      )}
      <IconButton label="Fit sheet" keys="⇧1" disabled={disabled} onClick={onFit}>
        <FitIcon />
      </IconButton>
    </div>
  );
}

function wholeMm(mm: number): string {
  return Math.round(mm).toLocaleString("en-AU");
}

export interface ReadoutPillProps {
  displayRev: SheetRevisionOut | null;
  /** Start the Calibrate tool. */
  onCalibrate: () => void;
  /** Leave the cursor position out (very narrow canvases, where there is no room). */
  scaleOnly?: boolean;
  /** Which way the "Set scale" tooltip opens: "bottom" when the pill sits at the top of the canvas. */
  tipSide?: "top" | "bottom";
}

/** The read-out pill: the cursor's position in real millimetres, and the scale or a "Set scale" button. */
export function ReadoutPill({ displayRev, onCalibrate, scaleOnly, tipSide = "top" }: ReadoutPillProps) {
  const cursorPt = useCanvasStore((s) => s.cursorPt);
  const cursorMm = useCanvasStore((s) => s.cursorMm);
  if (!displayRev) return null;

  const scales = distinctScales(displayRev.views);
  const scaleNotSet = displayRev.scale_status === "not_set" || scales.length === 0;
  const cursorView = cursorPt ? viewAt(displayRev.views, cursorPt) : null;
  const shownScale = cursorView?.scale_denominator ?? scales[0] ?? null;
  const scaleTitle =
    scales.length > 1 ? `Views at ${scales.map(formatScale).join(", ")}` : displayRev.scale_status === "user" ? "Scale set by calibrating this sheet" : "Scale read from the sheet";

  return (
    <div className={cx(FLOAT_PILL, "h-11 text-[12.5px] text-muted", scaleNotSet ? "pr-1.5" : "pr-4", scaleOnly ? (scaleNotSet ? "pl-1.5" : "pl-4") : "pl-4")}>
      {scaleOnly ? null : (
        <>
          {/* A fixed width, so the pill does not twitch as the numbers change. */}
          <span className="flex w-[158px] items-center tabular-nums" aria-live="off">
            {cursorPt && !cursorMm ? (
              <span className="whitespace-nowrap text-faint">{scaleNotSet ? "No scale on this sheet" : "Outside a scaled view"}</span>
            ) : (
              <>
                <span className="w-[68px] whitespace-nowrap">
                  <span className="text-faint">X</span> {cursorMm ? wholeMm(cursorMm[0]) : <span className="text-faint">–</span>}
                </span>
                <span className="w-[68px] whitespace-nowrap">
                  <span className="text-faint">Y</span> {cursorMm ? wholeMm(cursorMm[1]) : <span className="text-faint">–</span>}
                </span>
                <span className="text-faint">mm</span>
              </>
            )}
          </span>
          <PillDivider />
        </>
      )}
      {scaleNotSet ? (
        <Tip label="Pick two points a known distance apart" align="end" side={tipSide}>
          <button type="button" onClick={onCalibrate} className={cx("h-8 whitespace-nowrap rounded-full bg-warn-soft px-3 font-medium text-warn transition-opacity hover:opacity-80", scaleOnly ? "" : "ml-1")}>
            Set scale
          </button>
        </Tip>
      ) : (
        <span className={cx("whitespace-nowrap font-medium tabular-nums text-ink", scaleOnly ? "" : "ml-2")} title={scaleTitle}>
          {shownScale ? formatScale(shownScale) : "No scale"}
        </span>
      )}
    </div>
  );
}

/** Turn an ALL-CAPS title block string into sentence case, e.g. "GROUND FLOOR PLAN" -> "Ground floor plan". Mixed-case text is left alone. */
export function sentenceCase(text: string): string {
  if (/[a-z]/.test(text)) return text;
  const lower = text.toLowerCase();
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

export interface SheetChipProps {
  project: ProjectDetail;
  displayRev: SheetRevisionOut | null;
  /** The sheet laid over the displayed one, when an overlay is on. */
  otherRev: SheetRevisionOut | null;
  /** Tints of the two overlaid sheets: base, other. */
  tints: [string, string] | null;
  /** True while two sheets are being aligned by hand. */
  aligning: boolean;
  /** True while the sheet's first picture is being drawn. */
  rendering: boolean;
  onSelectRevision: (sheetRevisionId: string) => void;
}

/** The sheet chip: sheet number and title, the revision switcher when there is more than one, and the overlay state. */
export function SheetChip({ project, displayRev, otherRev, tints, aligning, rendering, onSelectRevision }: SheetChipProps) {
  const [open, setOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: PointerEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("pointerdown", close, true);
    return () => window.removeEventListener("pointerdown", close, true);
  }, [open]);

  if (!displayRev) return null;
  const sheet = findSheet(project, displayRev.id);
  // Newest first, as people look for the latest revision.
  const revisions = sheet ? [...sheet.revisions].reverse() : [];
  const number = displayRev.sheet_number ?? `Page ${displayRev.page_index + 1}`;
  const title = displayRev.title ? sentenceCase(displayRev.title) : null;
  const revText = displayRev.revision ? `Rev ${displayRev.revision}` : revisions.length > 1 ? "No revision" : null;
  const chip = "flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 text-[12.5px] font-medium";

  return (
    <div className={cx(FLOAT_PILL, "h-11 min-w-0 max-w-full gap-1 pl-4 pr-1.5 text-[13.5px]")}>
      <span className="flex min-w-0 items-baseline gap-2 pr-2.5">
        <span className="shrink-0 whitespace-nowrap font-semibold text-ink">{number}</span>
        {title ? (
          <span className="truncate text-muted" title={title}>
            {title}
          </span>
        ) : null}
      </span>

      {revText && revisions.length > 1 ? (
        <div ref={menuRef} className="relative shrink-0">
          <button
            type="button"
            aria-haspopup="menu"
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
            onKeyDown={(e) => {
              if (e.key === "Escape" && open) {
                e.preventDefault();
                setOpen(false);
              }
            }}
            className={cx(chip, "pr-2 text-ink transition-colors", open ? "bg-accent-soft text-accent" : "bg-sunken hover:bg-rule")}
          >
            {revText}
            <ChevronDownIcon />
          </button>
          {open ? (
            <div
              role="menu"
              aria-label="Revisions of this sheet"
              className="drc-pop-in absolute left-0 top-full z-40 mt-2 min-w-[200px] rounded-card bg-surface p-1 shadow-pop"
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  e.preventDefault();
                  setOpen(false);
                }
              }}
            >
              {revisions.map((r) => {
                const shown = r.id === displayRev.id;
                return (
                  <button
                    key={r.id}
                    type="button"
                    role="menuitemradio"
                    aria-checked={shown}
                    onClick={() => {
                      setOpen(false);
                      if (!shown) onSelectRevision(r.id);
                    }}
                    className="flex h-9 w-full items-center gap-2 rounded-control px-2.5 text-left text-[13.5px] text-ink transition-colors hover:bg-sunken"
                  >
                    <span className={cx("flex w-4 justify-center text-accent", shown ? "" : "invisible")}>
                      <CheckIcon />
                    </span>
                    <span className="flex-1 whitespace-nowrap">{r.revision ? `Rev ${r.revision}` : "No revision"}</span>
                    {sheet && r.id === sheet.current_revision_id ? <span className="text-[11.5px] text-faint">Latest</span> : null}
                  </button>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : revText ? (
        <span className={cx(chip, "bg-sunken text-muted")}>{revText}</span>
      ) : null}

      {aligning ? (
        <span className={cx(chip, "bg-accent-soft text-accent")}>
          <OverlayIcon /> Aligning
        </span>
      ) : otherRev ? (
        <span className={cx(chip, "bg-accent-soft text-accent")} title={`${revisionLabel(displayRev)} with ${revisionLabel(otherRev)} laid over it`}>
          <OverlayIcon />
          {tints ? (
            <span className="flex items-center gap-0.5" aria-hidden="true">
              <span className="size-2 rounded-full" style={{ background: tints[0] }} />
              <span className="size-2 rounded-full" style={{ background: tints[1] }} />
            </span>
          ) : null}
          + {revisionLabel(otherRev)}
        </span>
      ) : null}

      {rendering ? (
        <span className="flex h-8 w-7 shrink-0 items-center justify-center" role="status" aria-label="Drawing the sheet">
          <Spinner />
        </span>
      ) : null}
    </div>
  );
}
