"use client";
/**
 * Company knowledge (docs/company-knowledge-v2.md section 1): what the
 * Company agent follows, and what it has learned from past reviews. A
 * workspace is the company; everything here applies to every project of the
 * workspace unless a project switches a file off.
 *
 * Four tabs, kept in the address (`?tab=`): Requirements (requirement
 * documents and their checks), Past reviews (what reviewers keep flagging,
 * and the files it was learned from), Search and Lessons. Links to part 1's
 * tabs (library, graph, review) open Requirements. `?comment=` opens a past
 * review comment in the markup viewer. Opened from a project (`?project=`),
 * the page keeps the project's navigation and Search and Lessons start
 * filtered to it.
 */
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useCompanyDocuments, useWorkspace, type KnowledgeScope } from "@/lib/api/hooks";
import { PageFrame, PageTitle } from "@/components/dashboard/page-frame";
import { AppHeader } from "@/components/shell";
import { splitByGroup } from "@/components/company/library-model";
import { MarkupViewer } from "@/components/company/MarkupViewer";
import { PastReviewsTab } from "@/components/company/PastReviewsTab";
import { RequirementsTab } from "@/components/company/RequirementsTab";
import { SourceReader, type SourceRef } from "@/components/company/SourceReader";
import { IndexStats } from "@/components/knowledge/IndexStats";
import { KnowledgeSearch } from "@/components/knowledge/KnowledgeSearch";
import { canvasHref, type OpenTarget } from "@/components/knowledge/knowledge-utils";
import { LessonsSection } from "@/components/knowledge/Lessons";
import { scrollToLesson } from "@/components/knowledge/open-target";
import { Icon } from "@/components/ui/icons";
import { cn, SegmentedControl } from "@/components/ui/primitives";
import { StandingNotice } from "@/components/ui/notices";
import { WorkspaceProblem } from "../home";
import { KNOWLEDGE_TAB_LABEL, KNOWLEDGE_TABS, knowledgeAddress, type KnowledgeTab } from "./tabs";

const DEMO_QUESTIONS = ["what does the certifier flag about schedules", "waterproofing to wet areas", "lintel over W3"];
const GENERAL_QUESTIONS = ["window schedule", "wet area waterproofing", "revision in the title block"];

/** Write the open tab into the address without a reload, so a link or a refresh lands in the same place. */
function writeAddress(tab: KnowledgeTab) {
  window.history.replaceState(window.history.state, "", knowledgeAddress(window.location.href, tab));
}

