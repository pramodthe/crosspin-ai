/**
 * Where the issue card floats next to a selected markup.
 *
 * Pure screen-pixel arithmetic (no DOM), tested in
 * `tests/canvas/card-placement.test.ts`. Rectangles are [x0, y0, x1, y1] in
 * CSS px from the canvas's top-left corner.
 */
import type { BBox, Point } from "@/lib/api/types";

export type CardSide = "right" | "left" | "below" | "above" | "over";

/** Space at each canvas edge the card must stay out of (the floating pills live there). */
export interface CardInsets {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

export interface CardPlacement {
  /** The card's top-left corner. */
  left: number;
  top: number;
  /** Which side of the markup the card sits on; "over" when no side has room. */
  side: CardSide;
  /** The leader line from the markup's edge to the card's edge; null when the card covers the markup. */
  leader: { from: Point; to: Point } | null;
}

export interface PlaceCardOptions {
  /** Clear space between markup and card, in px. Default 12. */
  gap?: number;
  /** Space kept free at the canvas edges. Default 12 on every side. */
  insets?: CardInsets;
  /** The markup's outline alone (without its badge), where the leader attaches. Default: `anchor`. */
  leaderBox?: BBox;
}

const DEFAULT_INSETS: CardInsets = { top: 12, right: 12, bottom: 12, left: 12 };
/** Keep the leader this far from the card's corners. */
const CORNER_CLEAR = 18;

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(Math.max(v, lo), Math.max(lo, hi));
}

/**
 * Choose where the issue card goes.
 *
 * Tries the right of the markup, then the left, then below, then above, and
 * takes the first side where the whole card fits inside the canvas. When no
 * side has room (the canvas is small, or the markup fills it) the card is
 * pushed inside the canvas and may cover the markup. The card never leaves
 * the canvas, even when the markup has been panned out of view.
 *
 * Args:
 *     anchor: The markup on screen, badge included, e.g. [420, 180, 470, 214].
 *     card: Card width and height in px, e.g. [360, 420].
 *     canvas: Canvas width and height in px, e.g. [980, 640].
 *     options: Gap, edge insets and the box the leader attaches to.
 *
 * Returns:
 *     The card's top-left corner, the side used and the leader line's ends.
 *     If the card is larger than the free canvas it is pinned to the top-left
 *     inset and overflows on the far side.
 */
export function placeCard(anchor: BBox, card: [number, number], canvas: [number, number], options: PlaceCardOptions = {}): CardPlacement {
  const gap = options.gap ?? 12;
  const insets = options.insets ?? DEFAULT_INSETS;
  const box = options.leaderBox ?? anchor;
  const [w, h] = card;
  const minX = insets.left;
  const maxX = canvas[0] - insets.right - w;
  const minY = insets.top;
  const maxY = canvas[1] - insets.bottom - h;
  const fitsWide = maxX >= minX;
  const fitsTall = maxY >= minY;
  const midY = (box[1] + box[3]) / 2;
  const midX = (box[0] + box[2]) / 2;

  const beside = (side: "right" | "left", x: number): CardPlacement => {
    const left = clamp(x, minX, maxX);
    const top = clamp(anchor[1], minY, maxY);
    const toY = clamp(midY, top + CORNER_CLEAR, top + h - CORNER_CLEAR);
    const fromY = clamp(toY, box[1], box[3]);
    return {
      left,
      top,
      side,
      leader: side === "right" ? { from: [box[2], fromY], to: [left, toY] } : { from: [box[0], fromY], to: [left + w, toY] },
    };
  };
  const stacked = (side: "below" | "above", y: number): CardPlacement => {
    const top = clamp(y, minY, maxY);
    const left = clamp(midX - w / 2, minX, maxX);
    const toX = clamp(midX, left + CORNER_CLEAR, left + w - CORNER_CLEAR);
    const fromX = clamp(toX, box[0], box[2]);
    return {
      left,
      top,
      side,
      leader: side === "below" ? { from: [fromX, box[3]], to: [toX, top] } : { from: [fromX, box[1]], to: [toX, top + h] },
    };
  };

  if (fitsWide) {
    const right = anchor[2] + gap;
    if (right <= maxX) return beside("right", right);
    const left = anchor[0] - gap - w;
    if (left >= minX) return beside("left", left);
  }
  if (fitsTall) {
    const below = anchor[3] + gap;
    if (below <= maxY) return stacked("below", below);
    const above = anchor[1] - gap - h;
    if (above >= minY) return stacked("above", above);
  }
  return { left: clamp(anchor[2] + gap, minX, maxX), top: clamp(anchor[1], minY, maxY), side: "over", leader: null };
}
