/**
 * Keep small labels on the canvas from covering each other.
 *
 * Labels (change pills, markup badges) keep a constant size on screen while
 * the drawing zooms, so whether two collide depends on the zoom. Each label
 * offers places it could sit, best first; higher-priority labels choose
 * first and the rest move to a free place or are hidden.
 *
 * Pure (no DOM, no Konva); tested in `tests/canvas/label-layout.test.ts`.
 */
import type { Point } from "@/lib/api/types";

/** One place a label could sit: a page point plus a shift in screen pixels to the label's top-left. */
export interface LabelCandidate {
  anchor: Point;
  offset: Point;
}

export interface LabelSpec {
  id: string;
  /** Width and height on screen, in px. */
  size: [number, number];
  /** Places to try, best first. */
  candidates: LabelCandidate[];
  /** Higher numbers are placed first. Equal numbers keep their input order. */
  priority: number;
  /** Never hide this label: when nothing is free it takes its first place anyway. */
  required?: boolean;
}

/** Something a label must not cover, e.g. another box on the sheet. */
export interface LabelObstacle {
  /** A label with the same id may cover this obstacle (a box's own label sits against the box). */
  id?: string;
  /** The obstacle in page points, [x0, y0, x1, y1]. */
  box: [number, number, number, number];
}

export interface LabelPlacement {
  /** Index into the label's `candidates`. */
  candidate: number;
  anchor: Point;
  offset: Point;
}

type PxRect = [number, number, number, number];

function overlaps(a: PxRect, b: PxRect, gap: number): boolean {
  return a[0] < b[2] + gap && a[2] > b[0] - gap && a[1] < b[3] + gap && a[3] > b[1] - gap;
}

/**
 * Place labels so no two overlap.
 *
 * Args:
 *     labels: The labels with their sizes and candidate places.
 *     zoom: Screen pixels per page point, e.g. 0.8.
 *     gapPx: Clear space kept between two labels, e.g. 3.
 *     obstacles: Boxes on the sheet that labels must also keep off, e.g. the
 *         other change boxes and the issue markups.
 *
 * Returns:
 *     A map from label id to the place chosen, or to null when the label is
 *     hidden because every place was taken. Every input id is present. A
 *     label with no candidates is hidden.
 */
export function layoutLabels(labels: readonly LabelSpec[], zoom: number, gapPx = 3, obstacles: readonly LabelObstacle[] = []): Map<string, LabelPlacement | null> {
  const order = labels.map((l, i) => ({ l, i })).sort((a, b) => b.l.priority - a.l.priority || a.i - b.i);
  const taken: PxRect[] = [];
  const blocked = obstacles.map((o) => ({ id: o.id, rect: [o.box[0] * zoom, o.box[1] * zoom, o.box[2] * zoom, o.box[3] * zoom] as PxRect }));
  const out = new Map<string, LabelPlacement | null>();
  const rectAt = (l: LabelSpec, c: LabelCandidate): PxRect => {
    const x = c.anchor[0] * zoom + c.offset[0];
    const y = c.anchor[1] * zoom + c.offset[1];
    return [x, y, x + l.size[0], y + l.size[1]];
  };
  for (const { l } of order) {
    let chosen = -1;
    for (let i = 0; i < l.candidates.length; i++) {
      const r = rectAt(l, l.candidates[i]);
      // Labels keep a gap from each other; an obstacle only has to stay uncovered.
      if (!taken.some((t) => overlaps(r, t, gapPx)) && !blocked.some((o) => o.id !== l.id && overlaps(r, o.rect, 0))) {
        chosen = i;
        break;
      }
    }
    if (chosen < 0 && l.required && l.candidates.length) chosen = 0;
    if (chosen < 0) {
      out.set(l.id, null);
      continue;
    }
    const c = l.candidates[chosen];
    taken.push(rectAt(l, c));
    out.set(l.id, { candidate: chosen, anchor: c.anchor, offset: c.offset });
  }
  return out;
}
