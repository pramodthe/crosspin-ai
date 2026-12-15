"use client";
/**
 * The Requirements tab of Company knowledge (docs/company-knowledge-v2.md
 * section 1): what the Company agent follows. Drop a certifier's
 * requirements, an office checklist, a drafting standard or a
 * specification; each becomes checks the agent applies in every project,
 * quoting the line when something fails.
 *
 * One row per file: its progress, then "12 checks found, 10 on" and how many
 * projects use it. Unfolded, the row lists its checks: the check in plain
 * words, the quoted line (opens the source at that line) and a switch;
 * "Switch all on" at the top. A check is a company rule: the switch uses the
 * same rule endpoint as the Checklist, so the change applies to every
 * project of the workspace.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { qk, useCompanyDocuments, useCompanyLearned } from "@/lib/api/hooks";
import type { CompanyLibraryDocument, RequirementCheck, RequirementsLearnedDetail } from "@/lib/api/types";
import { Skeleton } from "@/components/dashboard/parts";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { Button, cn, ErrorText, Switch } from "@/components/ui/primitives";
import { bulkAction, checkPatch, checksCount, withAllChecks, withCheckEnabled } from "./checks-model";
import { DropZone, FileRow, FileRowsSkeleton, useCompanyInvalidation } from "./Library";
import { checksPhrase, isWorking, splitByGroup, usedInPhrase } from "./library-model";
import { KindIcon, QuoteBlock } from "./parts";
import type { SourceRef } from "./SourceReader";

// ---------------------------------------------------------------------------
// The checks of one file
// ---------------------------------------------------------------------------

function quotePlace(c: Pick<RequirementCheck, "page" | "line">): string {
  return [c.page != null ? `page ${c.page}` : null, c.line != null ? `line ${c.line}` : null].filter(Boolean).join(", ");
}

function CheckRow({ check, busy, onSwitch, onRead }: { check: RequirementCheck; busy: boolean; onSwitch: (on: boolean) => void; onRead: () => void }) {
  return (
    <li className="flex items-start gap-4 border-b border-rule py-3.5 last:border-b-0">
      <div className="min-w-0 flex-1">
        <p className={cn("text-[16px] leading-6 [overflow-wrap:anywhere]", check.enabled ? "text-ink" : "text-muted")}>
          {check.title}
          {check.kind === "judged" ? (
            <span className="ml-2 inline-flex h-5 items-center rounded-full bg-sunken px-2 align-[2px] text-[12px] font-medium text-muted" title="Judged by the AI model on each sheet; reviews skip it while no model is set up.">
              Needs the model
            </span>
          ) : null}
        </p>
        {check.quote ? <QuoteBlock quote={check.quote} place={quotePlace(check)} onOpen={onRead} clamp className="mt-1.5 -ml-1 px-1" /> : null}
      </div>
      <span className="flex h-6 shrink-0 items-center">
        <Switch checked={check.enabled} disabled={busy} onChange={onSwitch} label={check.enabled ? `On: reviews check "${check.title}"` : `Off: reviews skip "${check.title}"`} />
      </span>
    </li>
  );
}

/** The checks of one requirements document, each with its quote and switch, and "Switch all on". */
export function ChecksList({ doc, workspaceId, onRead }: { doc: CompanyLibraryDocument; workspaceId: string; onRead: (s: SourceRef) => void }) {
  const queryClient = useQueryClient();
  const invalidate = useCompanyInvalidation(workspaceId);
  const learned = useCompanyLearned(doc.id, doc.processed_at ?? doc.status);
  const key = qk.companyLearned(doc.id, doc.processed_at ?? doc.status);
  const checks = (learned.data as RequirementsLearnedDetail | undefined)?.checks ?? [];

  // Both switches move at once and move back if the server refuses.
  const patchCache = (change: (list: RequirementCheck[]) => RequirementCheck[]) => {
    const before = queryClient.getQueryData<RequirementsLearnedDetail>(key);
    if (before?.checks) queryClient.setQueryData<RequirementsLearnedDetail>(key, { ...before, checks: change(before.checks) });
    return { before };
  };
  const restore = (ctx: { before?: RequirementsLearnedDetail } | undefined) => {
    if (ctx?.before) queryClient.setQueryData(key, ctx.before);
  };
  const toggle = useMutation({
    mutationFn: ({ ruleId, enabled }: { ruleId: string; enabled: boolean }) => api.patchRule(ruleId, checkPatch(enabled)),
    onMutate: async ({ ruleId, enabled }) => {
      await queryClient.cancelQueries({ queryKey: key });
      return patchCache((list) => withCheckEnabled(list, ruleId, enabled));
    },
    onError: (_e, _v, ctx) => restore(ctx),
    onSettled: invalidate,
  });
  const bulk = useMutation({
    mutationFn: (enabled: boolean) => api.setDocumentChecks(doc.id, enabled),
    onMutate: async (enabled) => {
      await queryClient.cancelQueries({ queryKey: key });
      return patchCache((list) => withAllChecks(list, enabled));
    },
    onError: (_e, _v, ctx) => restore(ctx),
    onSettled: invalidate,
  });

  if (learned.isPending) {
    return (
      <div aria-busy="true" aria-label="Loading the checks" className="space-y-3">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-10 w-full" />
        ))}
      </div>
    );
  }
  if (learned.isError) return <ErrorText>{errorMessage(learned.error)}. The checks could not be loaded.</ErrorText>;
  if (!checks.length) return <p className="text-[15px] leading-relaxed text-muted">No checks were found in this file. A check comes from a line that says what a drawing must show, e.g. &ldquo;Every window shall be listed in the window schedule.&rdquo;</p>;

  const { found, on } = checksCount(checks);
  const action = bulkAction(checks);
  const error = toggle.error ?? bulk.error;
  return (
    <section aria-label={`Checks from ${doc.file_name}`}>
      <div className="flex min-h-9 flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <p className="text-[15px] text-muted" aria-live="polite">
          <span className="font-semibold text-ink tabular-nums">{on}</span> of {found} on. Reviews in every project apply the checks that are on.
        </p>
        {action ? (
          <Button size="sm" variant={action === "on" ? "primary" : "ghost"} busy={bulk.isPending} onClick={() => bulk.mutate(action === "on")}>
            {action === "on" ? "Switch all on" : "Switch all off"}
          </Button>
        ) : null}
      </div>
      <ErrorText className="mt-2">{error ? `${errorMessage(error)}. The switch was put back.` : null}</ErrorText>
      <ul className="mt-1">
        {checks.map((c) => (
          <CheckRow
            key={c.rule_id}
            check={c}
            busy={(toggle.isPending && toggle.variables?.ruleId === c.rule_id) || bulk.isPending}
            onSwitch={(enabled) => toggle.mutate({ ruleId: c.rule_id, enabled })}
            onRead={() => onRead({ documentId: doc.id, page: c.page, line: c.line, quote: c.quote, fileName: doc.file_name })}
          />
        ))}
      </ul>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Nothing yet
// ---------------------------------------------------------------------------

const EXAMPLES: { kind: string; title: string; example: string }[] = [
  { kind: "requirements", title: "A certifier's requirements", example: "Construction certificate documentation requirements: schedules complete, title blocks with revision and scale, waterproofing notes to wet areas." },
  { kind: "standard", title: "Your office checklist or drafting standard", example: "Your QA checklist: every window tag appears in the window schedule; every detail reference points at a sheet in the set." },
  { kind: "specification", title: "Specifications", example: "A window or wet-area specification your office reuses on every job." },
];

function EmptyRequirements() {
  return (
    <section aria-labelledby="empty-requirements-title" className="mt-10">
      <h2 id="empty-requirements-title" className="label-caps">
        What to add
      </h2>
      <p className="mt-2 max-w-[68ch] text-[16px] leading-relaxed text-muted">Each requirement becomes a check the Company agent applies to every project. When a drawing fails one, the issue quotes the line it comes from. You choose which checks are on.</p>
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
    </section>
  );
}

// ---------------------------------------------------------------------------
// The tab
// ---------------------------------------------------------------------------

export function RequirementsTab({ workspaceId, onRead }: { workspaceId: string; onRead: (s: SourceRef) => void }) {
  const docs = useCompanyDocuments(workspaceId);
  const list = splitByGroup(docs.data).requirements;
  const working = list.filter(isWorking).length;

  return (
    <div>
      <DropZone workspaceId={workspaceId} group="requirements" compact={list.length > 0} />

      {docs.isPending ? (
        <FileRowsSkeleton />
      ) : docs.isError ? (
        <ErrorText className="mt-8">{errorMessage(docs.error)}. The requirements could not be loaded; check that the API is running, then reload.</ErrorText>
      ) : !list.length ? (
        <EmptyRequirements />
      ) : (
        <section aria-labelledby="requirement-files" className="mt-10">
          <div className="flex min-h-8 items-center justify-between gap-3">
            <h2 id="requirement-files" className="label-caps">
              Requirement documents
            </h2>
            <span className="text-[14px] text-muted tabular-nums" aria-live="polite">
              {working ? `${working} being read, ` : ""}
              {list.length} {list.length === 1 ? "file" : "files"}
            </span>
          </div>
          <ul className="mt-2 rounded-float border border-rule bg-surface">
            {list.map((d) => {
              const found = typeof d.learned === "object" && d.learned && "checks_found" in d.learned ? d.learned.checks_found : d.rule_count;
              return (
                <FileRow
                  key={d.id}
                  doc={d}
                  workspaceId={workspaceId}
                  facts={[checksPhrase(d), usedInPhrase(d)].filter((x): x is string => !!x)}
                  onRead={() => onRead({ documentId: d.id, fileName: d.file_name })}
                  more={found ? { label: found === 1 ? "Show the check" : `Show the ${found} checks`, content: <ChecksList doc={d} workspaceId={workspaceId} onRead={onRead} /> } : null}
                />
              );
            })}
          </ul>
          <p className="mt-3 flex items-start gap-2 text-[14px] leading-snug text-muted">
            <Icon.Info size={16} className="mt-0.5 shrink-0 text-faint" />A project can switch a whole file off in its Knowledge panel; a check switched off here is off in every project.
          </p>
        </section>
      )}
    </div>
  );
}
