"use client";
/**
 * The Past reviews tab of Company knowledge (docs/company-knowledge-v2.md
 * section 1): what the Company agent has learned from old reviews. Drop
 * marked-up PDFs, review letters, and RFI or comment registers; the agent
 * reads every comment, groups them into the problems reviewers keep
 * flagging, and learns how they word them.
 *
 * The main content is WHAT REVIEWERS KEEP FLAGGING (as reference 5's lessons
 * learned): one card per recurring problem, most comments first, with how
 * often and by whom it was raised, two example comments as the reviewers
 * wrote them (each opens the markup viewer), and the switch "Check for this
 * in every review". Below, the files, each with what was read from it.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api/client";
import { qk, useCompanyDocuments, useCompanyLearned, useReviewPatterns } from "@/lib/api/hooks";
import type { CompanyLibraryDocument, PastReviewLearnedDetail, ReviewPatternOut } from "@/lib/api/types";
import { AgentAvatar } from "@/components/agents/AgentAvatar";
import { Skeleton } from "@/components/dashboard/parts";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { useHealth } from "@/components/ui/notices";
import { cn, ErrorText, Switch } from "@/components/ui/primitives";
import { DropZone, FileRow, FileRowsSkeleton, useCompanyInvalidation } from "./Library";
import { commentsPhrase, isWorking, plural, splitByGroup, usedInPhrase } from "./library-model";
import { CommentBlock, KindIcon } from "./parts";
import { patternSwitch, raisedPhrase, shownExamples, sortPatterns, withPatternCheck } from "./patterns-model";
import { commentWhere, reviewerLine } from "./review-comments";

// ---------------------------------------------------------------------------
// One recurring problem
// ---------------------------------------------------------------------------

function PatternCheckSwitch({ pattern, workspaceId }: { pattern: ReviewPatternOut; workspaceId: string }) {
  const queryClient = useQueryClient();
  const invalidate = useCompanyInvalidation(workspaceId);
  const health = useHealth();
  const modelReady = health.data ? health.data.llm === "configured" : null;
  const state = patternSwitch(pattern.check, modelReady);
  const key = qk.reviewPatterns(workspaceId);
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => api.patchReviewPattern(pattern.id, { check_enabled: enabled }),
    onMutate: async (enabled) => {
      await queryClient.cancelQueries({ queryKey: key });
      const before = queryClient.getQueryData<ReviewPatternOut[]>(key);
      if (before) queryClient.setQueryData(key, withPatternCheck(before, pattern.id, enabled));
      return { before };
    },
    onError: (_e, _v, ctx) => {
      if (ctx?.before) queryClient.setQueryData(key, ctx.before);
    },
    onSuccess: (updated) => {
      if (updated?.id) queryClient.setQueryData<ReviewPatternOut[]>(key, (list) => list?.map((p) => (p.id === updated.id ? { ...p, ...updated } : p)));
    },
    onSettled: invalidate,
  });
  if (!state.available) return <p className="text-[14px] leading-snug text-muted">{state.note}</p>;
  return (
    <div>
      {/* A label around the switch: a click on the words moves it too. */}
      <label className="flex cursor-pointer items-start gap-3">
        <span className="flex h-6 items-center">
          <Switch checked={state.on} disabled={toggle.isPending} onChange={(on) => toggle.mutate(on)} label={`Check for this in every review: ${pattern.title}`} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[15px] leading-6 font-medium text-ink">Check for this in every review</span>
          <span className={cn("mt-0.5 flex gap-1.5 text-[14px] leading-snug", state.waitsForModel ? "text-warn" : "text-muted")}>
            {state.waitsForModel ? <Icon.Info size={15} className="mt-0.5 shrink-0" /> : null}
            <span>{state.note}</span>
          </span>
        </span>
      </label>
      <ErrorText className="mt-2">{toggle.error ? `${errorMessage(toggle.error)}. The switch was put back.` : null}</ErrorText>
    </div>
  );
}

/**
 * One recurring problem as a card (reference 5). Folded: the title, how often
 * and by whom it was raised, and the first comment fading out. Open: the AI
 * frame, what reviewers ask for, two comments as written, the files they come
 * from, and the switch.
 */
