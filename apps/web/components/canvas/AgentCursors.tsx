"use client";
/**
 * The agents' cursors on the canvas: an arrow and a name tag in each agent's
 * colour, moving to what the agent is checking or has found. Agents working
 * on a sheet that is not shown appear as small
 * chips above the zoom pill instead; clicking one goes to where the agent is.
 *
 * Presence events are queued and replayed by `PresencePlayback`, because a
 * burst of them (an offline review ends in under a second) would otherwise
 * show only the last one. The store drops an agent when it is done, but the
 * replay keeps going until every stop has been shown.
 *
 * Cursors are DOM nodes moved with a CSS transform once per animation frame;
 * React only re-renders when a cursor appears, leaves or changes its text.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { agentIdentity, type AgentGlyph } from "@/lib/agents/identity";
import type { BBox, Point, ProjectDetail } from "@/lib/api/types";
import { applyAffine, transformBBox } from "@/lib/coords/affine";
import { ptToScreen, type ScreenView } from "@/lib/coords/screen";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { GlyphIcon } from "./CanvasIcons";
import { PresencePlayback, presenceKey, type CursorFrame, type PresenceStop } from "./presence-playback";
import { findRevision, revisionLabel, type SheetTransforms } from "./scene-items";

export interface AgentCursorsProps {
  project: ProjectDetail;
  /** The sheets on screen and how their points map onto the displayed sheet. */
  transforms: SheetTransforms;
  getView: () => ScreenView;
  /** Called with a function to run after every pan or zoom; returns how to stop. */
  subscribeView: (fn: () => void) => () => void;
  /** Go to a sheet (and a box on it) when an "elsewhere" chip is clicked. */
  onGoTo: (sheetRevisionId: string, bboxPt: BBox | null) => void;
  /**
   * Told which announced issues no cursor has reached yet, as `presenceKey`
   * strings, whenever that set changes. Stops that have waited longer than
   * 8 seconds are left out, so a very long queue never holds a markup back.
   */
  onUnreachedChange?: (keys: ReadonlySet<string>) => void;
  /** Where the "elsewhere" chips stack up from, in px above the canvas's bottom edge (just over the zoom pill). */
  elsewhereBottomPx: number;
}

interface CursorInfo {
  agentId: string;
  name: string;
  shortName: string;
  colour: string;
  glyph: AgentGlyph;
  status: string;
  /** True when the agent's current stop is on a sheet that is on screen. */
  here: boolean;
  sheetRevisionId: string;
  /** The other sheet's name for the chip; null when the sheet is unknown. */
  sheetLabel: string | null;
  bboxPt: BBox | null;
}

/** Where the arrow's tip is inside its 22 px drawing. */
const TIP: Point = [2.5, 2.5];
/** A cursor with no box to point at parks this far inside the sheet's top-left corner. */
const PARK_INSET_PX = 18;
/** Parked cursors stack this far apart so their tags do not cover each other. */
const PARK_STEP_PX = 48;

function stopOnScreen(stop: PresenceStop, slot: number, v: ScreenView, transforms: SheetTransforms): Point | null {
  const t = transforms.get(stop.sheetRevisionId);
  if (!t) return null;
  if (stop.bboxPt) {
    // Point at the box's bottom-right corner: the tag then hangs clear of what was found.
    const b = transformBBox(t, stop.bboxPt);
    return ptToScreen(v, [b[2], b[3]]);
  }
  const corner = ptToScreen(v, applyAffine(t, [0, 0]));
  return [corner[0] + PARK_INSET_PX, corner[1] + PARK_INSET_PX + slot * PARK_STEP_PX];
}

/** A markup waits for its author's cursor for at most this long. */
const MAX_HOLD_MS = 8000;
const NONE: ReadonlySet<string> = new Set();

