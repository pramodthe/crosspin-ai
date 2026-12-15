"use client";
/**
 * The markup viewer (docs/company-knowledge-v2.md section 1): one comment
 * from a past review, shown where the reviewer made it. A large panel over
 * the page: the reviewer's PDF page rendered with PDF.js and fitted, the
 * markup outlined in the markup red with the rest of the sheet dimmed a
 * little so a small comment on a big sheet is found at once, and beside it
 * the comment as written, who wrote it and when, and the sheet. "Close up"
 * zooms onto the markup. Previous and next step through the comments of the
 * same file (also the arrow keys); Escape closes it.
 *
 * At 390 px the page sits above the comment. A comment from a letter shows
 * its page without a mark; one from a register (a spreadsheet) has no page
 * and says so.
 *
 * Used by the Past reviews tab, search results, issue cards ("Raised
 * before") and chat citations. Open it by giving a comment id.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import type { PDFPageProxy, RenderTask } from "pdfjs-dist";
import { api } from "@/lib/api/client";
import { qk, useReviewComment } from "@/lib/api/hooks";
import type { BBox, ReviewCommentDetail } from "@/lib/api/types";
import { isRenderCancelled, loadPage } from "@/lib/pdf/pdfjs";
import { PersonAvatar } from "@/components/agents/AgentAvatar";
import { formatDay } from "@/components/panels/project-utils";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { IconButton } from "@/components/ui/overlays";
import { cn, ErrorText, Spinner } from "@/components/ui/primitives";
import { FileBadge } from "./parts";
import { centreOn, closeScale, fitScale, hasPage, MARKUP_LABEL, rectToBox, roleLabel, siblingPosition } from "./review-comments";

/** The most device pixels a rendered page may hold (a 4K screen is about 8 million). */
const MAX_PIXELS = 16_000_000;
/** Space kept around the page inside its frame, in CSS pixels. */
const FRAME_MARGIN = 24;
/** CSS pixels added around the markup's box. */
const MARK_PAD = 6;

// ---------------------------------------------------------------------------
// The page with the markup
// ---------------------------------------------------------------------------

type Zoom = "fit" | "close";

