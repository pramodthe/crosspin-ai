"use client";
/**
 * One search result: what kind of source it is, its title, where it comes
 * from, a snippet with the matched words marked, how it was found in plain
 * words, and for a hit found by following links, the path that led to it.
 * A requirement passage reads as a quote behind a grey rule; a past review
 * comment as the reviewer wrote it, behind the markup red, with who wrote it
 * and on which sheet; it opens the markup viewer.
 */
import type { ReactNode } from "react";
import type { KnowledgeHit, KnowledgePathStep, KnowledgeSourceKind } from "@/lib/api/types";
import { Icon } from "@/components/ui/icons";
import { Tooltip } from "@/components/ui/overlays";
import { cn } from "@/components/ui/primitives";
import { companyCitation } from "@/components/company/citation-model";
import { hitTarget, hitTitle, hitWhere, markTerms, pathParts, pathText, SOURCE_LABEL, targetVerb, VIA_DETAIL, VIA_LABEL } from "./knowledge-utils";

const SOURCE_ICON: Record<KnowledgeSourceKind, (size: number) => ReactNode> = {
  element: (size) => <Icon.Tag size={size} />,
  company_document: (size) => <Icon.File size={size} />,
  issue: (size) => <Icon.Issues size={size} />,
  lesson: (size) => <Icon.Lesson size={size} />,
  company_entity: (size) => <Icon.File size={size} />,
  review_comment: (size) => <Icon.Comment size={size} />,
};

/** The icon for a kind of source, e.g. a tag for something read from a drawing. */
export function SourceIcon({ kind, size = 16 }: { kind: KnowledgeSourceKind; size?: number }) {
  return <>{(SOURCE_ICON[kind] ?? SOURCE_ICON.element)(size)}</>;
}

/** A snippet with the words that match the question marked. */
export function Snippet({ text, query, className }: { text: string; query: string; className?: string }) {
  return (
    <p className={cn("[overflow-wrap:anywhere]", className)}>
      {markTerms(text, query).map((part, i) =>
        part.match ? (
          <mark key={i} className="rounded-[3px] bg-accent-soft px-0.5 font-medium text-ink">
            {part.text}
          </mark>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </p>
  );
}

/**
 * The path of a graph hit, written out: each node in a small box, each
 * relation between them with an arrow pointing the way it runs.
 */
export function PathLine({ path, className }: { path: KnowledgePathStep[]; className?: string }) {
  const parts = pathParts(path);
  if (!parts.length) return null;
  return (
    <p role="img" aria-label={`Path: ${pathText(path)}`} className={cn("flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[13px] leading-6", className)}>
      {parts.map((part, i) =>
        part.kind === "node" ? (
          <span key={i} className="rounded-[6px] bg-sunken px-2 text-ink [overflow-wrap:anywhere]">
            {part.label}
          </span>
        ) : part.kind === "relation" ? (
          <span key={i} className="inline-flex items-center gap-1 whitespace-nowrap text-muted">
            {part.forward ? null : <Icon.ArrowRight size={13} className="rotate-180 text-faint" />}
            {part.label}
            {part.forward ? <Icon.ArrowRight size={13} className="text-faint" /> : null}
          </span>
        ) : (
          <span key={i} aria-hidden className="text-faint">
            and
          </span>
        ),
      )}
    </p>
  );
}

export interface HitCardProps {
  hit: KnowledgeHit;
  /** What was asked, for marking the matched words. */
  query: string;
  onOpen: (hit: KnowledgeHit) => void;
  /** False inside one project, where naming the project on every result is noise. */
  showProject?: boolean;
  /** Tighter, for the panel beside the canvas. */
  compact?: boolean;
}

export function HitCard({ hit, query, onOpen, showProject = true, compact = false }: HitCardProps) {
  const target = hitTarget(hit);
  const where = hitWhere(hit, showProject);
  // A company passage reads as a quote from its file; a past review comment as the reviewer wrote it.
  const company = companyCitation(hit);
  const comment = company?.kind === "review_comment";
  const quoted = company ? (company.kind === "review_comment" ? company.text : company.quote) : null;
  const snippet = quoted ?? hit.text;
  const title = company?.kind === "requirement" && hit.source_kind === "company_entity" ? (company.title ?? hit.title) : hitTitle(hit);
  return (
    <li>
      <button
        type="button"
        disabled={!target}
        onClick={() => onOpen(hit)}
        aria-label={`${SOURCE_LABEL[hit.source_kind]}: ${title}. ${targetVerb(target)}.`}
        className={cn(
          "group flex w-full gap-3.5 text-left transition-[background-color,border-color,box-shadow] enabled:hover:bg-surface-2 disabled:cursor-default",
          compact ? "rounded-control px-2.5 py-3" : "rounded-card border border-rule bg-surface px-5 py-4 enabled:hover:border-rule-strong enabled:hover:bg-surface enabled:hover:shadow-float",
        )}
      >
        <span className={cn("flex shrink-0 items-center justify-center rounded-control bg-sunken text-muted", compact ? "mt-0.5 size-8" : "size-10")}>
          <SourceIcon kind={hit.source_kind} size={compact ? 16 : 20} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-start justify-between gap-3">
            <span className={cn("min-w-0 font-semibold text-ink [overflow-wrap:anywhere]", compact ? "line-clamp-2 text-[15px] leading-[22px]" : "text-[18px] leading-[26px]")}>{title}</span>
            {target && !compact ? (
              <span className="mt-1 hidden shrink-0 items-center gap-1 text-[14px] font-medium text-accent opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100 sm:inline-flex">
                {targetVerb(target)}
                <Icon.ArrowRight size={16} />
              </span>
            ) : null}
          </span>
          <span className={cn("mt-0.5 block text-muted", compact ? "text-[13px] leading-5" : "text-[14px] leading-5")}>{[SOURCE_LABEL[hit.source_kind], ...where].join(", ")}</span>
          {snippet ? (
            <Snippet
              text={quoted ? `“${snippet.trim()}”` : snippet}
              query={query}
              className={cn("mt-2 text-ink", quoted && (comment ? "border-l-2 border-markup pl-3" : "border-l-2 border-rule-strong pl-3"), compact ? "line-clamp-3 text-[14px] leading-snug text-muted" : "line-clamp-4 text-[16px] leading-relaxed")}
            />
          ) : null}
          {hit.path.length ? <PathLine path={hit.path} className="mt-2.5" /> : null}
          <Tooltip label={VIA_DETAIL[hit.via]}>
            <span className="mt-2.5 inline-flex items-center gap-1.5 text-[13px] leading-4 text-muted">
              {hit.via === "graph" ? <Icon.Link size={14} /> : <Icon.Search size={14} />}
              {VIA_LABEL[hit.via] ?? "Matched"}
            </span>
          </Tooltip>
        </span>
      </button>
    </li>
  );
}
