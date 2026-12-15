"use client";
/**
 * Small pieces the company knowledge screens share: a document kind's icon,
 * a file-type badge, a requirement quote with where it comes from, and a
 * past reviewer's comment.
 *
 * The two kinds of evidence look different on purpose: a requirement's
 * words sit behind a grey rule, like any quote; a reviewer's comment sits
 * behind a red rule in the markup colour, the reviewer's red pen, and opens
 * the markup viewer where the same red marks the spot on the sheet.
 */
import type { ReactNode } from "react";
import type { CompanyDocumentKind } from "@/lib/api/types";
import { Icon } from "@/components/ui/icons";
import { cn } from "@/components/ui/primitives";

const KIND_ICON: Record<CompanyDocumentKind, (size: number) => ReactNode> = {
  requirements: (size) => <Icon.Checklist size={size} />,
  standard: (size) => <Icon.Checklist size={size} />,
  specification: (size) => <Icon.Spec size={size} />,
  details: (size) => <Icon.Details size={size} />,
  spreadsheet: (size) => <Icon.Spreadsheet size={size} />,
  past_review: (size) => <Icon.Comment size={size} />,
  past_project: (size) => <Icon.Comment size={size} />,
  other: (size) => <Icon.File size={size} />,
};

/** The icon of a document kind, e.g. a clipboard for requirements, a speech box for a past review. */
export function KindIcon({ kind, size = 20 }: { kind: CompanyDocumentKind | string; size?: number }) {
  return <>{(KIND_ICON[kind as CompanyDocumentKind] ?? KIND_ICON.other)(size)}</>;
}

/** The ending of a file name as a small badge, e.g. "PDF" in red as in reference 5. */
export function FileBadge({ fileName, className }: { fileName: string | null | undefined; className?: string }) {
  const ext = (fileName ?? "").split(".").pop()?.toUpperCase() ?? "";
  if (!ext || ext.length > 8 || ext === (fileName ?? "").toUpperCase()) return null;
  const tone = ext === "PDF" ? "bg-danger-soft text-danger" : ext === "XLSX" || ext === "CSV" ? "bg-ok-soft text-ok" : ext === "DOCX" ? "bg-accent-soft text-accent" : "bg-sunken text-muted";
  return (
    <span aria-hidden className={cn("shrink-0 rounded-[4px] px-1 text-[10px] leading-4 font-bold", tone, className)}>
      {ext === "MARKDOWN" ? "MD" : ext}
    </span>
  );
}

/**
 * A line quoted from a requirements document, with where it comes from under
 * it. The whole block is a button when `onOpen` is given (it opens the source
 * at that line).
 */
export function QuoteBlock({ quote, place, fileName, onOpen, clamp = false, className }: { quote: string; place: string; fileName?: string | null; onOpen?: () => void; clamp?: boolean; className?: string }) {
  const body = (
    <>
      <span className={cn("block border-l-2 border-rule-strong pl-3 text-[15px] leading-[23px] text-ink [overflow-wrap:anywhere]", clamp && "line-clamp-3")}>&ldquo;{quote}&rdquo;</span>
      {place ? (
        <span className="mt-1 flex min-w-0 items-center gap-1.5 pl-3 text-[13px] leading-5 text-muted">
          <span className={cn("min-w-0 truncate", onOpen && "font-medium text-accent group-hover:underline")}>{place}</span>
          <FileBadge fileName={fileName} />
        </span>
      ) : null}
    </>
  );
  if (!onOpen) return <span className={cn("block", className)}>{body}</span>;
  return (
    <button type="button" onClick={onOpen} aria-label={`Quote${place ? ` from ${place}` : ""}: ${quote}. Read it in the source.`} className={cn("group block w-full rounded-control py-1 text-left transition-colors hover:bg-surface-2", className)}>
      {body}
    </button>
  );
}

/**
 * A past reviewer's comment as they wrote it, behind a red rule, with who
 * wrote it and where under it. A button that opens the markup viewer when
 * `onOpen` is given.
 *
 * Args (props):
 *     text: The comment, e.g. "W5 not shown in window schedule. Provide schedule entry."
 *     who: E.g. "Certifier, Sample Building Surveying (made-up)".
 *     where: E.g. "Review of 3 Ridge Lane, A-501".
 *     size: "md" in lists and cards; "sm" inside a compact citation.
 */
export function CommentBlock({ text, who, where, onOpen, size = "md", clamp = false, className }: { text: string; who: string; where?: string | null; onOpen?: () => void; size?: "md" | "sm"; clamp?: boolean; className?: string }) {
  const small = size === "sm";
  const body = (
    <span className="flex min-w-0 items-start gap-2">
      <span className="min-w-0 flex-1 border-l-2 border-markup pl-3">
        <span className={cn("block text-ink [overflow-wrap:anywhere]", small ? "text-[14px] leading-[21px]" : "text-[16px] leading-6", clamp && "line-clamp-3")}>&ldquo;{text}&rdquo;</span>
        <span className={cn("mt-1 block text-muted", small ? "text-[13px] leading-5" : "text-[14px] leading-5")}>
          <span className="font-medium text-ink/80">{who}</span>
          {where ? <span className="block [overflow-wrap:anywhere]">{where}</span> : null}
        </span>
      </span>
      {onOpen ? (
        <span aria-hidden className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-control text-faint transition-colors group-hover:bg-surface group-hover:text-markup">
          <Icon.Target size={16} />
        </span>
      ) : null}
    </span>
  );
  if (!onOpen) return <span className={cn("block", className)}>{body}</span>;
  return (
    <button type="button" onClick={onOpen} aria-label={`${who} wrote: ${text}.${where ? ` ${where}.` : ""} Show the markup.`} className={cn("group block w-full rounded-control py-1.5 pr-1 text-left transition-colors hover:bg-surface-2", className)}>
      {body}
    </button>
  );
}
