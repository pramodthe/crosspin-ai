"use client";
/**
 * The floating container that holds the issue card next to a selected markup.
 *
 * The canvas owns where the card goes (right of the markup, else left, else
 * below; always inside the canvas; see `card-placement.ts`) and draws the
 * thin leader line to the markup. What is inside the card comes from the
 * shell through `CanvasStage`'s `issueCard` prop.
 *
 * The container follows pan and zoom by rewriting a CSS transform, with no
 * React render per frame. It sits above the canvas's input layer, so buttons,
 * text selection and scrolling inside the card work and never pan the sheet.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { BBox } from "@/lib/api/types";
import { ptToScreen, type ScreenView } from "@/lib/coords/screen";
import type { MarkupBounds } from "./canvas-scene";
import { placeCard, type CardInsets } from "./card-placement";

export const ISSUE_CARD_WIDTH = 336;
/** Clear space between the markup and the card, in px. */
const CARD_GAP_PX = 12;

export interface IssueCardSlotProps {
  /** The selected markup, `${findingId}:${evidenceIndex}`. */
  markupId: string;
  /** The author's colour, for the leader line. */
  colour: string;
  canvasSize: [number, number];
  /** Space at the canvas edges the card keeps out of (the floating pills). */
  insets: CardInsets;
  getView: () => ScreenView;
  /** Called with a function to run after every pan, zoom or redraw of the markups; returns how to stop. */
  subscribeView: (fn: () => void) => () => void;
  /** Where the markup is drawn now; null when it is not on the sheet. */
  getBounds: (markupId: string) => MarkupBounds | null;
  /**
   * Asked once, when the card opens and no side of the markup has room for
   * it: move the sheet this many px to the left so the card fits on the right
   * without covering what it is about.
   */
  onNeedRoom?: (shiftLeftPx: number) => void;
  children: ReactNode;
}

export default function IssueCardSlot({ markupId, colour, canvasSize, insets, getView, subscribeView, getBounds, onNeedRoom, children }: IssueCardSlotProps) {
  const boxRef = useRef<HTMLDivElement>(null);
  const innerRef = useRef<HTMLDivElement>(null);
  const lineRef = useRef<SVGLineElement>(null);
  const dotRef = useRef<SVGCircleElement>(null);
  /** The container's height, remembered so that following a pan never asks the browser for layout. */
  const heightRef = useRef(0);
  const [tall, setTall] = useState(false);
  /** The markup the sheet was last asked to make room for, so it is asked once. */
  const askedFor = useRef<string | null>(null);

  const [canvasW, canvasH] = canvasSize;
  const width = Math.max(200, Math.min(ISSUE_CARD_WIDTH, canvasW - insets.left - insets.right));
  const maxHeight = Math.max(160, canvasH - insets.top - insets.bottom);

  /** Work out where the markup is on screen and where the card goes; null when the markup is not drawn. */
  const measure = useCallback(() => {
    const bounds = getBounds(markupId);
    if (!bounds) return null;
    const v = getView();
    const a = ptToScreen(v, [bounds.outline[0], bounds.outline[1]]);
    const b = ptToScreen(v, [bounds.outline[2], bounds.outline[3]]);
    const outline: BBox = [a[0], a[1], b[0], b[1]];
    let anchor = outline;
    if (bounds.extra) {
      // The badge (or a pin's head) hangs outside the outline; the card must clear it too.
      const e = ptToScreen(v, bounds.extra.anchor);
      const r = bounds.extra.rect;
      anchor = [Math.min(outline[0], e[0] + r[0]), Math.min(outline[1], e[1] + r[1]), Math.max(outline[2], e[0] + r[2]), Math.max(outline[3], e[1] + r[3])];
    }
    return { anchor, placed: placeCard(anchor, [width, heightRef.current], [canvasW, canvasH], { gap: CARD_GAP_PX, insets, leaderBox: outline }) };
  }, [markupId, width, canvasW, canvasH, insets, getView, getBounds]);

  const place = useCallback(() => {
    const box = boxRef.current;
    const line = lineRef.current;
    const dot = dotRef.current;
    if (!box) return;
    if (!heightRef.current) heightRef.current = box.offsetHeight;
    const measured = measure();
    if (!measured) {
      box.style.visibility = "hidden";
      line?.setAttribute("visibility", "hidden");
      dot?.setAttribute("visibility", "hidden");
      return;
    }
    const { placed, anchor } = measured;
    // The first time the markup is found: if no side has room, ask for the sheet to move over.
    if (askedFor.current !== markupId) {
      askedFor.current = markupId;
      const shift = anchor[2] + CARD_GAP_PX + width - (canvasW - insets.right);
      // Only when the whole markup then still shows left of the card.
      if (placed.side === "over" && shift > 0 && anchor[0] - shift >= insets.left) onNeedRoom?.(shift);
    }
    // Whole pixels keep the card's text sharp.
    box.style.transform = `translate3d(${Math.round(placed.left)}px, ${Math.round(placed.top)}px, 0)`;
    box.style.visibility = "visible";
    if (line && dot) {
      if (placed.leader) {
        const { from, to } = placed.leader;
        line.setAttribute("x1", from[0].toFixed(1));
        line.setAttribute("y1", from[1].toFixed(1));
        line.setAttribute("x2", to[0].toFixed(1));
        line.setAttribute("y2", to[1].toFixed(1));
        dot.setAttribute("cx", from[0].toFixed(1));
        dot.setAttribute("cy", from[1].toFixed(1));
        line.setAttribute("visibility", "visible");
        dot.setAttribute("visibility", "visible");
      } else {
        line.setAttribute("visibility", "hidden");
        dot.setAttribute("visibility", "hidden");
      }
    }
  }, [measure, markupId, width, canvasW, insets, onNeedRoom]);

  useLayoutEffect(() => {
    heightRef.current = boxRef.current?.offsetHeight ?? 0;
    place();
  }, [place, tall]);
  useEffect(() => subscribeView(place), [subscribeView, place]);

  // The card's height is the shell's business and changes (comments open, text wraps): follow it.
  useEffect(() => {
    const inner = innerRef.current;
    if (!inner || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      setTall(inner.offsetHeight > maxHeight);
      heightRef.current = boxRef.current?.offsetHeight ?? 0;
      place();
    });
    ro.observe(inner);
    return () => ro.disconnect();
  }, [place, maxHeight]);

  return (
    <>
      <svg className="pointer-events-none absolute inset-0 z-20 size-full" aria-hidden="true">
        <line ref={lineRef} stroke={colour} strokeWidth="1.25" strokeLinecap="round" visibility="hidden" />
        <circle ref={dotRef} r="3" fill={colour} stroke="#ffffff" strokeWidth="1.5" visibility="hidden" />
      </svg>
      <div
        ref={boxRef}
        data-issue-card-slot=""
        className={
          // A card taller than the canvas scrolls inside the slot; the slot then carries the lift, because it clips the card's own shadow.
          tall ? "scroll-thin pointer-events-auto absolute left-0 top-0 z-30 select-text overflow-y-auto overscroll-contain rounded-float shadow-pop" : "pointer-events-auto absolute left-0 top-0 z-30 select-text"
        }
        style={{ width, maxHeight: tall ? maxHeight : undefined, visibility: "hidden" }}
      >
        <div ref={innerRef} className="drc-pop-in">
          {children}
        </div>
      </div>
    </>
  );
}
