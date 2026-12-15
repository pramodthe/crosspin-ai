/**
 * Small page previews for the Sheets list.
 *
 * Each preview is rendered once with PDF.js and kept in memory as an image
 * address, so scrolling the list or opening it again costs nothing. Renders
 * run one at a time: the list can ask for twenty at once, and the main canvas
 * shares the same PDF.js worker.
 *
 * Limits: previews show the PDF's default layers, are kept for the life of
 * the page (the oldest go first once there are more than 160), and are not
 * updated if the file behind an address changes.
 */
import { loadPage } from "./pdfjs";

export interface ThumbnailSource {
  /** Identifies the page in the cache, e.g. the sheet revision id. */
  id: string;
  fileUrl: string;
  /** 0-based page index in the PDF. */
  pageIndex: number;
}

export interface Thumbnail {
  /** An image address usable as `<img src>`. */
  url: string;
  /** Size of the rendered image in device pixels. */
  width: number;
  height: number;
}

const MAX_ENTRIES = 160;
const MAX_WIDTH_PX = 1600;
const WIDTH_STEP_PX = 16;

const pending = new Map<string, Promise<Thumbnail>>();
const ready = new Map<string, Thumbnail>();
/** The tail of the render queue. */
let queue: Promise<unknown> = Promise.resolve();

function snapWidth(widthPx: number): number {
  const w = Math.min(MAX_WIDTH_PX, Math.max(WIDTH_STEP_PX, widthPx));
  return Math.ceil(w / WIDTH_STEP_PX) * WIDTH_STEP_PX;
}

function keyOf(source: ThumbnailSource, widthPx: number): string {
  return `${source.id}|${source.fileUrl}#${source.pageIndex}|${snapWidth(widthPx)}`;
}

async function render(source: ThumbnailSource, widthPx: number): Promise<Thumbnail> {
  const page = await loadPage(source.fileUrl, source.pageIndex);
  const base = page.getViewport({ scale: 1 });
  const viewport = page.getViewport({ scale: widthPx / base.width });
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(viewport.width));
  canvas.height = Math.max(1, Math.round(viewport.height));
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Canvas 2D is not available");
  try {
    await page.render({ canvasContext: ctx, viewport, background: "#ffffff" }).promise;
    // WebP keeps line work crisp at a fraction of a PNG's size; browsers without it fall back to PNG.
    return { url: canvas.toDataURL("image/webp", 0.9), width: canvas.width, height: canvas.height };
  } finally {
    // Frees the backing store at once instead of waiting for garbage collection.
    canvas.width = 0;
    canvas.height = 0;
  }
}

/**
 * Return a preview that is already rendered, without waiting.
 *
 * Args:
 *     source: The page.
 *     widthPx: Wanted image width in device pixels, e.g. 400.
 *
 * Returns:
 *     The preview, or null when it has not been rendered at this width yet.
 */
export function peekThumbnail(source: ThumbnailSource, widthPx: number): Thumbnail | null {
  return ready.get(keyOf(source, widthPx)) ?? null;
}

/**
 * Render a small preview of a PDF page, or return the one made earlier.
 *
 * Args:
 *     source: The page: a cache id, the PDF address and the page index.
 *     widthPx: Wanted image width in device pixels, e.g. 400 for a 200 px
 *         wide preview on a 2x screen. Rounded up to a multiple of 16 and
 *         capped at 1600.
 *
 * Returns:
 *     The preview image. Asking again for the same page and width returns the
 *     same image without rendering.
 *
 * Raises:
 *     Error: When the PDF cannot be loaded or the page cannot be drawn. A
 *         failed preview is not cached, so a later call tries again.
 */
export function getThumbnail(source: ThumbnailSource, widthPx: number): Promise<Thumbnail> {
  const key = keyOf(source, widthPx);
  const have = ready.get(key);
  if (have) return Promise.resolve(have);
  let p = pending.get(key);
  if (!p) {
    const width = snapWidth(widthPx);
    const run = queue.then(() => render(source, width));
    queue = run.catch(() => undefined);
    p = run
      .then((thumb) => {
        ready.set(key, thumb);
        if (ready.size > MAX_ENTRIES) {
          const oldest = ready.keys().next().value;
          if (oldest !== undefined) ready.delete(oldest);
        }
        return thumb;
      })
      .finally(() => pending.delete(key));
    pending.set(key, p);
  }
  return p;
}
