"use client";
/**
 * Lessons learned (reference 5): what the practice's resolved, dismissed and
 * recurring issues add up to. "Find lessons" asks the server to draw new ones from the
 * issues; each new lesson is a proposal a person accepts, edits or archives,
 * and an accepted lesson can be turned into a rule so the next review checks
 * for it.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { api } from "@/lib/api/client";
import { qk, useLessons, type KnowledgeScope } from "@/lib/api/hooks";
import type { LessonOut, RuleOut } from "@/lib/api/types";
import { ErrorPanel, Skeleton } from "@/components/dashboard/parts";
import { formatDay } from "@/components/panels/project-utils";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { Button, cn, ErrorText, Input, Label, Textarea } from "@/components/ui/primitives";

/** Order lessons for display: new proposals first, then accepted, then archived; newest change first within each. Returns a new array. */
export function sortLessons(lessons: LessonOut[]): LessonOut[] {
  const rank: Record<LessonOut["status"], number> = { new: 0, accepted: 1, archived: 2 };
  return lessons.slice().sort((a, b) => rank[a.status] - rank[b.status] || (b.updated_at ?? "").localeCompare(a.updated_at ?? ""));
}

function useLessonInvalidation() {
  const queryClient = useQueryClient();
  return (projectId?: string | null) => {
    void queryClient.invalidateQueries({ queryKey: qk.allLessons() });
    void queryClient.invalidateQueries({ queryKey: ["knowledgeStats"] });
    void queryClient.invalidateQueries({ queryKey: qk.dashboards() });
    if (projectId) {
      void queryClient.invalidateQueries({ queryKey: qk.ruleLists(projectId) });
      void queryClient.invalidateQueries({ queryKey: qk.agents(projectId) });
    }
  };
}

function EditLesson({ lesson, onDone }: { lesson: LessonOut; onDone: () => void }) {
  const invalidate = useLessonInvalidation();
  const [title, setTitle] = useState(lesson.title);
  const [body, setBody] = useState(lesson.body);
  const [takeaways, setTakeaways] = useState(lesson.takeaways.join("\n"));
  const save = useMutation({
    mutationFn: () =>
      api.patchLesson(lesson.id, {
        title: title.trim(),
        body: body.trim(),
        takeaways: takeaways
          .split("\n")
          .map((t) => t.trim())
          .filter(Boolean),
      }),
    onSuccess: () => {
      invalidate();
      onDone();
    },
  });
  const id = `lesson-edit-${lesson.id}`;
  return (
    <form
      className="mt-1"
      onSubmit={(e) => {
        e.preventDefault();
        if (title.trim()) save.mutate();
      }}
    >
      <Label htmlFor={`${id}-title`}>Title</Label>
      <Input id={`${id}-title`} value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} />
      <Label htmlFor={`${id}-body`} className="mt-3">
        What happened
      </Label>
      <Textarea id={`${id}-body`} rows={4} value={body} onChange={(e) => setBody(e.target.value)} maxLength={2000} />
      <Label htmlFor={`${id}-takeaways`} className="mt-3">
        Takeaways, one per line
      </Label>
      <Textarea id={`${id}-takeaways`} rows={3} value={takeaways} onChange={(e) => setTakeaways(e.target.value)} maxLength={1200} />
      <ErrorText className="mt-2">{save.error ? errorMessage(save.error) : null}</ErrorText>
      <div className="mt-3 flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" size="sm" variant="primary" busy={save.isPending} disabled={!title.trim()}>
          Save changes
        </Button>
      </div>
    </form>
  );
}

/**
 * One lesson as a card (reference 5). Folded: the title, a "New" pill on a
 * proposal, and two faded lines of what happened. Open: the AI frame, the
 * whole text, a grey "Key takeaways" box, the documents it quotes, and the
 * actions (accept, turn into a rule, edit, archive or restore).
 */
