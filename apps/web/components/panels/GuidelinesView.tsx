"use client";
/**
 * The guidelines part of the Knowledge view (docs/ui-redesign-v3.md;
 * R14, R16): documents uploaded to this project only, and the rules that
 * come from them. The practice's own standards belong in the company library
 * (docs/company-knowledge.md), which every project uses; this is for what
 * only one job needs, such as the client's brief.
 *
 * A document is uploaded after the person accepts responsibility for the
 * right to use it (R16.8). The company assistant proposes rules from it, each
 * quoting its line; they start unconfirmed (R16.4). A rule can also be added
 * in plain words: it comes back with how it will be checked and how many
 * issues it would raise now, to confirm before it is used (R14.2).
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api } from "@/lib/api/client";
import { qk, useAgents, useRuleLists } from "@/lib/api/hooks";
import type { AgentOut, CompanyDocumentOut, CompanyLibraryDocument, ProjectDetail, RuleListOut, RuleOut } from "@/lib/api/types";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { AgentAvatar } from "@/components/agents/AgentAvatar";
import { Icon } from "@/components/ui/icons";
import { Button, Checkbox, Chip, cn, ErrorText, Input, Label, LoadingLine, SectionTitle, Select, Switch } from "@/components/ui/primitives";
import { addedByPerson } from "./checklist";
import { formatDay } from "./project-utils";
import { ConfirmRule, useRuleActions, useRuleInvalidation } from "./rule-actions";
import { errorMessage } from "./upload-flow";

const COMPANY_TYPES = ".pdf,.docx,.txt,.md,application/pdf,text/plain,text/markdown,application/vnd.openxmlformats-officedocument.wordprocessingml.document";

export const RESPONSIBILITY_STATEMENT = "You are responsible for having the right to use this document. It stays private to this project and is not stored in the code repository.";

/**
 * The documents uploaded to this project only. Company-wide documents (no
 * project) are listed with their switches under Company knowledge instead.
 */
export function projectOnlyDocuments(project: ProjectDetail): CompanyDocumentOut[] {
  return project.company_documents.filter((d) => (d as { project_id?: string | null }).project_id !== null);
}

function ruleCount(n: number): string {
  return `${n} ${n === 1 ? "rule" : "rules"}`;
}

/** Find the rule list proposed from a company document; undefined when it has none. */
export function listForDocument(lists: RuleListOut[], doc: CompanyDocumentOut): RuleListOut | undefined {
  return lists.find((l) => l.key === `company-${doc.id}`) ?? lists.find((l) => l.source === "company_document" && l.rules.some((r) => r.source_document_name === doc.file_name));
}

function RuleItem({ rule, projectId, showQuote }: { rule: RuleOut; projectId: string; showQuote: boolean }) {
  const actions = useRuleActions(rule, projectId);
  return (
    <li className="border-t border-rule py-2.5 first:border-t-0">
      <div className="flex items-start gap-2.5">
        <div className="min-w-0 flex-1">
          <p className={cn("text-[15px] leading-[22px]", rule.confirmed && !rule.enabled ? "text-muted" : "text-ink")}>{rule.text}</p>
          {showQuote && rule.source_quote ? (
            <p className="mt-1 flex gap-1.5 text-[14px] leading-snug text-muted">
              <Icon.Quote size={15} className="mt-0.5 shrink-0 text-faint" />
              <span>
                {rule.source_quote}
                {rule.source_page != null ? <span className="text-faint"> (page {rule.source_page})</span> : null}
              </span>
            </p>
          ) : null}
          <p className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <Chip className="h-5 px-1.5 text-[13px]" title={rule.kind === "lookup" ? "Checked by an exact lookup in the element index, no model" : "Checked by model judgement on each sheet, with evidence required"}>
              {rule.kind === "lookup" ? "Lookup" : "Judged"}
            </Chip>
            {!rule.confirmed ? (
              <Chip tone="warn" className="h-5 px-1.5 text-[13px]">
                To confirm
              </Chip>
            ) : null}
          </p>
        </div>
        {rule.confirmed ? (
          <span className="flex h-5 shrink-0 items-center">
            <Switch checked={rule.enabled} disabled={actions.patch.isPending} onChange={(on) => actions.patch.mutate({ enabled: on })} label={rule.enabled ? `On: reviews check "${rule.text}"` : `Off: reviews skip "${rule.text}"`} />
          </span>
        ) : null}
      </div>
      {!rule.confirmed ? (
        <div className="mt-2">
          <ConfirmRule rule={rule} actions={actions} />
        </div>
      ) : addedByPerson(rule) ? (
        <div className="mt-1.5 flex items-center justify-between gap-2">
          <p className="min-w-0 text-[13px] leading-snug text-muted">{rule.interpretation}</p>
          <Button size="xs" variant="ghost" busy={actions.remove.isPending} onClick={() => actions.remove.mutate()}>
            Remove
          </Button>
        </div>
      ) : null}
      <ErrorText className="mt-2">{actions.error}</ErrorText>
    </li>
  );
}

