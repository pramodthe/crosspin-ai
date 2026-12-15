/**
 * Past review comments, worked out without React so it can be tested: how a
 * reviewer and a comment's place are named, and how the markup viewer places
 * a comment's box on the rendered page.
 *
 * A comment's `rect` is in PDF points with the origin at the top-left and y
 * going down, as every `_pt` value from the API (PyMuPDF's convention). The
 * PDF file itself counts y up from the bottom-left; `rectToBox` takes either.
 */
import type { BBox, ReviewCommentOut, ReviewerRole } from "../../lib/api/types";

// ---------------------------------------------------------------------------
// Words
// ---------------------------------------------------------------------------

/** Each reviewer role as a label, e.g. "Certifier". An unknown role reads "Reviewer". */
export const ROLE_LABEL: Record<ReviewerRole, string> = {
  certifier: "Certifier",
  council: "Council",
  engineer: "Engineer",
  builder: "Builder",
  client: "Client",
  consultant: "Consultant",
  other: "Reviewer",
};

/** The label of a role, e.g. "Engineer"; "Reviewer" for one the app does not know. */
export function roleLabel(role: string | null | undefined): string {
  return ROLE_LABEL[(role ?? "other") as ReviewerRole] ?? "Reviewer";
}

/**
 * Name who wrote a comment.
 *
 * Returns:
 *     The role and the name, e.g. "Certifier, Sample Building Surveying
 *     (made-up)"; just the name for an unknown role; just the role when no
 *     name was read.
 */
export function reviewerLine(c: { reviewer?: string | null; reviewer_role?: string | null }): string {
  const name = c.reviewer?.trim() || null;
  const role = roleLabel(c.reviewer_role);
  if (!name) return role;
  if (!c.reviewer_role || c.reviewer_role === "other" || name.toLowerCase() === role.toLowerCase()) return name;
  return `${role}, ${name}`;
}

/**
 * Say where a comment was made, for the line under it.
 *
 * Returns:
 *     E.g. "Review of 3 Ridge Lane, A-501", "A-501", or "" when neither the
 *     project nor the sheet is known.
 */
export function commentWhere(c: { project_name?: string | null; sheet_number?: string | null }): string {
  const project = c.project_name?.trim() || null;
  const sheet = c.sheet_number?.trim() || null;
  return [project ? `Review of ${project}` : null, sheet].filter(Boolean).join(", ");
}

/** What each kind of markup is called in the viewer. */
export const MARKUP_LABEL: Record<string, string> = {
  cloud: "Cloud",
  rectangle: "Box",
  ellipse: "Circle",
  callout: "Callout",
  note: "Note",
  text: "Text",
  arrow: "Arrow",
  highlight: "Highlight",
  ink: "Freehand",
  letter_item: "Item of a review letter",
  register_row: "Row of a register",
};

/** True when a comment sits on a page of a PDF, so the viewer can show that page. */
export function hasPage(c: Pick<ReviewCommentOut, "file_name" | "markup_kind">): boolean {
  return c.markup_kind !== "register_row" && /\.pdf$/i.test(c.file_name ?? "");
}

/**
 * Where a comment is among the comments of its file.
 *
 * Args:
 *     id: The comment shown.
 *     siblings: Every comment of the file, in order (`ReviewCommentDetail.siblings`).
 *
 * Returns:
 *     Its index (0-based), the total, and the ids before and after it (null
 *     at either end). A comment missing from the list counts as the only one.
 */
export function siblingPosition(id: string, siblings: string[] | null | undefined): { index: number; total: number; prev: string | null; next: string | null } {
  const list = siblings ?? [];
  const index = list.indexOf(id);
  if (index === -1) return { index: 0, total: 1, prev: null, next: null };
  return { index, total: list.length, prev: index > 0 ? list[index - 1] : null, next: index < list.length - 1 ? list[index + 1] : null };
}

// ---------------------------------------------------------------------------
// Placing the markup on the rendered page
// ---------------------------------------------------------------------------