function LessonCard({ lesson, showProject, defaultOpen }: { lesson: LessonOut; showProject: boolean; defaultOpen: boolean }) {
  const invalidate = useLessonInvalidation();
  const [open, setOpen] = useState(defaultOpen);
  const [editing, setEditing] = useState(false);
  const [rule, setRule] = useState<RuleOut | null>(null);
  const setStatus = useMutation({
    mutationFn: (status: LessonOut["status"]) => api.patchLesson(lesson.id, { status }),
    onSuccess: () => invalidate(),
  });
  const toRule = useMutation({
    mutationFn: () => api.lessonToRule(lesson.id),
    onSuccess: (r) => {
      setRule(r);
      invalidate(lesson.project_id);
    },
  });
  const isNew = lesson.status === "new";
  const archived = lesson.status === "archived";
  const error = setStatus.error ?? toRule.error;
  const from = [
    showProject ? lesson.project_name : null,
    lesson.issue_numbers.length ? `From ${lesson.issue_numbers.length === 1 ? "issue" : "issues"} ${lesson.issue_numbers.slice(0, 8).join(", ")}${lesson.issue_numbers.length > 8 ? " and more" : ""}` : null,
    formatDay(lesson.updated_at || lesson.created_at),
  ].filter(Boolean);

  return (
    <li id={`lesson-${lesson.id}`} className={cn("scroll-mt-4 overflow-hidden outline-none", open ? "ai-border rounded-card shadow-none" : "rounded-card border border-rule bg-surface", archived && !open && "opacity-70")}>
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="flex w-full items-start gap-3 px-5 pt-4 pb-1 text-left">
        <span className="min-w-0 flex-1 text-[17px] leading-[25px] font-medium text-ink [overflow-wrap:anywhere]">{lesson.title}</span>
        {isNew ? <span className="mt-0.5 inline-flex h-6 shrink-0 items-center rounded-full bg-accent-soft px-2.5 text-[13px] font-medium text-accent">New</span> : null}
        {archived ? <span className="mt-0.5 inline-flex h-6 shrink-0 items-center rounded-full bg-sunken px-2.5 text-[13px] font-medium text-muted">Archived</span> : null}
        <Icon.ChevronDown size={20} className={cn("mt-0.5 shrink-0 text-muted transition-transform", open && "rotate-180")} />
      </button>

      {!open ? (
        // Two lines of what happened, fading out, as in the reference.
        <p className="line-clamp-2 px-5 pb-4 text-[16px] leading-6 text-muted [mask-image:linear-gradient(to_bottom,black_40%,transparent)] [overflow-wrap:anywhere]">{lesson.body || lesson.takeaways.join(" ")}</p>
      ) : editing ? (
        <div className="px-5 pb-5">
          <EditLesson lesson={lesson} onDone={() => setEditing(false)} />
        </div>
      ) : (
        <div className="px-5 pb-5">
          {from.length ? <p className="text-[14px] leading-5 text-muted">{from.join(", ")}</p> : null}
          {lesson.body ? <p className="mt-2.5 text-[16px] leading-[26px] whitespace-pre-line text-ink [overflow-wrap:anywhere]">{lesson.body}</p> : null}
          {lesson.source_documents.length ? (
            <p className="mt-2.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[15px] text-muted">
              Quotes
              {lesson.source_documents.map((d) => (
                <a key={d.id} href={d.file_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 font-medium text-accent hover:underline">
                  <span className="max-w-[220px] truncate">{d.file_name}</span>
                  <span aria-hidden className="rounded-[4px] bg-danger-soft px-1 text-[10px] leading-4 font-bold text-danger">
                    PDF
                  </span>
                </a>
              ))}
            </p>
          ) : null}
          {lesson.takeaways.length ? (
            <div className="mt-4 rounded-control bg-surface-2 px-4 py-3.5">
              <p className="text-[16px] font-medium text-ink">Key takeaways</p>
              <ul className="mt-2 list-disc space-y-1.5 pl-5 marker:text-muted">
                {lesson.takeaways.map((t, i) => (
                  <li key={i} className="text-[15px] leading-[23px] text-ink [overflow-wrap:anywhere]">
                    {t}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {rule ? (
            <p className="mt-3 flex gap-2 rounded-control bg-ok-soft px-3.5 py-2.5 text-[14px] leading-snug text-ok">
              <Icon.Check size={16} className="mt-0.5 shrink-0" strokeWidth={2.25} />
              <span className="min-w-0">Added as a rule to confirm: &ldquo;{rule.text}&rdquo; Confirm it in the project&rsquo;s Checklist before reviews use it.</span>
            </p>
          ) : null}
          <ErrorText className="mt-3">{error ? errorMessage(error) : null}</ErrorText>

          <div className="mt-4 flex flex-wrap items-center gap-2">
            {isNew ? (
              <Button size="sm" variant="primary" busy={setStatus.isPending && setStatus.variables === "accepted"} onClick={() => setStatus.mutate("accepted")}>
                Accept
              </Button>
            ) : null}
            {archived ? (
              <Button size="sm" busy={setStatus.isPending} onClick={() => setStatus.mutate("accepted")}>
                Restore
              </Button>
            ) : (
              <>
                <Button size="sm" busy={toRule.isPending} disabled={!!rule} onClick={() => toRule.mutate()}>
                  <Icon.Rule size={16} />
                  Turn into a rule
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
                  Edit
                </Button>
                <Button size="sm" variant="ghost" busy={setStatus.isPending && setStatus.variables === "archived"} onClick={() => setStatus.mutate("archived")}>
                  Archive
                </Button>
              </>
            )}
          </div>
        </div>
      )}
    </li>
  );
}

export interface LessonsSectionProps {
  scope: KnowledgeScope;
  /** The projects "Find lessons" looks through: the one project, or every project of the workspace. */
  projectIds: string[];
  /** False inside one project. */
  showProject?: boolean;
  /** The panel beside the drawing (a smaller label); the page uses the same cards. */
  compact?: boolean;
  className?: string;
}

/**
 * Lessons learned (reference 5): the uppercase label with Find lessons, then
 * the lessons as cards, proposals first. The first proposal starts open.
 */
export function LessonsSection({ scope, projectIds, showProject = true, compact = false, className }: LessonsSectionProps) {
  const lessons = useLessons(scope);
  const invalidate = useLessonInvalidation();
  const [showArchived, setShowArchived] = useState(false);
  const [found, setFound] = useState<string | null>(null);

  const find = useMutation({
    mutationFn: async () => {
      // One project at a time, so a slow model is not asked for everything at once.
      let proposed = 0;
      let failed: unknown = null;
      for (const id of projectIds.slice(0, 12)) {
        try {
          proposed += (await api.generateLessons(id)).length;
        } catch (err) {
          failed = err;
        }
      }
      if (failed && !proposed) throw failed;
      return proposed;
    },
    onMutate: () => setFound(null),
    onSuccess: (n) => {
      setFound(n ? `${n} new ${n === 1 ? "lesson" : "lessons"} proposed. Read ${n === 1 ? "it" : "them"}, then accept or archive.` : "No new lessons. Lessons come from issues that were resolved or dismissed, or that keep coming back.");
      invalidate();
    },
  });

  const all = useMemo(() => sortLessons(lessons.data ?? []), [lessons.data]);
  const current = all.filter((l) => l.status !== "archived");
  const archivedCount = all.length - current.length;
  const shown = showArchived ? all : current;
  const newCount = all.filter((l) => l.status === "new").length;

  return (
    <section aria-label="Lessons learned" className={className}>
      <div className="flex min-h-9 flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <h3 className={cn("label-caps", !compact && "text-[13px]")}>
          Lessons learned{newCount ? <span className="ml-2 text-accent normal-case tracking-normal">{newCount} new</span> : null}
        </h3>
        <Button size="sm" variant="ghost" busy={find.isPending} disabled={!projectIds.length} onClick={() => find.mutate()} title={projectIds.length ? undefined : "There is no project to look through yet"} className="-mr-2 text-accent hover:text-accent">
          {find.isPending ? null : <Icon.Spark size={16} />}
          Find lessons
        </Button>
      </div>
      {found ? <p className="mt-2 rounded-control bg-surface-2 px-3.5 py-2.5 text-[14px] leading-snug text-ink">{found}</p> : null}
      <ErrorText className="mt-2">{find.error ? `${errorMessage(find.error)}. No lessons were proposed.` : null}</ErrorText>

      {lessons.isPending ? (
        <div aria-busy="true" aria-label="Loading lessons" className="mt-3 space-y-3">
          {[0, 1].map((i) => (
            <div key={i} className="rounded-card border border-rule px-5 py-4">
              <Skeleton className="h-4 w-1/2" />
              <Skeleton className="mt-3 h-3 w-full" />
              <Skeleton className="mt-1.5 h-3 w-3/4" />
            </div>
          ))}
        </div>
      ) : lessons.isError ? (
        compact ? <ErrorText className="mt-3">{errorMessage(lessons.error)}. Check that the API is running, then reload.</ErrorText> : <ErrorPanel className="mt-3" what="The lessons" error={lessons.error} onRetry={() => lessons.refetch()} />
      ) : shown.length ? (
        <ul className="mt-3 space-y-3">
          {shown.map((l, i) => (
            <LessonCard key={l.id} lesson={l} showProject={showProject} defaultOpen={i === 0 && l.status === "new"} />
          ))}
        </ul>
      ) : (
        <p className="mt-3 rounded-card border border-dashed border-rule-strong px-5 py-4 text-[15px] leading-relaxed text-muted">
          No lessons yet. Once issues have been resolved or dismissed, press Find lessons: it groups them by rule and proposes what to remember next time. Each proposal waits here for you to accept or archive it.
        </p>
      )}
      {archivedCount ? (
        <button type="button" aria-expanded={showArchived} onClick={() => setShowArchived((v) => !v)} className="mt-2 -ml-2 h-9 rounded-control px-2 text-[14px] font-medium text-muted transition-colors hover:bg-sunken hover:text-ink">
          {showArchived ? "Hide archived lessons" : `Show ${archivedCount} archived ${archivedCount === 1 ? "lesson" : "lessons"}`}
        </button>
      ) : null}
    </section>
  );
}