function DocumentCard({ doc, list, projectId }: { doc: CompanyDocumentOut; list: RuleListOut | undefined; projectId: string }) {
  const invalidate = useRuleInvalidation(projectId);
  const [open, setOpen] = useState(true);
  const rules = (list?.rules ?? []).filter((r) => !addedByPerson(r));
  const pending = rules.filter((r) => !r.confirmed);
  const confirmAll = useMutation({
    mutationFn: () => Promise.all(pending.map((r) => api.patchRule(r.id, { confirmed: true }))),
    onSettled: invalidate,
  });
  return (
    <li className="rounded-card border border-rule bg-surface">
      <div className="flex items-center gap-3 px-4 py-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-control bg-sunken text-muted">
          <Icon.File />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-[16px] font-semibold" title={doc.file_name}>
            {doc.file_name}
          </p>
          <p className="text-[13px] text-muted">
            Added {formatDay(doc.created_at)}, {ruleCount(rules.length)}
          </p>
        </div>
        {doc.file_url ? (
          <a href={doc.file_url} target="_blank" rel="noreferrer" className="inline-flex h-7 shrink-0 items-center gap-1 rounded-control px-2 text-[14px] font-medium text-accent transition-colors hover:bg-accent-soft">
            Open
            <Icon.External size={14} />
          </a>
        ) : null}
      </div>
      {rules.length ? (
        <div className="border-t border-rule px-4">
          <div className="flex min-h-9 items-center justify-between gap-2">
            <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="-ml-1 inline-flex h-7 items-center gap-1 rounded-control px-1 text-[14px] font-medium text-muted transition-colors hover:bg-surface-2 hover:text-ink">
              <Icon.ChevronRight size={16} className={cn("transition-transform", open && "rotate-90")} />
              Rules from this document
            </button>
            {pending.length > 1 ? (
              <Button size="xs" variant="primary" busy={confirmAll.isPending} onClick={() => confirmAll.mutate()}>
                Confirm all {pending.length}
              </Button>
            ) : null}
          </div>
          <ErrorText className="mb-2">{confirmAll.error ? errorMessage(confirmAll.error) : null}</ErrorText>
          {open ? (
            <ul className="pb-1">
              {rules.map((r) => (
                <RuleItem key={r.id} rule={r} projectId={projectId} showQuote />
              ))}
            </ul>
          ) : null}
        </div>
      ) : (
        <p className="border-t border-rule px-4 py-3 text-[14px] text-muted">No rules were proposed from this document.</p>
      )}
    </li>
  );
}

function UploadDocument({ projectId, first }: { projectId: string; first: boolean }) {
  const queryClient = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [accepted, setAccepted] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const upload = useMutation({
    mutationFn: async (file: File) => {
      const up = await api.upload(file);
      return api.registerCompanyDocument(projectId, up.blob_url, up.file_name);
    },
    onSuccess: (raw) => {
      // The API answers with the rules at once (older servers), or with the queued document while it reads it in the background.
      const r = raw as Partial<Awaited<ReturnType<typeof api.registerCompanyDocument>>> & Partial<CompanyLibraryDocument>;
      const name = r.company_document?.file_name ?? r.file_name ?? "the document";
      const n = r.rule_list?.rules?.length;
      if (typeof n === "number") {
        setResult(
          `Proposed ${n} ${n === 1 ? "rule" : "rules"} from ${name}.` +
            (r.discarded ? ` ${r.discarded} discarded because the quoted passage was not found word for word in the document.` : "") +
            " Confirm them below before a review uses them.",
        );
      } else {
        setResult(`Added ${name}. It is being read now; the rules it proposes appear below when it is ready.`);
      }
      useCanvasStore.getState().pushEvent({ kind: "company_document", detail: `Project document uploaded: ${name}${typeof n === "number" ? ` (${n} rules proposed)` : ""}` });
      void queryClient.invalidateQueries({ queryKey: qk.ruleLists(projectId) });
      void queryClient.invalidateQueries({ queryKey: qk.agents(projectId) });
      void queryClient.invalidateQueries({ queryKey: qk.project(projectId) });
      void queryClient.invalidateQueries({ queryKey: qk.projectCompanySources(projectId) });
    },
  });

  return (
    <div className="rounded-card bg-surface-2 p-4">
      <p className="text-[16px] font-semibold">{first ? "A document for this project only" : "Add another project document"}</p>
      <p className="mt-1 text-[14px] leading-snug text-muted">For what only this job uses, such as the client&rsquo;s brief (PDF, Word or text). The Company assistant proposes rules from it, each quoting its line. Office standards belong in the company library, so every project uses them.</p>
      <div className="mt-3">
        <Checkbox checked={accepted} onChange={setAccepted} label={RESPONSIBILITY_STATEMENT} />
      </div>
      <input
        ref={input}
        type="file"
        accept={COMPANY_TYPES}
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) {
            setResult(null);
            upload.mutate(f);
          }
          e.target.value = "";
        }}
      />
      <Button className="mt-3" size="sm" variant="primary" disabled={!accepted} busy={upload.isPending} onClick={() => input.current?.click()}>
        {upload.isPending ? null : <Icon.Upload size={16} />}
        Upload a document
      </Button>
      {upload.isPending ? <p className="mt-2 text-[14px] text-muted">Reading the document and proposing rules. This can take a minute.</p> : null}
      {result ? <p className="mt-2 text-[14px] leading-snug text-ok">{result}</p> : null}
      <ErrorText className="mt-2">{upload.error ? errorMessage(upload.error) : null}</ErrorText>
    </div>
  );
}

