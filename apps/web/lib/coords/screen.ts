/**
 * Page points to screen CSS pixels and back.
 *
 * The canvas shows the active sheet's page; the view is described by the page
 * point at the centre of the canvas, the zoom (CSS pixels per page point) and
 * the canvas size in CSS pixels:
 *
 *     screen = (pt - centerPt) * zoom + size / 2
 */
import type { BBox, Point } from "@/lib/api/types";

export interface ScreenView {
  /** Page point at the centre of the canvas. */
  centerPt: Point;
  /** CSS pixels per page point. */
  zoom: number;
  widthPx: number;
  heightPx: number;
}

/** Convert a page point to a screen position (CSS px from the canvas top-left). */
export function ptToScreen(v: ScreenView, pt: Point): Point {
  return [(pt[0] - v.centerPt[0]) * v.zoom + v.widthPx / 2, (pt[1] - v.centerPt[1]) * v.zoom + v.heightPx / 2];
}

/** Convert a screen position (CSS px from the canvas top-left) to a page point. */
export function screenToPt(v: ScreenView, px: Point): Point {
  return [(px[0] - v.widthPx / 2) / v.zoom + v.centerPt[0], (px[1] - v.heightPx / 2) / v.zoom + v.centerPt[1]];
}

/** Return the page region visible on screen, as a box in page points. */
export function visibleRegion(v: ScreenView): BBox {
  const a = screenToPt(v, [0, 0]);
  const b = screenToPt(v, [v.widthPx, v.heightPx]);
  return [a[0], a[1], b[0], b[1]];
}

/** Move the view by a drag of `dx`, `dy` screen pixels (content follows the pointer). */
export function panBy(v: ScreenView, dx: number, dy: number): ScreenView {
  return { ...v, centerPt: [v.centerPt[0] - dx / v.zoom, v.centerPt[1] - dy / v.zoom] };
}

/**
 * Zoom by a factor while keeping the page point under the cursor still.
 *
 * @param v The current view.
 * @param px The cursor position in screen px.
 * @param factor Zoom multiplier, e.g. 1.25 to zoom in, 0.8 to zoom out.
 * @param minZoom Lowest allowed zoom (px per pt).
 * @param maxZoom Highest allowed zoom (px per pt).
 * @returns The new view; the point under `px` is unchanged.
 */
export function zoomAbout(v: ScreenView, px: Point, factor: number, minZoom: number, maxZoom: number): ScreenView {
  const zoom = Math.min(maxZoom, Math.max(minZoom, v.zoom * factor));
  const anchor = screenToPt(v, px);
  return {
    ...v,
    zoom,
    centerPt: [anchor[0] - (px[0] - v.widthPx / 2) / zoom, anchor[1] - (px[1] - v.heightPx / 2) / zoom],
  };
}

/**
 * Return the centre and zoom that fit a page box in the canvas.
 *
 * @param box The page box to show, e.g. a whole sheet [0, 0, 2384, 1684].
 * @param widthPx Canvas width in CSS px.
 * @param heightPx Canvas height in CSS px.
 * @param paddingPx Space kept free on every side, in CSS px.
 * @param maxZoom Upper limit, so a tiny box is not blown up without end.
 */
export function fitBox(
  box: BBox,
  widthPx: number,
  heightPx: number,
  paddingPx: number,
  maxZoom = Infinity,
): { centerPt: Point; zoom: number } {
  const w = Math.max(1e-6, box[2] - box[0]);
  const h = Math.max(1e-6, box[3] - box[1]);
  const availW = Math.max(1, widthPx - 2 * paddingPx);
  const availH = Math.max(1, heightPx - 2 * paddingPx);
  const zoom = Math.min(maxZoom, availW / w, availH / h);
  return { centerPt: [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2], zoom };
}

/** Space to keep free at each edge of the canvas, in CSS px. */
export interface EdgeInsets {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

/**
 * Return the centre and zoom that fit a page box in the part of the canvas left free by insets.
 *
 * Use it when something floats over one side of the canvas (the tool pills,
 * an open issue card) and the box should sit in the middle of what is left.
 *
 * Args:
 *     box: The page box to show, e.g. a whole sheet [0, 0, 2384, 1684].
 *     widthPx: Canvas width in CSS px.
 *     heightPx: Canvas height in CSS px.
 *     insets: Space kept free at each edge, e.g. { top: 68, right: 24, bottom: 68, left: 24 }.
 *     maxZoom: Upper limit, so a tiny box is not blown up without end.
 *
 * Returns:
 *     The view's centre point and zoom. If the insets leave no room, the box
 *     is fitted into a 1 px area rather than failing.
 */
export function fitBoxInside(box: BBox, widthPx: number, heightPx: number, insets: EdgeInsets, maxZoom = Infinity): { centerPt: Point; zoom: number } {
  const availW = Math.max(1, widthPx - insets.left - insets.right);
  const availH = Math.max(1, heightPx - insets.top - insets.bottom);
  const fit = fitBox(box, availW, availH, 0, maxZoom);
  // Where the free area's centre is, measured from the canvas centre.
  const dx = insets.left + availW / 2 - widthPx / 2;
  const dy = insets.top + availH / 2 - heightPx / 2;
  return { zoom: fit.zoom, centerPt: [fit.centerPt[0] - dx / fit.zoom, fit.centerPt[1] - dy / fit.zoom] };
}

/**
 * Grow a box for focusing: add a margin and keep a minimum size.
 *
 * @param box The box to focus, e.g. a tag's bbox in points.
 * @param marginRatio Extra space as a share of the box size on each side, e.g. 0.6.
 * @param minSizePt Smallest width and height of the result, e.g. 160 points.
 */
export function padBox(box: BBox, marginRatio: number, minSizePt: number): BBox {
  const cx = (box[0] + box[2]) / 2;
  const cy = (box[1] + box[3]) / 2;
  const w = Math.max(minSizePt, (box[2] - box[0]) * (1 + 2 * marginRatio));
  const h = Math.max(minSizePt, (box[3] - box[1]) * (1 + 2 * marginRatio));
  return [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2];
}
