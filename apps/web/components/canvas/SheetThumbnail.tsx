"use client";
/**
 * A small preview of one sheet's page, for the Sheets list.
 *
 * The page is rendered once with PDF.js at about twice the shown width (so it
 * is sharp on a high-density screen) and kept in memory; see
 * `lib/pdf/thumbnail.ts`. Rendering starts only when the preview scrolls into
 * view. While it loads, or when the page cannot be drawn, a neutral
 * placeholder of the same size is shown, so the list never jumps.
 */
import { useEffect, useRef, useState } from "react";
import type { SheetRevisionOut } from "@/lib/api/types";
import { getThumbnail, peekThumbnail, type Thumbnail } from "@/lib/pdf/thumbnail";
import { NoPreviewIcon } from "./CanvasIcons";
import { cx } from "./ui";

export interface SheetThumbnailProps {
  revision: SheetRevisionOut;
  /** Shown width in CSS px, e.g. 216. The height follows the page's proportions. */
  width: number;
  className?: string;
}

/** Start rendering a little before the preview scrolls into view. */
const LAZY_MARGIN = "240px";

export function SheetThumbnail({ revision, width, className }: SheetThumbnailProps) {
  const ref = useRef<HTMLDivElement>(null);
  // The page proportions; A-series landscape until the size is known.
  const ratio = revision.width_pt > 0 && revision.height_pt > 0 ? revision.height_pt / revision.width_pt : 1 / Math.SQRT2;
  const height = Math.round(width * ratio);
  const pixelWidth = Math.round(width * 2);
  const unsupported = revision.status === "unsupported";
  const key = `${revision.id}|${revision.file_url}#${revision.page_index}|${pixelWidth}`;
  const [loaded, setLoaded] = useState<{ key: string; thumb: Thumbnail | null; failed: boolean } | null>(null);

  const source = { id: revision.id, fileUrl: revision.file_url, pageIndex: revision.page_index };
  // A preview rendered earlier shows on the first paint, with no flash of the placeholder.
  const cached = unsupported ? null : peekThumbnail(source, pixelWidth);
  const current = loaded && loaded.key === key ? loaded : null;
  const thumb = cached ?? current?.thumb ?? null;
  const failed = unsupported || (current?.failed ?? false);

  const { id, file_url: fileUrl, page_index: pageIndex } = revision;
  useEffect(() => {
    if (unsupported || peekThumbnail({ id, fileUrl, pageIndex }, pixelWidth)) return;
    const el = ref.current;
    if (!el) return;
    let cancelled = false;
    const start = () => {
      getThumbnail({ id, fileUrl, pageIndex }, pixelWidth)
        .then((t) => {
          if (!cancelled) setLoaded({ key, thumb: t, failed: false });
        })
        .catch(() => {
          if (!cancelled) setLoaded({ key, thumb: null, failed: true });
        });
    };
    if (typeof IntersectionObserver === "undefined") {
      start();
      return () => {
        cancelled = true;
      };
    }
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          io.disconnect();
          start();
        }
      },
      { rootMargin: LAZY_MARGIN },
    );
    io.observe(el);
    return () => {
      cancelled = true;
      io.disconnect();
    };
  }, [id, fileUrl, pageIndex, pixelWidth, unsupported, key]);

  const name = revision.sheet_number ?? `page ${revision.page_index + 1}`;
  return (
    <div
      ref={ref}
      role="img"
      aria-label={thumb ? `Preview of ${name}` : failed ? `No preview of ${name}` : `Loading the preview of ${name}`}
      className={cx("relative shrink-0 overflow-hidden rounded-control border border-rule", thumb ? "bg-white" : "bg-sunken", className)}
      style={{ width, height }}
    >
      {thumb ? (
        // A data address rendered in the browser: there is nothing for next/image to optimise.
        // eslint-disable-next-line @next/next/no-img-element
        <img src={thumb.url} alt="" width={width} height={height} draggable={false} className="block size-full select-none object-cover" />
      ) : failed ? (
        <span className="absolute inset-0 flex items-center justify-center text-faint">
          <NoPreviewIcon />
        </span>
      ) : null}
    </div>
  );
}

export default SheetThumbnail;
