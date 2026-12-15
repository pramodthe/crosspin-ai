"use client";
/**
 * The source reader: a company document's text, opened at the page and line
 * a quote comes from, with that line marked. It is how every requirement
 * quote in the company knowledge screens, the chat and the issue cards
 * "opens the source", for every kind of file (a spreadsheet shows its rows
 * as lines). Past review comments open the markup viewer instead.
 * The original file opens from the header when the API gives its address.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useCompanyDocument } from "@/lib/api/hooks";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { IconButton } from "@/components/ui/overlays";
import { cn, ErrorText, LoadingLine } from "@/components/ui/primitives";
import { SideSheet } from "@/components/ui/side-sheet";
import { locateLine } from "./citation-model";
import { documentGroup, GROUP_LABEL } from "./library-model";
import { FileBadge, KindIcon } from "./parts";

/** What to open: a document, and optionally where in it. */
export interface SourceRef {
  documentId: string;
  page?: number | null;
  line?: number | null;
  quote?: string | null;
  /** Shown while the text loads, e.g. "QA checklist.md". */
  fileName?: string | null;
}

export function SourceReader({ source, onClose }: { source: SourceRef | null; onClose: () => void }) {
  const doc = useCompanyDocument(source?.documentId ?? null);
  const pages = useMemo(() => doc.data?.pages ?? [], [doc.data]);
  const wanted = source?.page ?? null;
  const [index, setIndex] = useState(0);
  const marked = useRef<HTMLLIElement | null>(null);

  // Start at the cited page (pages are numbered from 1); a new source starts again.
  useEffect(() => {
    if (!pages.length) return;
    const i = wanted != null ? pages.findIndex((p) => p.page === wanted) : -1;
    setIndex(i === -1 ? 0 : i);
  }, [pages, wanted, source?.documentId]);

  const page = pages[index];
  const onCitedPage = !!page && wanted != null && page.page === wanted;
  const markAt = page && (onCitedPage || wanted == null) ? locateLine(page.lines, source?.line ?? null, source?.quote ?? null) : -1;

  useEffect(() => {
    marked.current?.scrollIntoView({ block: "center" });
  }, [markAt, index]);

  const name = doc.data?.file_name ?? source?.fileName ?? "Source";
  const unit = doc.data?.kind === "spreadsheet" ? "Sheet" : "Page";

  return (
    <SideSheet
      open={!!source}
      title={name}
      onClose={onClose}
      className="max-w-[600px]"
      header={
        <div className="flex min-w-0 items-center gap-3">
          <span className="flex size-9 shrink-0 items-center justify-center rounded-control bg-sunken text-muted">{doc.data ? <KindIcon kind={doc.data.kind} size={18} /> : <Icon.File size={18} />}</span>
          <div className="min-w-0">
            <p className="flex min-w-0 items-center gap-1.5">
              <span className="truncate text-[17px] font-semibold text-ink">{name}</span>
              <FileBadge fileName={name} />
            </p>
            <p className="truncate text-[13px] text-muted">{doc.data ? `${GROUP_LABEL[documentGroup(doc.data)]}${doc.data.project_name ? `, only in ${doc.data.project_name}` : ", company knowledge"}` : "Company document"}</p>
          </div>
        </div>
      }
    >
      {doc.isPending ? (
        <LoadingLine>Opening the document</LoadingLine>
      ) : doc.isError ? (
        <div className="p-6">
          <ErrorText>{errorMessage(doc.error)}. The document&rsquo;s text could not be opened.</ErrorText>
          {source?.quote ? <blockquote className="mt-4 border-l-2 border-rule-strong pl-3 text-[15px] leading-relaxed text-ink">&ldquo;{source.quote}&rdquo;</blockquote> : null}
        </div>
      ) : !pages.length ? (
        <p className="p-6 text-[15px] leading-relaxed text-muted">No text was read from this document yet. If it is still being read, try again in a moment.</p>
      ) : (
        <div>
          <div className="sticky top-0 z-10 flex min-h-12 items-center gap-2 border-b border-rule bg-surface px-6">
            <p className="min-w-0 flex-1 truncate text-[14px] text-muted">
              <span className="font-medium text-ink">
                {page.title || page.sheet ? `${unit} ${page.page}: ${page.title ?? page.sheet}` : `${unit} ${page.page}`}
              </span>{" "}
              of {pages.length}
              {onCitedPage && markAt !== -1 ? <span>, cited line marked</span> : null}
            </p>
            <IconButton label={`Previous ${unit.toLowerCase()}`} size={32} disabled={index === 0} onClick={() => setIndex((i) => Math.max(0, i - 1))}>
              <Icon.ChevronLeft size={18} />
            </IconButton>
            <IconButton label={`Next ${unit.toLowerCase()}`} size={32} disabled={index >= pages.length - 1} onClick={() => setIndex((i) => Math.min(pages.length - 1, i + 1))}>
              <Icon.ChevronRight size={18} />
            </IconButton>
            {doc.data?.file_url ? (
              <a href={doc.data.file_url} target="_blank" rel="noreferrer" className="ml-1 inline-flex h-8 shrink-0 items-center gap-1 rounded-control px-2 text-[14px] font-medium text-accent transition-colors hover:bg-accent-soft">
                Original
                <Icon.External size={14} />
              </a>
            ) : null}
          </div>
          <ol className="px-3 py-4" aria-label={`${unit} ${page.page}`}>
            {page.lines.map((text, i) => {
              const hit = i === markAt;
              return (
                <li
                  key={i}
                  ref={hit ? marked : undefined}
                  aria-current={hit ? "true" : undefined}
                  className={cn("flex gap-3 rounded-[8px] px-3 py-1 text-[15px] leading-[23px]", hit ? "bg-accent-soft text-ink ring-1 ring-accent/30" : "text-ink")}
                >
                  <span aria-hidden className={cn("w-7 shrink-0 pt-px text-right text-[12px] tabular-nums", hit ? "font-semibold text-accent" : "text-faint")}>
                    {i + 1}
                  </span>
                  <span className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{text || " "}</span>
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </SideSheet>
  );
}
