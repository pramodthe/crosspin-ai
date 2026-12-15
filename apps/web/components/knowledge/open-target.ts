/**
 * Opening what a search hit, a graph node, a "Linked to" row or a citation
 * points at. On the canvas that means moving the view and marking the place;
 * from a page outside the canvas it means going to the project's canvas with
 * the place in the address. Company passages and past review comments open
 * over the page (the source reader, the markup viewer).
 */
import type { BBox, FindingOut } from "@/lib/api/types";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { showIssue } from "@/components/issues/issue-utils";
import { useLayout } from "@/components/panels/layout-store";
import { canvasHref, type OpenTarget } from "./knowledge-utils";

const HIGHLIGHT_ID = "knowledge-target";
const HIGHLIGHT_COLOUR = "#2f6bff";

/**
 * Move the canvas to a place on a sheet and mark it.
 *
 * Args:
 *     sheetRevisionId: The sheet revision to show.
 *     bboxPt: The box to fit and mark, in page points; null shows the whole sheet.
 *     label: A short name for the mark, e.g. "W3 row".
 */
export function showOnCanvas(sheetRevisionId: string, bboxPt: BBox | null, label?: string | null): void {
  const store = useCanvasStore.getState();
  store.clearHighlights("selection");
  if (bboxPt) {
    store.addHighlights([{ id: HIGHLIGHT_ID, sheetRevisionId, bboxPt, label: label ?? null, colour: HIGHLIGHT_COLOUR, elementId: null, source: "selection" }]);
    if (!store.overlayVisibility.highlights) store.setOverlayVisibility("highlights", true);
  }
  store.focus(sheetRevisionId, bboxPt);
  // On a narrow screen only one column shows: bring the canvas into view.
  useLayout.getState().setColumn("canvas");
}

/** Remove the mark left by `showOnCanvas`. */
export function clearCanvasMark(): void {
  useCanvasStore.getState().clearHighlights("selection");
}

export interface CanvasOpenContext {
  /** The project open on the canvas. */
  projectId: string;
  /** The project's issues, to select one without leaving the page; undefined while loading. */
  findings: FindingOut[] | undefined;
  /** Look up a company document's file address by its id; null when unknown. */
  documentUrl: (documentId: string) => string | null;
  /** Go to another page (another project's canvas). */
  navigate: (href: string) => void;
  /** Open a passage of a company document in the source reader; when absent, the document opens as a file. */
  openSource?: (target: Extract<OpenTarget, { kind: "source" }>) => void;
  /** Open a past review comment in the markup viewer; when absent, a comment cannot be opened. */
  openComment?: (commentId: string) => void;
}

/**
 * Open a target from inside a project's canvas.
 *
 * A sheet of this project moves the canvas and marks the place; an issue of
 * this project is selected (the canvas shows its card); a document opens in
 * a new tab; a company passage opens in the source reader; a past review
 * comment opens in the markup viewer; a lesson scrolls into view in the panel.
 * Anything in another project goes to that project's canvas.
 *
 * Returns:
 *     True when something was opened; false when the target could not be
 *     found (e.g. a document that is no longer in the project).
 */
export function openOnCanvas(target: OpenTarget, ctx: CanvasOpenContext): boolean {
  if (target.kind === "sheet") {
    if (target.projectId === ctx.projectId) showOnCanvas(target.sheetRevisionId, target.bboxPt);
    else ctx.navigate(canvasHref(target) as string);
    return true;
  }
  if (target.kind === "issue") {
    const finding = target.projectId === ctx.projectId ? ctx.findings?.find((f) => f.id === target.findingId) : undefined;
    if (finding) showIssue(finding);
    else ctx.navigate(canvasHref(target) as string);
    return true;
  }
  if (target.kind === "source") {
    if (ctx.openSource) {
      ctx.openSource(target);
      return true;
    }
    return openOnCanvas({ kind: "document", documentId: target.documentId }, ctx);
  }
  if (target.kind === "review_comment") {
    if (!ctx.openComment) return false;
    ctx.openComment(target.commentId);
    return true;
  }
  if (target.kind === "document") {
    const url = ctx.documentUrl(target.documentId);
    if (!url) return false;
    window.open(url, "_blank", "noopener,noreferrer");
    return true;
  }
  return scrollToLesson(target.lessonId);
}

/** Scroll a lesson's card into view and move focus to it; false when it is not on the page. */
export function scrollToLesson(lessonId: string): boolean {
  const el = document.getElementById(`lesson-${lessonId}`);
  if (!el) return false;
  el.scrollIntoView({ block: "center", behavior: "smooth" });
  el.setAttribute("tabindex", "-1");
  el.focus({ preventScroll: true });
  return true;
}
