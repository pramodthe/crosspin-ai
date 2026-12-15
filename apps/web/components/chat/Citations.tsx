"use client";
/**
 * Citations under a reply: the sources the Coordinator looked up, from the
 * `knowledge.cited` event. Drawings, issues and lessons are chips; selecting
 * one opens the sheet at that element, the issue, or the lesson. Company
 * knowledge shows as on the issue cards: past review comments under RAISED
 * BEFORE (who wrote them, the job and sheet; each opens the markup viewer),
 * and requirement quotes under REQUIREMENTS (each opens the source at that
 * line).
 */
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { useFindings, useProject } from "@/lib/api/hooks";
import type { KnowledgeHit } from "@/lib/api/types";
import { companyCitation, type CompanyCitation } from "@/components/company/citation-model";
import { CompanyCitationSections } from "@/components/company/CompanyCitations";
import { SourceIcon } from "@/components/knowledge/HitCard";
import { hitTarget, hitWhere, SOURCE_LABEL, targetVerb, VIA_LABEL } from "@/components/knowledge/knowledge-utils";
import { openOnCanvas } from "@/components/knowledge/open-target";
import { useLayout } from "@/components/panels/layout-store";
import { Tooltip } from "@/components/ui/overlays";
import { cn } from "@/components/ui/primitives";

export function CitationChips({ hits, projectId, className }: { hits: KnowledgeHit[]; projectId: string; className?: string }) {
  const router = useRouter();
  const project = useProject(projectId);
  const findings = useFindings(projectId);
  const [missing, setMissing] = useState(false);

  const { company, other } = useMemo(() => {
    const company: CompanyCitation[] = [];
    const other: KnowledgeHit[] = [];
    for (const h of hits) {
      const c = companyCitation(h);
      if (c) company.push(c);
      else other.push(h);
    }
    return { company, other };
  }, [hits]);

  if (!hits.length) return null;

  const open = (hit: KnowledgeHit) => {
    const target = hitTarget(hit);
    if (!target) return;
    // A lesson lives in the Knowledge view: show that view first, then find the lesson in it.
    if (target.kind === "lesson") useLayout.getState().showRight("knowledge");
    const run = () =>
      setMissing(
        !openOnCanvas(target, {
          projectId,
          findings: findings.data,
          documentUrl: (id) => project.data?.company_documents.find((d) => d.id === id)?.file_url ?? null,
          navigate: (href) => router.push(href),
        }),
      );
    if (target.kind === "lesson") window.setTimeout(run, 80);
    else run();
  };

  return (
    <div className={cn("mt-2", className)}>
      {other.length ? (
        <ul aria-label="Sources for this reply" className="flex flex-wrap items-center gap-1.5">
          <li aria-hidden className="label-caps mr-1">
            Sources
          </li>
          {other.map((hit) => {
            const target = hitTarget(hit);
            const where = hitWhere(hit, hit.project_id !== projectId);
            return (
              <li key={hit.chunk_id} className="min-w-0">
                <Tooltip label={`${[SOURCE_LABEL[hit.source_kind], ...where].join(", ")}. ${VIA_LABEL[hit.via] ?? "Matched"}.${target ? ` ${targetVerb(target)}.` : ""}`}>
                  <button
                    type="button"
                    disabled={!target}
                    onClick={() => open(hit)}
                    className="inline-flex h-8 max-w-[240px] items-center gap-1.5 rounded-full border border-rule bg-surface pr-3 pl-2.5 text-[14px] font-medium text-accent transition-colors enabled:hover:border-accent/40 enabled:hover:bg-accent-soft disabled:cursor-default disabled:text-muted"
                  >
                    <span className="flex shrink-0 text-muted">
                      <SourceIcon kind={hit.source_kind} size={15} />
                    </span>
                    <span className="truncate">{hit.title}</span>
                  </button>
                </Tooltip>
              </li>
            );
          })}
        </ul>
      ) : null}
      {company.length ? <CompanyCitationSections citations={company} max={3} className={other.length ? "mt-3" : undefined} /> : null}
      {missing ? <p className="mt-1.5 text-[13px] leading-snug text-warn">That source is no longer in this project, so it could not be opened.</p> : null}
    </div>
  );
}