export default function AgentCursors({ project, transforms, getView, subscribeView, onGoTo, onUnreachedChange, elsewhereBottomPx }: AgentCursorsProps) {
  const [cursors, setCursors] = useState<CursorInfo[]>([]);
  const playback = useRef<PresencePlayback | null>(null);
  const elements = useRef(new Map<string, HTMLDivElement>());
  const signature = useRef("");
  const unreachedSig = useRef("");
  const frameId = useRef(0);
  const latest = useRef({ project, transforms, onUnreachedChange });

  /** Tell the canvas which announced issues are still waiting for their cursor, when that has changed. */
  const reportUnreached = useCallback((now: number) => {
    const pb = playback.current;
    const tell = latest.current.onUnreachedChange;
    if (!pb || !tell) return;
    const keys = pb
      .unreached(now)
      .filter((u) => u.stop.bboxPt && u.waitedMs < MAX_HOLD_MS)
      .map((u) => presenceKey(u.agentId, u.stop.sheetRevisionId, u.stop.bboxPt));
    const joined = keys.join("\n");
    if (joined === unreachedSig.current) return;
    unreachedSig.current = joined;
    tell(keys.length ? new Set(keys) : NONE);
  }, []);

  /** Advance the replay to now, update the list if it changed, and move every cursor. Returns false when nothing is left. */
  const draw = useCallback((): boolean => {
    const pb = playback.current;
    if (!pb) return false;
    const now = performance.now();
    const frames: CursorFrame[] = pb.frame(now);
    const { project: proj, transforms: shown } = latest.current;

    reportUnreached(now);

    const sig = frames.map((f) => `${f.agentId}|${f.agentName}|${f.colour}|${f.status}|${f.to.sheetRevisionId}|${shown.has(f.to.sheetRevisionId) ? 1 : 0}`).join("\n");
    if (sig !== signature.current) {
      signature.current = sig;
      setCursors(
        frames.map((f) => {
          const who = agentIdentity(f.agentId, { name: f.agentName, colour: f.colour });
          const here = shown.has(f.to.sheetRevisionId);
          const rev = here ? null : findRevision(proj, f.to.sheetRevisionId);
          return {
            agentId: f.agentId,
            name: who.name,
            shortName: who.shortName,
            colour: who.colour,
            glyph: who.glyph,
            status: f.status,
            here,
            sheetRevisionId: f.to.sheetRevisionId,
            sheetLabel: rev ? (rev.sheet_number ?? revisionLabel(rev)) : null,
            bboxPt: f.to.bboxPt,
          };
        }),
      );
    }

    const v = getView();
    frames.forEach((f, slot) => {
      const el = elements.current.get(f.agentId);
      if (!el) return;
      const to = stopOnScreen(f.to, slot, v, shown);
      if (!to) return;
      // Glide only between two places on screen; coming from another sheet, the cursor just appears.
      const from = f.from ? stopOnScreen(f.from, slot, v, shown) : null;
      const k = from ? f.progress : 1;
      const x = from ? from[0] + (to[0] - from[0]) * k : to[0];
      const y = from ? from[1] + (to[1] - from[1]) * k : to[1];
      el.style.transform = `translate3d(${(x - TIP[0]).toFixed(1)}px, ${(y - TIP[1]).toFixed(1)}px, 0)`;
      el.style.opacity = String(f.opacity);
    });
    return frames.length > 0;
  }, [getView, reportUnreached]);

  const loop = useCallback(() => {
    frameId.current = 0;
    if (draw()) frameId.current = requestAnimationFrame(loop);
  }, [draw]);

  const wake = useCallback(() => {
    if (!frameId.current) frameId.current = requestAnimationFrame(loop);
  }, [loop]);

  // Feed every presence change into the replay, including the ones a burst would hide.
  useEffect(() => {
    const reduced = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const pb = new PresencePlayback(reduced ? { glideMs: 0 } : {});
    playback.current = pb;
    const start = performance.now();
    for (const p of useCanvasStore.getState().agentPresence) pb.push(p, start);
    wake();
    const unsubscribe = useCanvasStore.subscribe((s, prev) => {
      if (s.agentPresence === prev.agentPresence) return;
      const now = performance.now();
      for (const p of s.agentPresence) if (!prev.agentPresence.includes(p)) pb.push(p, now);
      // An agent leaves the store when it is done (or the run ends): let it finish its stops, then park.
      for (const p of prev.agentPresence) if (!s.agentPresence.some((x) => x.agentId === p.agentId)) pb.finish(p.agentId, now);
      // Said at once, not on the next frame: the issue's markup must not flash before its cursor sets off.
      reportUnreached(now);
      wake();
    });
    return () => {
      unsubscribe();
      if (frameId.current) cancelAnimationFrame(frameId.current);
      frameId.current = 0;
      pb.clear();
      playback.current = null;
      signature.current = "";
      if (unreachedSig.current) {
        unreachedSig.current = "";
        latest.current.onUnreachedChange?.(NONE);
      }
    };
  }, [wake, reportUnreached]);

  // Follow pan and zoom, and a change of sheet.
  useEffect(() => subscribeView(() => void draw()), [subscribeView, draw]);
  // Also after the list re-renders, so a cursor that has just been added is placed before it is seen.
  useEffect(() => {
    latest.current = { project, transforms, onUnreachedChange };
    draw();
  }, [project, transforms, onUnreachedChange, cursors, draw]);

  const here = cursors.filter((c) => c.here);
  const elsewhere = cursors.filter((c) => !c.here && c.sheetLabel);

  return (
    <>
      <div className="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden="true">
        {here.map((c) => (
          <div
            key={c.agentId}
            ref={(el) => {
              if (el) elements.current.set(c.agentId, el);
              else elements.current.delete(c.agentId);
            }}
            className="absolute left-0 top-0 transition-opacity duration-150 will-change-transform"
            style={{ opacity: 0 }}
          >
            <svg width="22" height="22" viewBox="0 0 22 22" className="block" style={{ filter: "drop-shadow(0 1px 1.5px rgb(21 23 28 / 0.3))" }}>
              <path d="M2.5 2.5 18.6 9.4l-6.9 2.3-2.4 6.9z" fill={c.colour} stroke="#ffffff" strokeWidth="1.5" strokeLinejoin="round" />
            </svg>
            <div className="absolute left-[14px] top-[17px] max-w-[240px] rounded-[10px] rounded-tl-[3px] px-2 py-1 text-white shadow-float" style={{ background: c.colour }}>
              <div className="flex items-center gap-1.5 whitespace-nowrap text-[12px] font-semibold leading-4">
                <GlyphIcon glyph={c.glyph} size={12} />
                {c.shortName}
              </div>
              {c.status ? <div className="truncate text-[11px] leading-[15px] text-white/85">{c.status}</div> : null}
            </div>
          </div>
        ))}
      </div>

      {elsewhere.length ? (
        <ul className="pointer-events-none absolute left-3 z-10 flex flex-col-reverse items-start gap-1.5" style={{ bottom: elsewhereBottomPx }} aria-label="Agents working on other sheets">
          {elsewhere.map((c) => (
            <li key={c.agentId}>
              <button
                type="button"
                onClick={() => onGoTo(c.sheetRevisionId, c.bboxPt)}
                title={`${c.name}: ${c.status}. Go to ${c.sheetLabel}`}
                className="pointer-events-auto flex h-7 max-w-[260px] items-center gap-1.5 rounded-full bg-surface pl-1 pr-2.5 text-[11.5px] text-muted shadow-float transition-colors hover:text-ink"
              >
                <span className="flex size-5 shrink-0 items-center justify-center rounded-full text-white" style={{ background: c.colour }}>
                  <GlyphIcon glyph={c.glyph} size={11} />
                </span>
                <span className="truncate">
                  <span className="font-medium text-ink">{c.shortName}</span> on {c.sheetLabel}
                </span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );
}