function useFrameSize(ref: RefObject<HTMLElement | null>): { width: number; height: number } {
  const [size, setSize] = useState({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const read = () => setSize({ width: el.clientWidth, height: el.clientHeight });
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return size;
}

function MarkupPage({ fileUrl, pageIndex, pageSize, rect, badge, zoom, markKey }: { fileUrl: string; pageIndex: number; pageSize: [number, number] | null; rect: BBox | null; badge: string; zoom: Zoom; markKey: string }) {
  const frame = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const size = useFrameSize(frame);
  const [page, setPage] = useState<PDFPageProxy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [drawn, setDrawn] = useState<string | null>(null);

  // Open the page (PDF.js caches documents and pages by address).
  useEffect(() => {
    let live = true;
    setError(null);
    loadPage(fileUrl, pageIndex)
      .then((p) => live && setPage(p))
      .catch((err) => live && setError(err instanceof Error ? err.message : String(err)));
    return () => {
      live = false;
    };
  }, [fileUrl, pageIndex]);

  const natural = useMemo<[number, number] | null>(() => {
    if (!page) return null;
    const vp = page.getViewport({ scale: 1 });
    return [vp.width, vp.height];
  }, [page]);
  // The markup's box comes in the API's page size; the page draws at its own. They match unless a page is rotated.
  const frameOf = pageSize ?? natural;
  const rectNatural = useMemo<BBox | null>(() => {
    if (!rect || !natural || !frameOf) return null;
    const k = natural[0] / frameOf[0];
    return [rect[0] * k, rect[1] * k, rect[2] * k, rect[3] * k];
  }, [rect, natural, frameOf]);

  const inner = { width: Math.max(1, size.width), height: Math.max(1, size.height) };
  const fit = natural ? fitScale(inner, natural, FRAME_MARGIN) : 1;
  const scale = zoom === "close" && rectNatural ? closeScale(inner, rectNatural, fit) : fit;
  const cssW = natural ? Math.round(natural[0] * scale) : 0;
  const cssH = natural ? Math.round(natural[1] * scale) : 0;
  const box = rectNatural && natural ? rectToBox(rectNatural, natural, scale, "top-left", MARK_PAD) : null;
  const renderKey = page && size.width > 0 ? `${fileUrl}#${pageIndex}@${cssW}x${cssH}` : null;

  // Draw the page off screen, then copy it in, so stepping never flashes white.
  useEffect(() => {
    if (!page || !renderKey || !canvas.current || !natural) return;
    let task: RenderTask | null = null;
    let live = true;
    const ratio = Math.min(window.devicePixelRatio || 1, Math.sqrt(MAX_PIXELS / Math.max(1, cssW * cssH)));
    const viewport = page.getViewport({ scale: scale * ratio });
    const off = document.createElement("canvas");
    off.width = Math.max(1, Math.floor(viewport.width));
    off.height = Math.max(1, Math.floor(viewport.height));
    const ctx = off.getContext("2d");
    if (!ctx) return;
    task = page.render({ canvasContext: ctx, viewport, background: "#ffffff" });
    task.promise
      .then(() => {
        const target = canvas.current;
        if (!live || !target) return;
        target.width = off.width;
        target.height = off.height;
        target.getContext("2d")?.drawImage(off, 0, 0);
        setDrawn(renderKey);
      })
      .catch((err) => {
        if (live && !isRenderCancelled(err)) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        off.width = 0;
        off.height = 0;
      });
    return () => {
      live = false;
      task?.cancel();
    };
    // `scale` and the sizes are all in `renderKey`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, renderKey]);

  // Close up: bring the markup to the middle of the frame.
  useEffect(() => {
    const el = frame.current;
    if (!el || !box) return;
    if (zoom !== "close") {
      el.scrollTo({ left: 0, top: 0 });
      return;
    }
    const pageLeft = Math.max(FRAME_MARGIN, (el.clientWidth - cssW) / 2);
    const pageTop = Math.max(FRAME_MARGIN, (el.clientHeight - cssH) / 2);
    const to = centreOn(box, { width: el.clientWidth, height: el.clientHeight }, { left: pageLeft, top: pageTop });
    el.scrollTo({ ...to, behavior: drawn === renderKey ? "smooth" : "auto" });
    // Only a new markup, a new zoom or a new size moves the view.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [markKey, zoom, cssW, cssH]);

  const ready = drawn === renderKey;
  return (
    <div ref={frame} className="scroll-thin relative h-full w-full overflow-auto bg-canvas">
      {error ? (
        <div className="flex h-full items-center justify-center p-6">
          <p className="max-w-[40ch] text-center text-[15px] leading-relaxed text-muted">The page could not be drawn ({error}). Open the file to see it.</p>
        </div>
      ) : (
        <div className="flex min-h-full min-w-full items-center justify-center" style={{ padding: FRAME_MARGIN, width: cssW ? cssW + 2 * FRAME_MARGIN : undefined, height: cssH ? cssH + 2 * FRAME_MARGIN : undefined }}>
          <div className="relative shrink-0 overflow-hidden rounded-[2px] bg-white shadow-sheet" style={{ width: cssW || undefined, height: cssH || undefined }}>
            <canvas ref={canvas} aria-hidden className={cn("block h-full w-full transition-opacity duration-200", ready ? "opacity-100" : "opacity-0")} />
            {box && ready ? (
              <div
                key={markKey}
                aria-hidden
                className="drc-pop-in pointer-events-none absolute rounded-[4px] border-2 border-markup"
                // The rest of the sheet dims a little, so the eye goes to the markup.
                style={{ left: box.left, top: box.top, width: box.width, height: box.height, boxShadow: "0 0 0 9999px rgb(17 24 39 / 0.09)" }}
              >
                <span className="absolute -top-[11px] -left-[11px] flex h-[22px] min-w-[22px] items-center justify-center rounded-full bg-markup px-1.5 text-[12px] leading-none font-semibold text-white shadow-float tabular-nums">{badge}</span>
              </div>
            ) : null}
          </div>
        </div>
      )}
      {!error && !ready ? (
        <span className="pointer-events-none absolute inset-0 flex items-center justify-center">
          <span className="flex items-center gap-2 rounded-full bg-surface px-3.5 py-2 text-[14px] text-muted shadow-float">
            <Spinner /> Opening the page
          </span>
        </span>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// The comment beside it
// ---------------------------------------------------------------------------

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex gap-3 py-1.5">
      <dt className="w-[76px] shrink-0 text-[14px] leading-6 text-muted">{term}</dt>
      <dd className="min-w-0 flex-1 text-[15px] leading-6 text-ink [overflow-wrap:anywhere]">{children}</dd>
    </div>
  );
}

function CommentDetails({ c }: { c: ReviewCommentDetail }) {
  const when = formatDay(c.commented_at);
  const sheet = [c.sheet_number, c.sheet_title].filter(Boolean).join(" ");
  return (
    <div className="px-5 py-5 sm:px-6">
      <div className="flex items-center gap-3">
        {/* Initials from the name without its brackets: "Sample Building Surveying (made-up)" gives "SS". */}
        <PersonAvatar name={(c.reviewer || roleLabel(c.reviewer_role)).replace(/\([^)]*\)/g, "").trim() || roleLabel(c.reviewer_role)} size={32} labelled={false} />
        <div className="min-w-0">
          <p className="truncate text-[16px] leading-6 font-medium text-ink" title={c.reviewer}>
            {c.reviewer || roleLabel(c.reviewer_role)}
          </p>
          <p className="truncate text-[14px] leading-5 text-muted">{[roleLabel(c.reviewer_role), when].filter(Boolean).join(", ")}</p>
        </div>
      </div>
      <blockquote className="mt-5 border-l-2 border-markup pl-4 text-[18px] leading-[28px] text-ink [overflow-wrap:anywhere]">&ldquo;{c.text}&rdquo;</blockquote>

      <h3 className="label-caps mt-7">Where</h3>
      <dl className="mt-1.5">
        {sheet ? <Fact term="Sheet">{sheet}</Fact> : null}
        {c.project_name ? <Fact term="Project">{c.project_name}</Fact> : null}
        {c.target_text ? <Fact term="Marked">{c.target_text}</Fact> : null}
        <Fact term="Markup">{MARKUP_LABEL[c.markup_kind] ?? c.markup_kind}</Fact>
        {c.status_in_source ? <Fact term="Status">{c.status_in_source}</Fact> : null}
        {c.pattern_title ? <Fact term="Problem">{c.pattern_title}</Fact> : null}
        <Fact term="File">
          <span className="inline-flex max-w-full items-center gap-1.5">
            <span className="min-w-0 truncate">{c.file_name}</span>
            <FileBadge fileName={c.file_name} />
          </span>
          <span className="block text-[14px] text-muted">{hasPage(c) ? `Page ${c.page}` : c.number ? `Row ${c.number}` : null}</span>
        </Fact>
      </dl>
      {c.file_url ? (
        <a href={c.file_url} target="_blank" rel="noreferrer" className="mt-3 inline-flex h-9 items-center gap-1.5 rounded-control text-[15px] font-medium text-accent hover:underline">
          Open the file
          <Icon.External size={16} />
        </a>
      ) : null}
    </div>
  );
}

function NoPage({ c }: { c: ReviewCommentDetail }) {
  return (
    <div className="flex h-full items-center justify-center bg-canvas p-6">
      <div className="max-w-[44ch] text-center">
        <span className="mx-auto flex size-12 items-center justify-center rounded-full bg-surface text-muted shadow-float">
          <Icon.Table size={22} />
        </span>
        <p className="mt-3 text-[16px] font-medium text-ink">From a register</p>
        <p className="mt-1 text-[15px] leading-relaxed text-muted">
          {c.number ? `Row ${c.number} of ${c.file_name}.` : `A row of ${c.file_name}.`} A register has no drawing page to show; the comment is beside it.
        </p>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// The panel
// ---------------------------------------------------------------------------

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function ViewerPanel({ initialId, onClose }: { initialId: string; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [id, setId] = useState(initialId);
  const [zoom, setZoom] = useState<Zoom>("fit");
  const comment = useReviewComment(id);
  const c = comment.data;
  const pos = siblingPosition(id, c?.siblings);
  const panel = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  // Keep the first signed address of each file while the viewer is open, so stepping reuses the loaded PDF.
  const urls = useRef(new Map<string, string>());
  const fileUrl = c ? (urls.current.get(c.document_id) ?? c.file_url) : null;
  useEffect(() => {
    if (c?.file_url && !urls.current.has(c.document_id)) urls.current.set(c.document_id, c.file_url);
  }, [c]);

  // The comments either side are fetched ahead, so stepping is instant.
  useEffect(() => {
    for (const other of [pos.prev, pos.next]) {
      if (other) void queryClient.prefetchQuery({ queryKey: qk.reviewComment(other), queryFn: () => api.reviewComment(other), staleTime: 5 * 60_000 });
    }
  }, [pos.prev, pos.next, queryClient]);

  const go = useCallback((to: string | null) => to && setId(to), []);

  // Focus moves in on open and back on close; Escape closes; the arrow keys step.
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    panel.current?.focus({ preventScroll: true });
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
      previous?.focus?.();
    };
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !document.querySelector("[data-floating-root]")) {
        e.preventDefault();
        onCloseRef.current();
        return;
      }
      const t = e.target as HTMLElement | null;
      if (e.altKey || e.ctrlKey || e.metaKey || t?.closest("input, textarea, select, [contenteditable]")) return;
      if (e.key === "ArrowLeft" && pos.prev) {
        e.preventDefault();
        go(pos.prev);
      } else if (e.key === "ArrowRight" && pos.next) {
        e.preventDefault();
        go(pos.next);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pos.prev, pos.next, go]);

  // Tab stays inside the panel.
  const trap = (e: ReactKeyboardEvent) => {
    if (e.key !== "Tab" || !panel.current) return;
    const items = Array.from(panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => el.offsetParent !== null);
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (e.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  const showsPage = !!c && hasPage(c) && !!fileUrl;
  const canClose = showsPage && !!c?.rect;
  const loadingNext = comment.isFetching && comment.isPlaceholderData;
  const title = c ? `Comment ${pos.index + 1} of ${pos.total} from ${c.file_name}` : "Past review comment";

  return (
    <div className="fixed inset-0 z-50 flex bg-[rgb(21_23_28/0.36)] sm:p-6" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        onKeyDown={trap}
        className="drc-pop-in mx-auto flex h-full w-full max-w-[1320px] flex-col overflow-hidden bg-surface shadow-pop outline-none sm:rounded-float sm:border sm:border-rule"
      >
        {/* Header, as reference 2's viewer: the file, where in it, and the controls. */}
        <div className="flex min-h-14 shrink-0 items-center gap-2 border-b border-rule py-2 pr-2 pl-4 sm:min-h-16 sm:pl-6">
          <div className="min-w-0 flex-1">
            <p className="flex min-w-0 items-center gap-2">
              <FileBadge fileName={c?.file_name} />
              <span className="truncate text-[16px] font-semibold text-ink sm:text-[17px]">{c?.file_name ?? "Past review"}</span>
            </p>
            <p className="truncate text-[13px] text-muted sm:text-[14px]">{c ? [c.sheet_number ? `Sheet ${c.sheet_number}` : null, hasPage(c) ? `page ${c.page}` : null, c.project_name].filter(Boolean).join(", ") : "Loading"}</p>
          </div>
          {canClose ? (
            <div role="group" aria-label="Zoom" className="hidden shrink-0 items-center rounded-control bg-sunken p-0.5 sm:flex">
              {(["fit", "close"] as const).map((z) => (
                <button key={z} type="button" aria-pressed={zoom === z} onClick={() => setZoom(z)} className={cn("h-8 rounded-[8px] px-3 text-[14px] font-medium transition-colors", zoom === z ? "bg-surface text-ink shadow-float" : "text-muted hover:text-ink")}>
                  {z === "fit" ? "Whole page" : "Close up"}
                </button>
              ))}
            </div>
          ) : null}
          <IconButton label="Close (Esc)" onClick={onClose}>
            <Icon.Close />
          </IconButton>
        </div>

        <div className="flex min-h-0 flex-1 flex-col md:flex-row">
          <div className="relative h-[44dvh] shrink-0 border-b border-rule md:h-auto md:min-w-0 md:flex-1 md:border-r md:border-b-0">
            {comment.isPending ? (
              <div className="flex h-full items-center justify-center bg-canvas">
                <span className="flex items-center gap-2 text-[14px] text-muted">
                  <Spinner /> Opening the comment
                </span>
              </div>
            ) : comment.isError || !c ? (
              <div className="flex h-full items-center justify-center bg-canvas p-6">
                <ErrorText className="max-w-[44ch] text-center">{errorMessage(comment.error)}. The comment could not be opened.</ErrorText>
              </div>
            ) : showsPage ? (
              <MarkupPage fileUrl={fileUrl as string} pageIndex={Math.max(0, (c.page ?? 1) - 1)} pageSize={c.page_size} rect={c.rect} badge={c.number ?? String(pos.index + 1)} zoom={canClose ? zoom : "fit"} markKey={c.id} />
            ) : (
              <NoPage c={c} />
            )}
            {canClose ? (
              // On a phone the zoom sits on the page, where the thumb is.
              <button type="button" onClick={() => setZoom((z) => (z === "fit" ? "close" : "fit"))} className="absolute right-3 bottom-3 inline-flex h-9 items-center gap-1.5 rounded-full bg-surface px-3.5 text-[14px] font-medium text-ink shadow-float sm:hidden">
                {zoom === "fit" ? <Icon.ZoomIn size={16} /> : <Icon.Fit size={16} />}
                {zoom === "fit" ? "Close up" : "Whole page"}
              </button>
            ) : null}
          </div>

          <div className="flex min-h-0 flex-1 flex-col md:w-[400px] md:flex-none">
            <div className={cn("scroll-thin min-h-0 flex-1 overflow-y-auto transition-opacity", loadingNext && "opacity-60")} aria-live="polite">
              {c ? <CommentDetails c={c} /> : null}
            </div>
            <div className="flex min-h-14 shrink-0 items-center gap-2 border-t border-rule px-4 sm:px-6">
              <p className="min-w-0 flex-1 truncate text-[14px] text-muted">
                {c ? (
                  <>
                    Comment <span className="font-semibold text-ink tabular-nums">{pos.index + 1}</span> of <span className="tabular-nums">{pos.total}</span> in this file
                  </>
                ) : null}
              </p>
              {loadingNext ? <Spinner className="text-muted" /> : null}
              <IconButton label="Previous comment (Left arrow)" tooltipSide="top" disabled={!pos.prev} onClick={() => go(pos.prev)}>
                <Icon.ChevronLeft />
              </IconButton>
              <IconButton label="Next comment (Right arrow)" tooltipSide="top" disabled={!pos.next} onClick={() => go(pos.next)}>
                <Icon.ChevronRight />
              </IconButton>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * The markup viewer. Renders nothing while `commentId` is null; a new id
 * opens that comment afresh.
 *
 * Args (props):
 *     commentId: The past review comment to show, e.g. from a "Raised before" citation.
 *     onClose: Called on Escape, the close button or a click outside.
 */
export function MarkupViewer({ commentId, onClose }: { commentId: string | null; onClose: () => void }) {
  if (!commentId || typeof document === "undefined") return null;
  return createPortal(<ViewerPanel key={commentId} initialId={commentId} onClose={onClose} />, document.body);
}
