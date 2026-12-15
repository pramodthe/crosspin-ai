"use client";
/**
 * Company knowledge inside one project (right panel, Knowledge): which
 * company files this project's Company agent uses, grouped Requirements and
 * Past reviews. Every company file applies to every project; here a project
 * can switch one off (`PUT /projects/{id}/company-sources/{document_id}`).
 * The switch moves at once and moves back with a message if the server
 * refuses.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api/client";
import { qk, useProjectCompanySources } from "@/lib/api/hooks";
import type { CompanyDocumentGroup, ProjectCompanySource } from "@/lib/api/types";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { cn, ErrorText, Spinner, Switch } from "@/components/ui/primitives";
import { checksPhrase, commentsPhrase, documentGroup, GROUP_LABEL, isWorking } from "./library-model";
import { KindIcon } from "./parts";
import { companyKnowledgeHref, groupSources, sourcesSummary, splitSources, withSourceEnabled } from "./sources-model";

const FOLDED = 4;

function SourceRow({ s, busy, onToggle, onRead }: { s: ProjectCompanySource; busy: boolean; onToggle: (on: boolean) => void; onRead?: (documentId: string, fileName: string) => void }) {
  const working = isWorking(s);
  const line = working ? "Being read" : s.status === "failed" ? "Could not be read" : !s.enabled ? "Off for this project" : documentGroup(s) === "past_reviews" ? commentsPhrase(s) : checksPhrase(s);
  return (
    <li className="flex min-h-12 items-center gap-3 border-b border-rule px-3 py-2 last:border-b-0">
      <span className={cn("flex size-8 shrink-0 items-center justify-center rounded-[8px] bg-sunken", s.enabled ? "text-muted" : "text-faint")}>
        <KindIcon kind={s.kind} size={16} />
      </span>
      <span className="min-w-0 flex-1">
        {onRead && s.status === "ready" ? (
          <button type="button" onClick={() => onRead(s.id, s.file_name)} className={cn("block max-w-full truncate text-left text-[15px] leading-5 hover:text-accent hover:underline", s.enabled ? "text-ink" : "text-muted")} title={s.file_name}>
            {s.file_name}
          </button>
        ) : (
          <span className={cn("block truncate text-[15px] leading-5", s.enabled ? "text-ink" : "text-muted")} title={s.file_name}>
            {s.file_name}
          </span>
        )}
        <span className="block truncate text-[13px] leading-5 text-muted">{line}</span>
      </span>
      {busy ? <Spinner className="text-muted" /> : null}
      <Switch checked={s.enabled} disabled={busy} onChange={onToggle} label={s.enabled ? `On: this project's agents use ${s.file_name}` : `Off: this project's agents do not use ${s.file_name}`} />
    </li>
  );
}

function SourceGroup({ group, list, busyId, onToggle, onRead }: { group: CompanyDocumentGroup; list: ProjectCompanySource[]; busyId: string | null; onToggle: (id: string, on: boolean) => void; onRead?: (documentId: string, fileName: string) => void }) {
  const [all, setAll] = useState(false);
  if (!list.length) return null;
  const shown = all ? list : list.slice(0, FOLDED);
  const off = list.filter((s) => !s.enabled).length;
  return (
    <div className="mt-4">
      <p className="flex items-baseline justify-between gap-2 text-[14px] leading-5">
        <span className="font-medium text-ink">{GROUP_LABEL[group]}</span>
        <span className="text-muted tabular-nums">
          {list.length} {list.length === 1 ? "file" : "files"}
          {off ? `, ${off} off` : ""}
        </span>
      </p>
      <ul className="mt-1.5 rounded-card border border-rule">
        {shown.map((s) => (
          <SourceRow key={s.id} s={s} busy={busyId === s.id} onToggle={(on) => onToggle(s.id, on)} onRead={onRead} />
        ))}
      </ul>
      {list.length > FOLDED ? (
        <button type="button" aria-expanded={all} onClick={() => setAll((v) => !v)} className="mt-1.5 -ml-2 h-8 rounded-control px-2 text-[14px] font-medium text-muted transition-colors hover:bg-sunken hover:text-ink">
          {all ? "Show fewer" : `Show all ${list.length}`}
        </button>
      ) : null}
    </div>
  );
}

export function ProjectSources({ projectId, workspaceId, onRead }: { projectId: string; workspaceId: string | null; onRead?: (documentId: string, fileName: string) => void }) {
  const queryClient = useQueryClient();
  const sources = useProjectCompanySources(projectId);
  const { company } = splitSources(sources.data, projectId);
  const groups = groupSources(company);

  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => api.setProjectCompanySource(projectId, id, enabled),
    onMutate: async ({ id, enabled }) => {
      const key = qk.projectCompanySources(projectId);
      await queryClient.cancelQueries({ queryKey: key });
      const before = queryClient.getQueryData<ProjectCompanySource[]>(key);
      if (before) queryClient.setQueryData(key, withSourceEnabled(before, id, enabled));
      return { before };
    },
    onError: (_e, _v, ctx) => {
      if (ctx?.before) queryClient.setQueryData(qk.projectCompanySources(projectId), ctx.before);
    },
    onSuccess: (list) => {
      if (Array.isArray(list)) queryClient.setQueryData(qk.projectCompanySources(projectId), list);
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: qk.projectCompanySources(projectId) });
      // Company rules from a switched file stop (or start) running here.
      void queryClient.invalidateQueries({ queryKey: qk.ruleLists(projectId) });
      void queryClient.invalidateQueries({ queryKey: qk.agents(projectId) });
    },
  });
  const busyId = toggle.isPending ? (toggle.variables?.id ?? null) : null;

  return (
    <section aria-labelledby="company-sources-title">
      <h3 id="company-sources-title" className="label-caps">
        Company knowledge
      </h3>
      {sources.isPending ? (
        <p className="mt-3 flex items-center gap-2 text-[14px] text-muted">
          <Spinner /> Loading company knowledge
        </p>
      ) : sources.isError ? (
        <ErrorText className="mt-3">{errorMessage(sources.error)}. Company knowledge could not be loaded.</ErrorText>
      ) : (
        <>
          <p className="mt-2 text-[16px] leading-6 font-medium text-ink">{sourcesSummary(company)}</p>
          <p className="mt-0.5 text-[14px] leading-snug text-muted">
            {company.length ? "The Company agent follows your requirements and what it learned from past reviews in every project. Switch a file off to keep it out of this project." : "Add your requirements and past reviews once; the Company agent then uses them in every project."}
          </p>
          <SourceGroup group="requirements" list={groups.requirements} busyId={busyId} onToggle={(id, enabled) => toggle.mutate({ id, enabled })} onRead={onRead} />
          <SourceGroup group="past_reviews" list={groups.past_reviews} busyId={busyId} onToggle={(id, enabled) => toggle.mutate({ id, enabled })} />
          <ErrorText className="mt-2">{toggle.error ? `${errorMessage(toggle.error)}. The switch was put back.` : null}</ErrorText>
          {workspaceId ? (
            <Link href={companyKnowledgeHref(workspaceId, projectId, groups.past_reviews.length && !groups.requirements.length ? "past-reviews" : "requirements")} className="mt-3 inline-flex h-9 items-center gap-1.5 text-[15px] font-medium text-accent hover:underline">
              <Icon.Library size={18} />
              Open company knowledge
            </Link>
          ) : null}
        </>
      )}
    </section>
  );
}
