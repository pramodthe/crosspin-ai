"use client";
/**
 * The Checklist tab (docs/ui-redesign-v3.md section 2; reference 4): every
 * rule the reviewers check, grouped by agent, each a row with the rule, a
 * grey line on what the latest run found, and its mark on the right: a
 * circled tick when it passed, the number of issues, a warning when it was
 * not completed, a dash when it did not apply, an empty circle when not run
 * yet. A row with issues opens to show them as AI cards. A rule that is not
 * confirmed yet asks for that first; any rule can be switched off from its
 * menu.
 *
 * This is where a review shows as repeatable: the same list, checked the
 * same way, every time.
 */
import { useMemo, useState } from "react";
import { useAgents, useFindings, useLatestRun, useRuleLists } from "@/lib/api/hooks";
import type { ProjectDetail } from "@/lib/api/types";
import { useSession } from "@/lib/agui/session-store";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { AgentAvatar } from "@/components/agents/AgentAvatar";
import { startReview } from "@/components/chat/run-review";
import { issueSheets } from "@/components/issues/issue-utils";
import { Icon } from "@/components/ui/icons";
import { IconButton, Menu, MenuItem } from "@/components/ui/overlays";
import { Button, Chip, cn, EmptyState, ErrorText, LoadingLine } from "@/components/ui/primitives";
import { buildChecklist, checklistSummary, collectReports, isCompanyRule, statusLine, type ChecklistGroup, type ChecklistRule } from "./checklist";
import { IssueTile } from "./IssuesView";
import { revisionIndex, type RevisionRef } from "./project-utils";
import { ResultsHeader } from "./ResultsHeader";
import { ConfirmRule, useRuleActions } from "./rule-actions";
import { errorMessage } from "./upload-flow";

/** The mark at the right of a rule: what the latest run found. */
function StatusMark({ item }: { item: ChecklistRule }) {
  const box = "flex size-7 shrink-0 items-center justify-center";
  switch (item.status) {
    case "passed":
      return (
        <span role="img" aria-label="Passed" className={cn(box, "text-ok")}>
          <Icon.CheckCircle size={22} />
        </span>
      );
    case "issues":
      return (
        <span role="img" aria-label={`${item.issueCount} issues`} className={box}>
          <span className={cn("flex h-6 min-w-6 items-center justify-center rounded-[7px] px-1.5 text-[13px] font-semibold tabular-nums", item.openCount > 0 ? "bg-ai-soft text-[#7e22ce] dark:text-ai-from" : "bg-sunken text-muted")}>{item.issueCount}</span>
        </span>
      );
    case "not_completed":
    case "unconfirmed":
      return (
        <span role="img" aria-label="Needs attention" className={cn(box, "text-warn")}>
          <Icon.Warning size={20} />
        </span>
      );
    case "not_applicable":
    case "off":
      return (
        <span role="img" aria-label={item.status === "off" ? "Off" : "Not applicable"} className={cn(box, "text-faint")}>
          <Icon.Minus size={20} />
        </span>
      );
    default:
      return (
        <span role="img" aria-label="Not run yet" className={cn(box, "text-faint")}>
          <Icon.Circle size={20} />
        </span>
      );
  }
}