/** A box on the rendered page, in CSS pixels from its top-left corner. */
export interface Box {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** The smallest highlight drawn, in CSS pixels, so a point-sized note can still be seen. */
export const MIN_BOX_PX = 14;

/**
 * Turn a markup's box in PDF points into a box on the rendered page.
 *
 * The box is put in order (either corner may come first), kept on the page,
 * grown by `pad` on every side and to at least `MIN_BOX_PX` around its
 * centre. Pages turned by a /Rotate entry are not turned here.
 *
 * Args:
 *     rect: `[x0, y0, x1, y1]` in PDF points, e.g. a comment's `rect`.
 *     pageSize: The page's `[width, height]` in points, e.g. `[1190.55, 841.89]` for A3 landscape.
 *     scale: CSS pixels per point of the rendered page, e.g. 0.65.
 *     origin: "top-left" (y down, the API's convention) or "bottom-left" (y up, raw PDF).
 *     pad: CSS pixels added around the box, e.g. 6.
 *
 * Returns:
 *     The box in CSS pixels from the rendered page's top-left corner.
 */
export function rectToBox(rect: BBox, pageSize: [number, number], scale: number, origin: "top-left" | "bottom-left" = "top-left", pad = 0): Box {
  const [pw, ph] = pageSize;
  const clampX = (v: number) => Math.max(0, Math.min(pw, v));
  const clampY = (v: number) => Math.max(0, Math.min(ph, v));
  const x0 = clampX(Math.min(rect[0], rect[2]));
  const x1 = clampX(Math.max(rect[0], rect[2]));
  let y0 = clampY(Math.min(rect[1], rect[3]));
  let y1 = clampY(Math.max(rect[1], rect[3]));
  if (origin === "bottom-left") [y0, y1] = [ph - y1, ph - y0];
  const W = pw * scale;
  const H = ph * scale;
  let left = x0 * scale - pad;
  let top = y0 * scale - pad;
  let right = x1 * scale + pad;
  let bottom = y1 * scale + pad;
  // A tiny box grows around its centre so it can be seen.
  if (right - left < MIN_BOX_PX) {
    const c = (left + right) / 2;
    left = c - MIN_BOX_PX / 2;
    right = c + MIN_BOX_PX / 2;
  }
  if (bottom - top < MIN_BOX_PX) {
    const c = (top + bottom) / 2;
    top = c - MIN_BOX_PX / 2;
    bottom = c + MIN_BOX_PX / 2;
  }
  left = Math.max(0, left);
  top = Math.max(0, top);
  right = Math.min(W, right);
  bottom = Math.min(H, bottom);
  return { left, top, width: Math.max(0, right - left), height: Math.max(0, bottom - top) };
}

/**
 * The scale that fits a whole page in a frame.
 *
 * Args:
 *     frame: The frame's inner size in CSS pixels.
 *     pageSize: The page's `[width, height]` in points.
 *     margin: Space kept free on every side, in CSS pixels.
 *
 * Returns:
 *     CSS pixels per point; a small positive number even for an empty frame.
 */
export function fitScale(frame: { width: number; height: number }, pageSize: [number, number], margin = 24): number {
  const [pw, ph] = pageSize;
  if (pw <= 0 || ph <= 0) return 1;
  const s = Math.min((frame.width - 2 * margin) / pw, (frame.height - 2 * margin) / ph);
  return Number.isFinite(s) && s > 0 ? s : 0.05;
}

/**
 * The scale that brings a markup close: its box fills about half the frame.
 *
 * Args:
 *     frame: The frame's inner size in CSS pixels.
 *     rect: The markup's box in points.
 *     fit: The scale that fits the whole page (`fitScale`).
 *
 * Returns:
 *     CSS pixels per point, between 2 and 8 times `fit`.
 */
export function closeScale(frame: { width: number; height: number }, rect: BBox, fit: number): number {
  const rw = Math.max(24, Math.abs(rect[2] - rect[0]));
  const rh = Math.max(24, Math.abs(rect[3] - rect[1]));
  const want = Math.min((frame.width * 0.5) / rw, (frame.height * 0.5) / rh);
  return Math.max(fit * 2, Math.min(fit * 8, want));
}

/**
 * Where to scroll a frame so a box sits in its middle.
 *
 * Returns:
 *     `scrollLeft` and `scrollTop`, never below 0.
 */
export function centreOn(box: Box, frame: { width: number; height: number }, offset = { left: 0, top: 0 }): { left: number; top: number } {
  return {
    left: Math.max(0, Math.round(offset.left + box.left + box.width / 2 - frame.width / 2)),
    top: Math.max(0, Math.round(offset.top + box.top + box.height / 2 - frame.height / 2)),
  };
}