function PatternCard({ pattern, workspaceId, defaultOpen, onOpenComment }: { pattern: ReviewPatternOut; workspaceId: string; defaultOpen: boolean; onOpenComment: (commentId: string) => void }) {
  const [open, setOpen] = useState(defaultOpen);
  const examples = shownExamples(pattern.examples, 2);
  const on = !!pattern.check?.enabled;
  const panelId = `pattern-${pattern.id}`;
  return (
    <li id={`pattern-card-${pattern.id}`} className={cn("scroll-mt-4 overflow-hidden", open ? "ai-border rounded-card shadow-none" : "rounded-card border border-rule bg-surface")}>
      <button type="button" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen((o) => !o)} className="flex w-full items-start gap-3 px-5 pt-4 pb-1 text-left">
        <span className="min-w-0 flex-1">
          <span className="block text-[17px] leading-[25px] font-medium text-ink [overflow-wrap:anywhere]">{pattern.title}</span>
          <span className="mt-0.5 block text-[14px] leading-5 text-muted">{raisedPhrase(pattern)}</span>
        </span>
        {on && !open ? (
          <span className="mt-0.5 hidden h-6 shrink-0 items-center gap-1 rounded-full bg-ok-soft px-2.5 text-[13px] font-medium text-ok sm:inline-flex">
            <Icon.Check size={13} strokeWidth={2.25} />
            Checked
          </span>
        ) : null}
        <Icon.ChevronDown size={20} className={cn("mt-0.5 shrink-0 text-muted transition-transform", open && "rotate-180")} />
      </button>

      {!open ? (
        examples[0] ? (
          // The first comment, fading out, as the reference's folded lessons.
          <p className="line-clamp-2 px-5 pb-4 text-[16px] leading-6 text-muted [mask-image:linear-gradient(to_bottom,black_40%,transparent)] [overflow-wrap:anywhere]">&ldquo;{examples[0].text}&rdquo;</p>
        ) : (
          <div className="pb-3" />
        )
      ) : (
        <div id={panelId} className="px-5 pb-5">
          {pattern.description ? <p className="mt-2 text-[16px] leading-[26px] text-ink [overflow-wrap:anywhere]">{pattern.description}</p> : null}
          {examples.length ? (
            <div className="mt-4 rounded-control bg-surface-2 px-3 py-3">
              <p className="px-1 text-[16px] font-medium text-ink">As reviewers wrote it</p>
              <ul className="mt-1.5 space-y-1">
                {examples.map((c) => (
                  <li key={c.id}>
                    <CommentBlock text={c.text} who={reviewerLine(c)} where={commentWhere(c)} onOpen={() => onOpenComment(c.id)} className="px-1" />
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {pattern.documents.length ? (
            <p className="mt-3 text-[14px] leading-5 text-muted">
              From {pattern.documents.map((d) => d.file_name).join(", ")}
            </p>
          ) : null}
          <div className="mt-4 border-t border-rule pt-4">
            <PatternCheckSwitch pattern={pattern} workspaceId={workspaceId} />
          </div>
        </div>
      )}
    </li>
  );
}

/** WHAT REVIEWERS KEEP FLAGGING: the recurring problems, most comments first. */
function PatternsSection({ workspaceId, poll, commentTotal, fileCount, onOpenComment }: { workspaceId: string; poll: boolean; commentTotal: number; fileCount: number; onOpenComment: (id: string) => void }) {
  const patterns = useReviewPatterns(workspaceId, poll);
  const list = useMemo(() => sortPatterns(patterns.data), [patterns.data]);
  const checked = list.filter((p) => p.check?.enabled).length;

  return (
    <section aria-labelledby="flagging-title" className="mt-10">
      <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <h2 id="flagging-title" className="label-caps text-[13px]">
          What reviewers keep flagging
        </h2>
        {list.length ? (
          <span className="text-[14px] text-muted tabular-nums">
            {plural(list.length, "problem")}, {checked} checked in every review
          </span>
        ) : null}
      </div>
      {commentTotal ? (
        <p className="mt-2 flex items-center gap-2 text-[15px] leading-snug text-muted">
          <AgentAvatar id="company-assistant" size={20} labelled={false} />
          <span>
            <span className="font-medium text-ink">Company agent</span> learned these from {plural(commentTotal, "comment")} in {plural(fileCount, "file")}. It looks for them on every new set and writes its issues the way these reviewers do.
          </span>
        </p>
      ) : null}

      {patterns.isPending ? (
        <div aria-busy="true" aria-label="Loading what reviewers flag" className="mt-4 space-y-3">
          {[0, 1, 2].map((i) => (
            <div key={i} className="rounded-card border border-rule px-5 py-4">
              <Skeleton className="h-4 w-1/2" />
              <Skeleton className="mt-3 h-3 w-1/3" />
              <Skeleton className="mt-3 h-3 w-full" />
            </div>
          ))}
        </div>
      ) : patterns.isError ? (
        <ErrorText className="mt-4">{errorMessage(patterns.error)}. What reviewers flag could not be loaded; check that the API is running, then reload.</ErrorText>
      ) : list.length ? (
        <ul className="mt-4 space-y-3">
          {list.map((p, i) => (
            <PatternCard key={p.id} pattern={p} workspaceId={workspaceId} defaultOpen={i === 0} onOpenComment={onOpenComment} />
          ))}
        </ul>
      ) : (
        <p className="mt-4 rounded-card border border-dashed border-rule-strong px-5 py-4 text-[15px] leading-relaxed text-muted">
          {poll ? "Reading the comments. The problems they share appear here as they are found." : "No recurring problem yet. A problem shows here once the comments read from your files share it; one comment on its own is still searchable and cited."}
        </p>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// The comments of one file
// ---------------------------------------------------------------------------

const FOLDED_COMMENTS = 8;

function CommentsList({ doc, onOpenComment }: { doc: CompanyLibraryDocument; onOpenComment: (id: string) => void }) {
  const learned = useCompanyLearned(doc.id, doc.processed_at ?? doc.status);
  const [all, setAll] = useState(false);
  const comments = (learned.data as PastReviewLearnedDetail | undefined)?.comments ?? [];
  if (learned.isPending) {
    return (
      <div aria-busy="true" aria-label="Loading the comments" className="space-y-3">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-10 w-full" />
        ))}
      </div>
    );
  }
  if (learned.isError) return <ErrorText>{errorMessage(learned.error)}. The comments could not be loaded.</ErrorText>;
  if (!comments.length) return <p className="text-[15px] leading-relaxed text-muted">No comments were read from this file. Markups need text (a comment, a callout, a note); a letter needs numbered or bulleted items; a register needs a column named like Comment, Issue or RFI.</p>;
  const shown = all ? comments : comments.slice(0, FOLDED_COMMENTS);
  return (
    <div>
      <ul className="space-y-1">
        {shown.map((c) => (
          <li key={c.id}>
            <CommentBlock text={c.text} who={reviewerLine(c)} where={[c.sheet_number, c.number ? `comment ${c.number}` : null].filter(Boolean).join(", ") || null} onOpen={() => onOpenComment(c.id)} clamp />
          </li>
        ))}
      </ul>
      {comments.length > FOLDED_COMMENTS ? (
        <button type="button" aria-expanded={all} onClick={() => setAll((v) => !v)} className="mt-2 -ml-2 h-9 rounded-control px-2 text-[14px] font-medium text-muted transition-colors hover:bg-sunken hover:text-ink">
          {all ? "Show fewer" : `Show all ${comments.length}`}
        </button>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Nothing yet
// ---------------------------------------------------------------------------

const EXAMPLES: { kind: string; title: string; example: string }[] = [
  { kind: "past_review", title: "Marked-up PDF sets", example: "A certifier's, engineer's, builder's or client's markups from Bluebeam or Acrobat: clouds, boxes, callouts and their comments." },
  { kind: "specification", title: "Review letters", example: "A request for information with numbered items, e.g. “3. Provide waterproofing note to wet areas (AS 3740).”" },
  { kind: "spreadsheet", title: "RFI and comment registers", example: "An Excel or CSV log with columns such as No., Sheet, From, Comment, Response, Status." },
];

function EmptyPastReviews() {
  return (
    <section aria-labelledby="empty-reviews-title" className="mt-10">
      <h2 id="empty-reviews-title" className="label-caps">
        What to add
      </h2>
      <p className="mt-2 max-w-[68ch] text-[16px] leading-relaxed text-muted">The comments you had back on earlier jobs. The Company agent reads every one, finds the problems reviewers keep flagging and how they word them, then checks new sets for the same problems and cites the comment that raised each one before.</p>
      <ul className="mt-6 grid gap-4 md:grid-cols-3">
        {EXAMPLES.map((k) => (
          <li key={k.title} className="flex gap-4 rounded-card border border-rule bg-surface px-5 py-4 md:flex-col md:gap-3">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-control bg-sunken text-muted">
              <KindIcon kind={k.kind} size={20} />
            </span>
            <span className="min-w-0">
              <span className="block text-[16px] leading-6 font-semibold text-ink">{k.title}</span>
              <span className="mt-1 block text-[15px] leading-snug text-muted">{k.example}</span>
            </span>
          </li>
        ))}
      </ul>
      <p className="mt-4 text-[14px] leading-snug text-muted">Certifiers can load the reviews they wrote; architects and drafters can load the comments they received, to catch them before the next submission.</p>
    </section>
  );
}

// ---------------------------------------------------------------------------
// The tab
// ---------------------------------------------------------------------------

export function PastReviewsTab({ workspaceId, onOpenComment }: { workspaceId: string; onOpenComment: (commentId: string) => void }) {
  const queryClient = useQueryClient();
  const docs = useCompanyDocuments(workspaceId);
  const list = splitByGroup(docs.data).past_reviews;
  const working = list.filter(isWorking).length;
  const ready = list.filter((d) => d.status === "ready");
  const commentTotal = ready.reduce((n, d) => n + (d.learned && "comments_read" in d.learned ? d.learned.comments_read : 0), 0);

  // When a file finishes, the problems it adds to are fetched again.
  const wasWorking = useRef(working);
  useEffect(() => {
    if (wasWorking.current > working) void queryClient.invalidateQueries({ queryKey: qk.reviewPatterns(workspaceId) });
    wasWorking.current = working;
  }, [working, queryClient, workspaceId]);

  return (
    <div>
      <DropZone workspaceId={workspaceId} group="past_reviews" compact={list.length > 0} />

      {docs.isPending ? (
        <FileRowsSkeleton />
      ) : docs.isError ? (
        <ErrorText className="mt-8">{errorMessage(docs.error)}. The past reviews could not be loaded; check that the API is running, then reload.</ErrorText>
      ) : !list.length ? (
        <EmptyPastReviews />
      ) : (
        <>
          <PatternsSection workspaceId={workspaceId} poll={working > 0} commentTotal={commentTotal} fileCount={ready.length} onOpenComment={onOpenComment} />

          <section aria-labelledby="review-files" className="mt-12">
            <div className="flex min-h-8 items-center justify-between gap-3">
              <h2 id="review-files" className="label-caps">
                Past review files
              </h2>
              <span className="text-[14px] text-muted tabular-nums" aria-live="polite">
                {working ? `${working} being read, ` : ""}
                {list.length} {list.length === 1 ? "file" : "files"}
              </span>
            </div>
            <ul className="mt-2 rounded-float border border-rule bg-surface">
              {list.map((d) => {
                const read = d.learned && "comments_read" in d.learned ? d.learned.comments_read : 0;
                return (
                  <FileRow
                    key={d.id}
                    doc={d}
                    workspaceId={workspaceId}
                    facts={[commentsPhrase(d), usedInPhrase(d)].filter((x): x is string => !!x)}
                    more={read ? { label: read === 1 ? "Show the comment" : `Show the ${read} comments`, content: <CommentsList doc={d} onOpenComment={onOpenComment} /> } : null}
                  />
                );
              })}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
