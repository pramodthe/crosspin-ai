/**
 * PDF.js loading for the browser: the library, documents and pages, each cached.
 *
 * PDF.js is imported on first use only, so server rendering never touches it.
 * Documents are cached by `file_url` (several sheet revisions share one PDF),
 * pages by `file_url` + page index. Layer (optional content) visibility is set
 * per render through `buildLayerConfig`.
 */
import type { PDFDocumentProxy, PDFPageProxy } from "pdfjs-dist";

export type PdfJs = typeof import("pdfjs-dist");
export type OptionalContentConfig = Awaited<ReturnType<PDFDocumentProxy["getOptionalContentConfig"]>>;

let pdfjsPromise: Promise<PdfJs> | null = null;
const documents = new Map<string, Promise<PDFDocumentProxy>>();
const pages = new Map<string, Promise<PDFPageProxy>>();

/**
 * Load PDF.js and point it at its worker.
 *
 * @throws Error when called outside the browser.
 */
export function loadPdfJs(): Promise<PdfJs> {
  if (typeof window === "undefined") return Promise.reject(new Error("PDF.js runs in the browser only"));
  if (!pdfjsPromise) {
    pdfjsPromise = import("pdfjs-dist")
      .then((pdfjs) => {
        pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();
        return pdfjs;
      })
      .catch((err) => {
        pdfjsPromise = null; // allow a retry
        throw err;
      });
  }
  return pdfjsPromise;
}

/**
 * Open a PDF by address, reusing an earlier load of the same address.
 *
 * @param fileUrl Browser-fetchable PDF address, e.g. `SheetRevisionOut.file_url`.
 */
export function loadDocument(fileUrl: string): Promise<PDFDocumentProxy> {
  let p = documents.get(fileUrl);
  if (!p) {
    p = loadPdfJs()
      .then((pdfjs) => pdfjs.getDocument({ url: fileUrl }).promise)
      .catch((err) => {
        documents.delete(fileUrl);
        throw err;
      });
    documents.set(fileUrl, p);
  }
  return p;
}

/**
 * Get one page of a PDF.
 *
 * @param fileUrl PDF address.
 * @param pageIndex 0-based page index, as in `SheetRevisionOut.page_index`.
 */
export function loadPage(fileUrl: string, pageIndex: number): Promise<PDFPageProxy> {
  const key = `${fileUrl}#${pageIndex}`;
  let p = pages.get(key);
  if (!p) {
    p = loadDocument(fileUrl)
      .then((doc) => doc.getPage(pageIndex + 1))
      .catch((err) => {
        pages.delete(key);
        throw err;
      });
    pages.set(key, p);
  }
  return p;
}

/**
 * Build a fresh optional-content configuration with the given layers shown or hidden.
 *
 * Layer names match PyMuPDF's OCG names (`SheetRevisionOut.layers`). Groups not
 * named in `layers` keep the PDF's own default. Each call returns a new
 * configuration, so concurrent renders do not affect each other.
 *
 * @param doc The open document.
 * @param layers Layer name -> visible, e.g. {"A-DIMS": false}.
 */
export async function buildLayerConfig(doc: PDFDocumentProxy, layers: Record<string, boolean>): Promise<OptionalContentConfig> {
  const config = await doc.getOptionalContentConfig({ intent: "display" });
  const groups = config.getGroups() as Record<string, { name?: string | null }> | null;
  if (groups) {
    for (const [id, group] of Object.entries(groups)) {
      const name = group?.name ?? "";
      if (name in layers) config.setVisibility(id, layers[name], false);
    }
  }
  return config;
}

/** Tell whether an error is PDF.js reporting a cancelled render (not a real failure). */
export function isRenderCancelled(err: unknown): boolean {
  return !!err && typeof err === "object" && (err as { name?: string }).name === "RenderingCancelledException";
}
