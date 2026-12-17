"use client";
/**
 * Company citations as the issue cards and the chat show them
 * (docs/company-knowledge-v2.md section 1, "In a project"):
 *
 * - RAISED BEFORE: past reviewers' comments on the same problem, as they
 *   wrote them, with who wrote them (role and name) and where (project and
 *   sheet). Each opens the markup viewer at that comment.
 * - REQUIREMENTS: lines quoted from requirement documents, with where they
 *   come from. Each opens the source at that line.
 *
 * A citation's evidence is its quote; nothing here is labelled confirmed or
 * not.
 */
import { useState } from "react";
import { cn } from "@/components/ui/primitives";
import { citationPlace, splitCitations, type CompanyCitation, type RaisedBeforeCitation, type RequirementCitation } from "./citation-model";
import { MarkupViewer } from "./MarkupViewer";
import { CommentBlock, QuoteBlock } from "./parts";
import { commentWhere, reviewerLine } from "./review-comments";
import { SourceReader, type SourceRef } from "./SourceReader";

/** The words a "Raised before" citation shows: the comment, who wrote it, and where. */
export function raisedBeforeWords(c: RaisedBeforeCitation): { text: string; who: string; where: string } {
  return {
    text: c.text ?? "",
    who: reviewerLine({ reviewer: c.reviewer, reviewer_role: c.reviewerRole }),
    where: commentWhere({ project_name: c.projectName, sheet_number: c.sheetNumber }),
  };
}

function MoreButton({ all, extra, onClick }: { all: boolean; extra: number; onClick: () => void }) {
  return (
    <button type="button" aria-expanded={all} onClick={onClick} className="mt-1 -ml-1 h-8 rounded-control px-1 text-compact font-medium text-muted transition-colors hover:text-ink">
      {all ? "Show fewer" : `Show ${extra} more`}
    </button>
  );
}

/** Past reviewers' comments on the same problem; each opens the markup viewer. */
export function RaisedBeforeList({ citations, onOpen, max = 2, className }: { citations: RaisedBeforeCitation[]; onOpen: (commentId: string) => void; max?: number; className?: string }) {
  const [all, setAll] = useState(false);
  if (!citations.length) return null;
  const shown = all ? citations : citations.slice(0, max);
  return (
    <div className={className}>
      <ul className="space-y-1">
        {shown.map((c, i) => {
          const w = raisedBeforeWords(c);
          return (
            <li key={`${c.commentId ?? i}-${i}`}>
              <CommentBlock text={w.text} who={w.who} where={w.where || null} size="sm" onOpen={c.commentId ? () => onOpen(c.commentId as string) : undefined} />
            </li>
          );
        })}
      </ul>
      {citations.length > max ? <MoreButton all={all} extra={citations.length - max} onClick={() => setAll((v) => !v)} /> : null}
    </div>
  );
}

/** Lines quoted from requirement documents; each opens the source at that line. */
export function RequirementList({ citations, onRead, max = 2, className }: { citations: RequirementCitation[]; onRead: (s: SourceRef) => void; max?: number; className?: string }) {
  const [all, setAll] = useState(false);
  if (!citations.length) return null;
  const shown = all ? citations : citations.slice(0, max);
  return (
    <div className={className}>
      <ul className="space-y-1.5">
        {shown.map((c, i) => {
          const place = citationPlace(c);
          const open = c.documentId ? () => onRead({ documentId: c.documentId as string, page: c.page, line: c.line, quote: c.quote, fileName: c.fileName }) : undefined;
          return (
            <li key={`${c.documentId}-${c.page}-${c.line}-${i}`}>
              {c.title ? <p className="text-secondary leading-5 font-medium text-ink [overflow-wrap:anywhere]">{c.title}</p> : null}
              {c.quote ? (
                <QuoteBlock quote={c.quote} place={place} fileName={c.fileName} onOpen={open} clamp className={cn("-ml-1 px-1", c.title && "mt-0.5")} />
              ) : open ? (
                <button type="button" onClick={open} className="text-secondary font-medium text-accent hover:underline">
                  {place}
                </button>
              ) : (
                <p className="text-secondary text-muted">{place}</p>
              )}
            </li>
          );
        })}
      </ul>
      {citations.length > max ? <MoreButton all={all} extra={citations.length - max} onClick={() => setAll((v) => !v)} /> : null}
    </div>
  );
}

/**
 * Both sections for one issue or one reply: RAISED BEFORE, then
 * REQUIREMENTS, each left out when empty. Owns the markup viewer and the
 * source reader they open.
 */
export function CompanyCitationSections({ citations, max = 2, className }: { citations: CompanyCitation[]; max?: number; className?: string }) {
  const [comment, setComment] = useState<string | null>(null);
  const [source, setSource] = useState<SourceRef | null>(null);
  const { raisedBefore, requirements } = splitCitations(citations);
  if (!raisedBefore.length && !requirements.length) return null;
  return (
    <div className={cn("space-y-4", className)}>
      {raisedBefore.length ? (
        <section aria-label="Raised before">
          <h4 className="label-caps">Raised before</h4>
          <RaisedBeforeList citations={raisedBefore} onOpen={setComment} max={max} className="mt-1.5" />
        </section>
      ) : null}
      {requirements.length ? (
        <section aria-label="Requirements">
          <h4 className="label-caps">Requirements</h4>
          <RequirementList citations={requirements} onRead={setSource} max={max} className="mt-1.5" />
        </section>
      ) : null}
      <MarkupViewer commentId={comment} onClose={() => setComment(null)} />
      <SourceReader source={source} onClose={() => setSource(null)} />
    </div>
  );
}