function AddRule({ lists, agents, projectId }: { lists: RuleListOut[]; agents: AgentOut[]; projectId: string }) {
  const invalidate = useRuleInvalidation(projectId);
  const [text, setText] = useState("");
  const [listId, setListId] = useState("");
  const target = lists.find((l) => l.id === listId) ?? lists[0];
  const add = useMutation({
    mutationFn: (t: string) => api.addRule(target.id, t),
    onSuccess: () => {
      setText("");
      invalidate();
    },
  });
  if (!target) return null;
  const agentName = (id: string) => agents.find((a) => a.id === id)?.name ?? id;
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim()) add.mutate(text.trim());
      }}
    >
      <Label htmlFor="add-rule-text">Add a rule in plain words</Label>
      <Input id="add-rule-text" placeholder="e.g. Every sheet shall show the date" value={text} onChange={(e) => setText(e.target.value)} maxLength={300} />
      {lists.length > 1 ? (
        <div className="mt-2">
          <Label htmlFor="add-rule-list">Checked by</Label>
          <Select id="add-rule-list" value={target.id} onChange={(e) => setListId(e.target.value)}>
            {lists.map((l) => (
              <option key={l.id} value={l.id}>
                {agentName(l.agent_id)}: {l.name}
              </option>
            ))}
          </Select>
        </div>
      ) : null}
      <div className="mt-2 flex items-center justify-between gap-3">
        <p className="min-w-0 text-[13px] leading-snug text-muted">You see how it will be checked, and how many issues it would raise now, before it is used.</p>
        <Button type="submit" size="sm" busy={add.isPending} disabled={!text.trim()}>
          Add rule
        </Button>
      </div>
      {add.isSuccess && add.data ? (
        <p className="mt-2 text-[14px] leading-snug text-ok">
          Added to {target.name}. Confirm it under Rules you added, below.
        </p>
      ) : null}
      <ErrorText className="mt-2">{add.error ? errorMessage(add.error) : null}</ErrorText>
    </form>
  );
}

/** The upload box, the documents with their rules, the add-a-rule form and the rule lists: everything under "Guidelines" in the Knowledge view. */
export function GuidelinesSections({ project }: { project: ProjectDetail }) {
  const projectId = project.project.id;
  const lists = useRuleLists(projectId);
  const agents = useAgents(projectId);
  const docs = projectOnlyDocuments(project);
  const all = lists.data ?? [];
  const userRules = all.flatMap((l) => l.rules.filter(addedByPerson));
  const builtIn = all.filter((l) => l.source === "built_in");

  return (
    <>
      <UploadDocument projectId={projectId} first={docs.length === 0} />

      {docs.length ? (
        <section>
          <SectionTitle>This project&rsquo;s documents</SectionTitle>
          <ul className="mt-1 space-y-2">
            {docs.map((d) => (
              <DocumentCard key={d.id} doc={d} list={listForDocument(all, d)} projectId={projectId} />
            ))}
          </ul>
        </section>
      ) : null}

      {lists.isPending ? (
        <LoadingLine className="py-4">Loading rules</LoadingLine>
      ) : lists.isError ? (
        <ErrorText>{errorMessage(lists.error)}</ErrorText>
      ) : (
        <>
          <section>
            <AddRule lists={all} agents={agents.data ?? []} projectId={projectId} />
          </section>

          {userRules.length ? (
            <section>
              <SectionTitle>Rules you added</SectionTitle>
              <ul>
                {userRules.map((r) => (
                  <RuleItem key={r.id} rule={r} projectId={projectId} showQuote={false} />
                ))}
              </ul>
            </section>
          ) : null}

          {builtIn.length ? (
            <section>
              <SectionTitle>Built in</SectionTitle>
              <ul className="mt-1 space-y-1">
                {builtIn.map((l) => (
                  <li key={l.id} className="flex min-h-9 items-center gap-2.5 text-[14px]">
                    <AgentAvatar id={l.agent_id} name={agents.data?.find((a) => a.id === l.agent_id)?.name} colour={agents.data?.find((a) => a.id === l.agent_id)?.colour} size={20} />
                    <span className="min-w-0 flex-1 truncate">{l.name}</span>
                    <span className="shrink-0 text-[14px] text-muted tabular-nums">{ruleCount(l.rules.filter((r) => !addedByPerson(r)).length)}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-1 text-[13px] leading-snug text-muted">Built-in rules come with the app. Switch them on or off in the Checklist.</p>
            </section>
          ) : null}
        </>
      )}
    </>
  );
}
