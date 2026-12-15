"use client";
/**
 * The Knowledge tab beside the drawing (docs/ui-redesign-v3.md section 2;
 * reference 5; docs/company-knowledge.md section 1, step 6): ask the
 * knowledge base about this project, see what the selected element is
 * linked to, then COMPANY KNOWLEDGE ("in use: 6 sources", a switch per
 * file, grouped Requirements and Past reviews, a link to the Company
 * knowledge page), then LESSONS LEARNED as cards. A past review comment
 * found by the search opens the markup viewer.
 * Documents uploaded to this project only, and the rules that come from
 * them, sit under one disclosure below, open when a rule waits to be
 * confirmed.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { useFindings, useRuleLists } from "@/lib/api/hooks";
import { MarkupViewer } from "@/components/company/MarkupViewer";
import { ProjectSources } from "@/components/company/ProjectSources";
import { SourceReader, type SourceRef } from "@/components/company/SourceReader";
import type { ProjectDetail } from "@/lib/api/types";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { knowledgeHref } from "@/components/shell";
import { KnowledgeSearch } from "@/components/knowledge/KnowledgeSearch";
import type { OpenTarget } from "@/components/knowledge/knowledge-utils";
import { LessonsSection } from "@/components/knowledge/Lessons";
import { LinkedTo } from "@/components/knowledge/LinkedTo";
import { clearCanvasMark, openOnCanvas } from "@/components/knowledge/open-target";
import { Icon } from "@/components/ui/icons";
import { Tooltip } from "@/components/ui/overlays";
import { cn, PanelHeader } from "@/components/ui/primitives";
import { CollapseRight } from "./CollapseRight";
import { isCompanyRule } from "./checklist";
import { GuidelinesSections, projectOnlyDocuments } from "./GuidelinesView";

/** Questions that suit the made-up sample; real projects get none, since the tags would not exist. */
const DEMO_QUESTIONS = ["lintel over W3", "what does the certifier flag about schedules"];

export function KnowledgeView({ project }: { project: ProjectDetail }) {
  const projectId = project.project.id;
  const workspaceId = project.project.workspace_id ?? null;
  const router = useRouter();
  const findings = useFindings(projectId);
  const lists = useRuleLists(projectId);
  const selected = useCanvasStore((s) => s.selection.elements[0]);
  const [missing, setMissing] = useState(false);
  const [source, setSource] = useState<SourceRef | null>(null);
  const [comment, setComment] = useState<string | null>(null);
  // Company rules are confirmed once for every project (in the Checklist); count this project's own.
  const toConfirm = (lists.data ?? []).reduce((n, l) => n + l.rules.filter((r) => !r.confirmed && !isCompanyRule(r, l)).length, 0);
  const [standards, setStandards] = useState<boolean | null>(null);
  const projectOnly = projectOnlyDocuments(project);
  const standardsOpen = standards ?? toConfirm > 0;

  const open = useCallback(
    (target: OpenTarget) => {
      const opened = openOnCanvas(target, {
        projectId,
        findings: findings.data,
        documentUrl: (id) => project.company_documents.find((d) => d.id === id)?.file_url ?? null,
        navigate: (href) => router.push(href),
        openSource: (t) => setSource({ documentId: t.documentId, page: t.page, line: t.line, quote: t.quote }),
        openComment: setComment,
      });
      setMissing(!opened);
    },
    [projectId, findings.data, project.company_documents, router],
  );

  // The mark this view leaves on the drawing goes when the view does.
  useEffect(() => clearCanvasMark, []);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PanelHeader leading={<CollapseRight />} title="Knowledge">
        {workspaceId ? (
          <Tooltip label="Open the knowledge page: every project, and how the results connect">
            <Link href={knowledgeHref(projectId, workspaceId)} aria-label="Open the knowledge page" className="inline-flex size-9 items-center justify-center rounded-control text-muted transition-colors hover:bg-sunken hover:text-ink">
              <Icon.External size={18} />
            </Link>
          </Tooltip>
        ) : null}
      </PanelHeader>
      <div className="scroll-thin min-h-0 flex-1 space-y-7 overflow-y-auto px-5 pt-5 pb-10">
        <section aria-label="Ask about this project">
          <KnowledgeSearch scope={{ projectId }} variant="panel" onOpen={open} showProject={false} placeholder="Ask about this project" suggestions={project.project.is_demo ? DEMO_QUESTIONS : []} />
          {missing ? <p className="mt-2 text-[14px] leading-snug text-warn">That source is no longer in this project, so it could not be opened.</p> : null}
        </section>

        {selected ? <LinkedTo projectId={projectId} element={selected} onOpen={open} /> : null}

        <ProjectSources projectId={projectId} workspaceId={workspaceId} onRead={(documentId, fileName) => setSource({ documentId, fileName })} />

        <LessonsSection scope={{ projectId }} projectIds={[projectId]} showProject={false} compact />

        <section aria-label="This project's documents and rules" className="border-t border-rule pt-5">
          <button type="button" aria-expanded={standardsOpen} onClick={() => setStandards(!standardsOpen)} className="flex w-full items-center gap-2 text-left">
            <span className="label-caps flex-1">Project documents and rules</span>
            {toConfirm ? <span className="rounded-full bg-warn-soft px-2.5 py-0.5 text-[13px] font-medium text-warn">{toConfirm} to confirm</span> : null}
            <Icon.ChevronDown size={18} className={cn("text-muted transition-transform", standardsOpen && "rotate-180")} />
          </button>
          {standardsOpen ? (
            <div className="mt-4 space-y-6">
              <GuidelinesSections project={project} />
            </div>
          ) : (
            <p className="mt-1.5 text-[14px] leading-snug text-muted">
              {projectOnly.length ? `${projectOnly.length} ${projectOnly.length === 1 ? "document" : "documents"} for this project only, and the rules you added.` : "Documents only this job uses, such as the client's brief, and rules you add in plain words."}
            </p>
          )}
        </section>
      </div>
      <SourceReader source={source} onClose={() => setSource(null)} />
      <MarkupViewer commentId={comment} onClose={() => setComment(null)} />
    </div>
  );
}