function TabBar({ tab, onChange, counts }: { tab: KnowledgeTab; onChange: (t: KnowledgeTab) => void; counts: Partial<Record<KnowledgeTab, number>> }) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const onKey = (e: KeyboardEvent) => {
    const i = KNOWLEDGE_TABS.indexOf(tab);
    let next = -1;
    if (e.key === "ArrowRight") next = (i + 1) % KNOWLEDGE_TABS.length;
    else if (e.key === "ArrowLeft") next = (i - 1 + KNOWLEDGE_TABS.length) % KNOWLEDGE_TABS.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = KNOWLEDGE_TABS.length - 1;
    if (next === -1) return;
    e.preventDefault();
    onChange(KNOWLEDGE_TABS[next]);
    refs.current[KNOWLEDGE_TABS[next]]?.focus();
  };
  return (
    <div className="scroll-thin -mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
      <div role="tablist" aria-label="Company knowledge" onKeyDown={onKey} className="flex min-w-max gap-6 border-b border-rule sm:gap-8">
        {KNOWLEDGE_TABS.map((t) => {
          const on = t === tab;
          const count = counts[t];
          return (
            <button
              key={t}
              ref={(el) => {
                refs.current[t] = el;
              }}
              type="button"
              role="tab"
              id={`kt-${t}`}
              aria-selected={on}
              aria-controls={`kp-${t}`}
              tabIndex={on ? 0 : -1}
              onClick={() => onChange(t)}
              className={cn("relative -mb-px inline-flex h-12 items-center gap-1 border-b-2 text-[16px] font-medium whitespace-nowrap transition-colors", on ? "border-accent text-ink" : "border-transparent text-muted hover:text-ink")}
            >
              {KNOWLEDGE_TAB_LABEL[t]}
              {count ? <span className="ml-1 text-[13px] font-normal text-muted tabular-nums">{count}</span> : null}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function KnowledgePage({ workspaceId, projectId, initialTab, initialComment }: { workspaceId: string; projectId: string | null; initialTab: KnowledgeTab | null; initialComment: string | null }) {
  const router = useRouter();
  const workspace = useWorkspace(workspaceId);
  const documents = useCompanyDocuments(workspaceId);
  const [tab, setTabState] = useState<KnowledgeTab>(initialTab ?? (initialComment ? "past-reviews" : "requirements"));
  const [source, setSource] = useState<SourceRef | null>(null);
  const [comment, setComment] = useState<string | null>(initialComment);
  const [wide, setWide] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const setTab = useCallback((t: KnowledgeTab) => {
    setTabState(t);
    writeAddress(t);
  }, []);

  // An old link (?tab=graph, ?tab=library, &entity=) is rewritten to where it now lands.
  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.has("entity") || (url.searchParams.get("tab") ?? tab) !== tab) writeAddress(tab);
    // Once, on arrival.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The viewer's comment is in the address too, so the page can be shared open at it.
  const openComment = useCallback((id: string | null) => {
    setComment(id);
    const url = new URL(window.location.href);
    if (id) url.searchParams.set("comment", id);
    else url.searchParams.delete("comment");
    window.history.replaceState(window.history.state, "", `${url.pathname}?${url.searchParams}`);
  }, []);

  const projects = workspace.data?.projects ?? [];
  const project = projectId ? projects.find((p) => p.id === projectId) : undefined;
  const filtered = !!projectId && !wide;
  const scope: KnowledgeScope = filtered ? { projectId: projectId as string } : { workspaceId };
  const hasDemo = projects.some((p) => p.is_demo);
  const groups = splitByGroup(documents.data);

  const open = useCallback(
    (target: OpenTarget) => {
      setNote(null);
      const href = canvasHref(target);
      if (href) return router.push(href);
      if (target.kind === "source") return setSource({ documentId: target.documentId, page: target.page, line: target.line, quote: target.quote });
      if (target.kind === "review_comment") return openComment(target.commentId);
      if (target.kind === "document") return setSource({ documentId: target.documentId });
      if (target.kind === "lesson" && !scrollToLesson(target.lessonId)) setNote("That lesson is not in the list. It may be archived: choose Show archived lessons.");
    },
    [router, openComment],
  );

  if (workspace.isError) return <WorkspaceProblem error={workspace.error} onRetry={() => workspace.refetch()} bar={<AppHeader workspaceId={null} active="knowledge" />} />;

  const scopeSwitch = projectId ? (
    <SegmentedControl
      label="What to cover"
      className="w-[320px] max-w-full shrink-0"
      value={wide ? "workspace" : "project"}
      onChange={(v) => setWide(v === "workspace")}
      options={[
        { value: "project", label: "This project" },
        { value: "workspace", label: "Whole workspace" },
      ]}
    />
  ) : null;

  return (
    <div className="flex h-dvh flex-col bg-paper text-ink">
      <AppHeader workspaceId={workspaceId} project={projectId ? { id: projectId, name: project?.name ?? "", isDemo: project?.is_demo ?? false } : null} active="knowledge" />
      <PageFrame>
        <PageTitle title="Company knowledge" description="What your Company agent follows, and what it has learned from past reviews." />

        <div className="mt-8">
          <TabBar tab={tab} onChange={setTab} counts={{ requirements: groups.requirements.length, "past-reviews": groups.past_reviews.length }} />
        </div>

        <div role="tabpanel" id={`kp-${tab}`} aria-labelledby={`kt-${tab}`} className="pt-8">
          {tab === "requirements" ? <RequirementsTab workspaceId={workspaceId} onRead={setSource} /> : null}
          {tab === "past-reviews" ? <PastReviewsTab workspaceId={workspaceId} onOpenComment={openComment} /> : null}
          {tab === "search" ? (
            <div className="max-w-[880px]">
              {scopeSwitch ? <div className="mb-5 flex justify-end">{scopeSwitch}</div> : null}
              {/* A new scope is a new search: the key drops the old question and its results. */}
              <KnowledgeSearch
                key={filtered ? "project" : "workspace"}
                scope={scope}
                variant="page"
                onOpen={open}
                showProject={!filtered}
                placeholder="Ask about a requirement, a past comment or a tag, e.g. what does the certifier flag about schedules?"
                suggestions={hasDemo ? DEMO_QUESTIONS : GENERAL_QUESTIONS}
                scopeNote={`Searches your requirements and past review comments, ${filtered && project ? `and the drawings, issues and lessons of ${project.name}` : "and the drawings, issues and lessons of every project"}.`}
              />
              {note ? (
                <p role="status" className="mt-3 rounded-control bg-warn-soft px-3.5 py-2.5 text-[15px] leading-snug text-warn">
                  {note}
                </p>
              ) : null}
              <details className="group mt-12 border-t border-rule pt-5">
                <summary className="flex cursor-pointer list-none items-center gap-2 text-[16px] font-medium text-ink [&::-webkit-details-marker]:hidden">
                  <Icon.ChevronRight size={18} className="text-muted transition-transform group-open:rotate-90" />
                  What the search covers
                </summary>
                <IndexStats scope={scope} className="mt-4" />
              </details>
            </div>
          ) : null}
          {tab === "lessons" ? (
            <div className="max-w-[880px]">
              {scopeSwitch ? <div className="mb-5 flex justify-end">{scopeSwitch}</div> : null}
              <LessonsSection scope={scope} projectIds={filtered ? [projectId as string] : projects.map((p) => p.id)} showProject={!filtered} />
            </div>
          ) : null}
        </div>

        <StandingNotice className="mt-14 border-t border-rule pt-4" />
      </PageFrame>
      <SourceReader source={source} onClose={() => setSource(null)} />
      <MarkupViewer commentId={comment} onClose={() => openComment(null)} />
    </div>
  );
}