function RuleRow({ item, projectId, index }: { item: ChecklistRule; projectId: string; index: Map<string, RevisionRef> }) {
  const { rule } = item;
  const actions = useRuleActions(rule, projectId);
  const selectedId = useCanvasStore((s) => s.selection.findingId);
  const [open, setOpen] = useState(item.openCount > 0 && item.issues.some((f) => f.id === selectedId));
  const expandable = item.issues.length > 0;
  const line = statusLine(item);
  const warn = item.status === "not_completed" || item.status === "unconfirmed";

  const company = isCompanyRule(rule);
  const text = (
    <>
      <span className={cn("block text-[16px] leading-6", (rule.enabled && rule.source_enabled !== false) || !rule.confirmed ? "text-ink" : "text-muted")}>{rule.text}</span>
      {company ? (
        <span className="mt-1 flex min-w-0 items-center gap-1.5 text-[13px] leading-5 text-muted" title="A rule of your company library. Confirming it or switching it off applies to every project.">
          <span className="inline-flex h-5 shrink-0 items-center gap-1 rounded-full bg-accent-soft px-2 font-medium text-accent">
            <Icon.Library size={12} />
            Company
          </span>
          {rule.source_document_name ? <span className="min-w-0 truncate">{rule.source_document_name}{rule.source_page != null ? `, page ${rule.source_page}` : ""}</span> : null}
        </span>
      ) : null}
      <span className={cn("mt-1 flex items-center gap-1.5 text-[15px] leading-[22px]", warn ? "text-warn" : "text-muted")}>
        {line}
        {expandable ? <Icon.ChevronDown size={16} className={cn("text-faint transition-transform", open && "rotate-180")} /> : null}
      </span>
    </>
  );

  return (
    <li className="border-b border-rule last:border-b-0">
      <div className="flex items-start gap-2 py-4 pr-1 pl-5">
        {expandable ? (
          <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="min-w-0 flex-1 text-left">
            {text}
          </button>
        ) : (
          <div className="min-w-0 flex-1">{text}</div>
        )}
        <StatusMark item={item} />
        {rule.confirmed ? (
          <Menu
            align="end"
            label="Rule"
            className="w-[260px]"
            trigger={(props) => (
              <IconButton {...props} label="More for this rule" size={28} tooltip={false} className="mt-px">
                <Icon.More size={18} />
              </IconButton>
            )}
          >
            <MenuItem
              icon={rule.enabled ? <Icon.Minus /> : <Icon.Check />}
              description={company ? `For every project of the workspace. To skip it only here, switch its document off under Knowledge.` : rule.enabled ? "Reviews skip it in this project." : "Reviews check it again."}
              onSelect={() => actions.patch.mutate({ enabled: !rule.enabled })}
            >
              {rule.enabled ? "Turn this rule off" : "Turn this rule on"}
            </MenuItem>
          </Menu>
        ) : (
          <span className="w-7 shrink-0" />
        )}
      </div>
      {!rule.confirmed ? (
        <div className="pr-5 pb-4 pl-5">
          <ConfirmRule rule={rule} actions={actions} />
        </div>
      ) : null}
      {actions.error ? <ErrorText className="mx-5 mb-4">{actions.error}</ErrorText> : null}
      {open && expandable ? (
        <ul className="space-y-2.5 px-4 pb-4">
          {item.issues.map((f) => (
            <li key={f.id}>
              <IssueTile finding={f} sheets={issueSheets(f, index)} selected={f.id === selectedId} />
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

function OtherIssues({ group, index }: { group: ChecklistGroup; index: Map<string, RevisionRef> }) {
  const selectedId = useCanvasStore((s) => s.selection.findingId);
  const [open, setOpen] = useState(false);
  const openCount = group.otherIssues.filter((f) => f.status === "open").length;
  const n = group.otherIssues.length;
  return (
    <li className="border-b border-rule last:border-b-0">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="flex w-full items-start gap-2 py-4 pr-9 pl-5 text-left">
        <span className="min-w-0 flex-1">
          <span className="block text-[16px] leading-6 text-ink">{group.agentId === "cross-discipline" ? "A change on one sheet agrees with the sheets it links to" : "Issues outside the listed rules"}</span>
          <span className="mt-1 flex items-center gap-1.5 text-[15px] leading-[22px] text-muted">
            {n} {n === 1 ? "issue" : "issues"}
            {openCount < n ? `, ${openCount} open` : ""}
            <Icon.ChevronDown size={16} className={cn("text-faint transition-transform", open && "rotate-180")} />
          </span>
        </span>
        <span className="flex size-7 shrink-0 items-center justify-center">
          <span className={cn("flex h-6 min-w-6 items-center justify-center rounded-[7px] px-1.5 text-[13px] font-semibold tabular-nums", openCount ? "bg-ai-soft text-[#7e22ce] dark:text-ai-from" : "bg-sunken text-muted")}>{n}</span>
        </span>
      </button>
      {open ? (
        <ul className="space-y-2.5 px-4 pb-4">
          {group.otherIssues.map((f) => (
            <li key={f.id}>
              <IssueTile finding={f} sheets={issueSheets(f, index)} selected={f.id === selectedId} />
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

function Group({ group, projectId, index }: { group: ChecklistGroup; projectId: string; index: Map<string, RevisionRef> }) {
  const excluded = useSession((s) => s.excludedAgentIds.includes(group.agentId));
  const n = group.rules.length;
  const empty = n === 0 && group.otherIssues.length === 0;
  return (
    <section className="border-b border-rule last:border-b-0">
      <header className="flex items-center gap-3 bg-surface-2 px-5 py-3">
        <AgentAvatar id={group.agentId} name={group.name} colour={group.colour} size={24} muted={excluded} labelled={false} />
        <h3 className="min-w-0 flex-1 truncate text-[15px] font-semibold">{group.name}</h3>
        {excluded ? <Chip>Not included</Chip> : null}
        <span className="shrink-0 text-[14px] text-muted tabular-nums">{n ? `${n} ${n === 1 ? "rule" : "rules"}` : "No rules"}</span>
      </header>
      {empty ? (
        <p className="px-5 py-4 text-[15px] leading-relaxed text-muted">
          {group.agentId === "company-assistant"
            ? "No rules yet. Add your practice's checklist to Company knowledge and this agent checks the set against it."
            : group.agentId === "cross-discipline"
              ? "Runs when a new revision is uploaded: it compares the revisions and follows links to the other discipline's sheets."
              : "No rules yet. Add one under Knowledge in the panel."}
          {group.notes.length ? ` Latest run: ${group.notes.join("; ")}.` : ""}
        </p>
      ) : (
        <ul>
          {group.rules.map((item) => (
            <RuleRow key={item.rule.id} item={item} projectId={projectId} index={index} />
          ))}
          {group.otherIssues.length ? <OtherIssues group={group} index={index} /> : null}
        </ul>
      )}
      {!empty && group.notes.length ? <p className="px-5 pb-4 text-[14px] leading-snug text-muted">Latest run: {group.notes.join("; ")}.</p> : null}
    </section>
  );
}

export function ChecklistView({ project }: { project: ProjectDetail }) {
  const projectId = project.project.id;
  const lists = useRuleLists(projectId);
  const agents = useAgents(projectId);
  const findings = useFindings(projectId);
  const latest = useLatestRun(projectId);
  const chatItems = useSession((s) => s.chat.items);
  const running = useSession((s) => s.chat.running);
  const index = useMemo(() => revisionIndex(project), [project]);

  const reports = useMemo(
    () =>
      collectReports(
        chatItems.flatMap((x) => (x.kind === "report" ? [x.report] : [])),
        latest.data,
      ),
    [chatItems, latest.data],
  );
  const groups = useMemo(() => buildChecklist(lists.data ?? [], agents.data ?? [], reports, findings.data ?? []), [lists.data, agents.data, reports, findings.data]);
  const summary = useMemo(() => checklistSummary(groups), [groups]);
  const newest = reports[0];

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <ResultsHeader projectId={projectId} count={`${summary.total} ${summary.total === 1 ? "item" : "items"}`} />

      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto pb-8">
        {lists.isPending || agents.isPending ? (
          <LoadingLine>Loading the checklist</LoadingLine>
        ) : lists.isError ? (
          <ErrorText className="m-5">{errorMessage(lists.error)}</ErrorText>
        ) : groups.length === 0 ? (
          <EmptyState icon={<Icon.Checklist />} title="No rules yet">
            Add your practice&rsquo;s checklist to Company knowledge to start.
          </EmptyState>
        ) : (
          <>
            {!newest ? (
              <div className="flex items-center justify-between gap-3 border-b border-rule px-5 py-4">
                <p className="text-[15px] leading-snug text-muted">Not run yet. Run the review to check each rule against the set.</p>
                <Button variant="success" size="sm" onClick={startReview} busy={running} disabled={project.sheets.length === 0}>
                  Run review
                </Button>
              </div>
            ) : summary.passed || summary.issues || summary.notCompleted ? (
              <p className="border-b border-rule px-5 py-3 text-[14px] text-muted tabular-nums">
                {[summary.passed ? `${summary.passed} passed` : null, summary.issues ? `${summary.issues} with issues` : null, summary.notCompleted ? `${summary.notCompleted} not completed` : null, summary.notRun ? `${summary.notRun} not run` : null].filter(Boolean).join(", ")}
              </p>
            ) : null}
            {groups.map((g) => (
              <Group key={g.agentId} group={g} projectId={projectId} index={index} />
            ))}
          </>
        )}
      </div>
    </div>
  );
}
