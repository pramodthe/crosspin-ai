"use client";
/**
 * The issue card (docs/ui-redesign-v3.md section 2; reference 2): everything
 * about one issue and the verbs to triage it. The same component floats
 * beside the selected markup on the drawing and sits inline in the Feedback
 * tab.
 *
 * An agent's issue wears the AI gradient frame. Header: who raised it and
 * when, its number. Body: the title, SUMMARY, RECOMMENDED ACTIONS, RAISED
 * BEFORE (past reviewers' comments on the same problem; each opens the
 * markup viewer), REQUIREMENTS (quoted lines; each opens the source), the
 * guideline and rule behind it, the evidence line ("A-101  W3  1 of 3 ‹ ›",
 * stepping through it moves the drawing), and comments. Footer: thumbs, and
 * the outlined Triage menu (resolve, dismiss, assign). Changes show at once
 * and are undone with a message if the server refuses them.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useMemo, useState } from "react";
import { api } from "@/lib/api/client";
import { qk, useComments, useNotices, useRuleLists } from "@/lib/api/hooks";
import type { Discipline, FindingOut, ProjectDetail } from "@/lib/api/types";
import { currentName, useSession } from "@/lib/agui/session-store";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { AuthorAvatar, PersonAvatar } from "@/components/agents/AgentAvatar";
import { findingCitation } from "@/components/company/citation-model";
import { CompanyCitationSections } from "@/components/company/CompanyCitations";
import { SourceReader, type SourceRef } from "@/components/company/SourceReader";
import { formatDay, formatWhen, labelFor, revisionIndex } from "@/components/panels/project-utils";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { IconButton, Menu, MenuItem, MenuLabel, MenuSeparator, Popover, usePopoverClose } from "@/components/ui/overlays";
import { Button, Chip, cn, ErrorText, Input, Spinner, Textarea } from "@/components/ui/primitives";
import { issueNumber, showIssue, STATUS_LABEL, useFloatingIssue } from "./issue-utils";
import { ASSIGNEE_OPTIONS, type TriageAction } from "./triage";
import { useIssueTriage } from "./use-triage";

const NOTICE_TO: Record<Discipline, string> = { architectural: "the architect", structural: "the structural engineer" };

/**
 * The outlined Triage button and its menu (reference 2): resolve or reopen,
 * dismiss (for an agent's rule: ignore this one, or stop checking the rule,
 * R14.7), and assign to someone.
 */
function TriageMenu({ finding, canStopRule, act, busy }: { finding: FindingOut; canStopRule: boolean; act: (a: TriageAction) => void; busy: boolean }) {
  const me = useSession((s) => s.displayName) || "Guest";
  const closed = finding.status !== "open";
  return (
    <Menu
      side="top"
      align="end"
      label="Triage"
      className="w-[280px]"
      trigger={(props) => (
        <Button {...props} variant="secondary" size="sm" busy={busy} className="gap-2 rounded-control px-3.5">
          {busy ? null : <Icon.Triage size={18} className="text-[#ea580c]" />}
          Triage
        </Button>
      )}
    >
      {closed ? (
        <MenuItem icon={<Icon.Retry />} description={`${STATUS_LABEL[finding.status]}${finding.status_by ? ` by ${finding.status_by}` : ""}`} onSelect={() => act({ type: "status", status: "open" })}>
          Reopen
        </MenuItem>
      ) : (
        <>
          <MenuItem icon={<Icon.CheckCircle />} description="It has been fixed on the drawings." onSelect={() => act({ type: "status", status: "resolved" })}>
            Resolve
          </MenuItem>
          {canStopRule ? (
            <>
              <MenuItem icon={<Icon.Minus />} description="Dismiss this issue. Later reviews still check the rule." onSelect={() => act({ type: "status", status: "dismissed" })}>
                Dismiss this one
              </MenuItem>
              <MenuItem icon={<Icon.Close />} tone="danger" description="Dismiss it and turn the rule off for this project." onSelect={() => act({ type: "status", status: "dismissed", disableRule: true })}>
                Stop checking this rule
              </MenuItem>
            </>
          ) : (
            <MenuItem icon={<Icon.Minus />} description="It is not a problem." onSelect={() => act({ type: "status", status: "dismissed" })}>
              Dismiss
            </MenuItem>
          )}
        </>
      )}
      <MenuSeparator />
      <MenuLabel>Assign to</MenuLabel>
      <MenuItem checked={finding.assignee === me} onSelect={() => act({ type: "assign", assignee: me })}>
        Me ({me})
      </MenuItem>
      {ASSIGNEE_OPTIONS.map((who) => (
        <MenuItem key={who} checked={finding.assignee === who} onSelect={() => act({ type: "assign", assignee: who })}>
          {who}
        </MenuItem>
      ))}
      <AssignOther act={act} />
      {finding.assignee ? <MenuItem onSelect={() => act({ type: "assign", assignee: "" })}>Clear the assignee</MenuItem> : null}
    </Menu>
  );
}

function AssignOther({ act }: { act: (a: TriageAction) => void }) {
  const close = usePopoverClose();
  const [name, setName] = useState("");
  return (
    <form
      className="flex gap-2 px-1.5 pt-1.5 pb-1"
      onSubmit={(e) => {
        e.preventDefault();
        if (!name.trim()) return;
        act({ type: "assign", assignee: name.trim() });
        close();
      }}
    >
      <Input aria-label="Assign to someone else" placeholder="Someone else" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} className="h-9 text-[14px]" />
      <Button type="submit" size="sm" disabled={!name.trim()}>
        Assign
      </Button>
    </form>
  );
}

function Comments({ finding, projectId }: { finding: FindingOut; projectId: string }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const comments = useComments(open ? finding.id : null);
  const [body, setBody] = useState("");
  const name = useSession((s) => s.displayName) || "Guest";
  const add = useMutation({
    mutationFn: (text: string) => api.addComment(finding.id, currentName(), text),
    onSuccess: () => {
      setBody("");
      void queryClient.invalidateQueries({ queryKey: qk.comments(finding.id) });
      void queryClient.invalidateQueries({ queryKey: qk.findings(projectId) });
    },
  });
  const count = finding.comment_count;

  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} aria-expanded={false} className="flex h-10 w-full items-center gap-2 rounded-control px-2 text-left text-[15px] text-muted transition-colors hover:bg-surface-2 hover:text-ink">
        <Icon.Comment size={18} />
        {count ? `${count} ${count === 1 ? "comment" : "comments"}` : "Add a comment"}
      </button>
    );
  }
  return (
    <div>
      <button type="button" onClick={() => setOpen(false)} aria-expanded className="flex h-10 w-full items-center gap-2 rounded-control px-2 text-left text-[15px] font-medium text-ink transition-colors hover:bg-surface-2">
        <Icon.Comment size={18} />
        Comments
        <Icon.ChevronUp size={16} className="ml-auto text-muted" />
      </button>
      <div className="px-2 pb-1">
        {comments.isPending ? (
          <p className="flex items-center gap-2 py-2 text-[13px] text-muted">
            <Spinner className="size-3" /> Loading comments
          </p>
        ) : comments.isError ? (
          <ErrorText className="my-1">{errorMessage(comments.error)}</ErrorText>
        ) : (comments.data ?? []).length ? (
          <ul className="space-y-3 py-2">
            {(comments.data ?? []).map((c) => (
              <li key={c.id} className="flex gap-2">
                <PersonAvatar name={c.author_name} size={24} labelled={false} className="mt-px" />
                <div className="min-w-0 flex-1">
                  <p className="flex items-baseline gap-2 text-[14px]">
                    <span className="truncate font-semibold text-ink">{c.author_name}</span>
                    <span className="shrink-0 text-[13px] text-muted">{formatWhen(c.created_at)}</span>
                  </p>
                  <p className="mt-0.5 text-[15px] leading-snug whitespace-pre-wrap text-ink">{c.body}</p>
                </div>
              </li>
            ))}
          </ul>
        ) : null}
        <form
          className="mt-1"
          onSubmit={(e) => {
            e.preventDefault();
            if (body.trim()) add.mutate(body.trim());
          }}
        >
          <Textarea
            aria-label="Add a comment"
            rows={2}
            placeholder={`Comment as ${name}`}
            value={body}
            onChange={(e) => setBody(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && body.trim()) add.mutate(body.trim());
            }}
            className="resize-none text-[15px]"
          />
          <div className="mt-1.5 flex justify-end">
            <Button type="submit" size="xs" variant="primary" busy={add.isPending} disabled={!body.trim()}>
              Comment
            </Button>
          </div>
          <ErrorText className="mt-1.5">{add.error ? errorMessage(add.error) : null}</ErrorText>
        </form>
      </div>
    </div>
  );
}

export interface IssueCardProps {
  finding: FindingOut;
  project: ProjectDetail;
  /** "floating" beside a markup on the canvas (lifted, scrolls inside); "inline" in a panel (flat). */
  variant?: "floating" | "inline";
  /** Which evidence item is shown now; defaults to the canvas selection. */
  evidenceIndex?: number;
  /** Close the card (the canvas passes this); Escape inside the card calls it. */
  onClose?: () => void;
  className?: string;
}

export function IssueCard({ finding, project, variant = "inline", evidenceIndex, onClose, className }: IssueCardProps) {
  const projectId = project.project.id;
  const { triage, pending, error } = useIssueTriage(projectId);
  const ruleLists = useRuleLists(projectId);
  const notices = useNotices(projectId);
  const storeIndex = useCanvasStore((s) => (s.selection.findingId === finding.id ? s.selection.evidenceIndex : 0));
  const index = useMemo(() => revisionIndex(project), [project]);

  // Tell the Issues view that the canvas is showing this issue's card.
  const floating = variant === "floating";
  useLayoutEffect(() => {
    if (!floating) return;
    useFloatingIssue.getState().set(finding.id);
    return () => {
      if (useFloatingIssue.getState().id === finding.id) useFloatingIssue.getState().set(null);
    };
  }, [floating, finding.id]);

  const total = finding.evidence.length;
  const step = Math.min(Math.max(0, evidenceIndex ?? storeIndex), Math.max(0, total - 1));
  const ev = finding.evidence[step];
  const isAgent = finding.author_kind === "agent";
  const canStopRule = isAgent && !!finding.rule_id;
  const rule = useMemo(() => {
    for (const list of ruleLists.data ?? []) {
      const r = list.rules.find((x) => x.id === finding.rule_id);
      if (r) return r;
    }
    return null;
  }, [ruleLists.data, finding.rule_id]);
  const ruleText = finding.rule_text || rule?.text || null;
  const doc = finding.source_document_id ? project.company_documents.find((d) => d.id === finding.source_document_id) : project.company_documents.find((d) => d.file_name === finding.source_document_name);
  const notice = finding.notice_id ? notices.data?.find((n) => n.id === finding.notice_id) : undefined;
  const act = (a: TriageAction) => void triage(finding, a);
  const citations = useMemo(() => (finding.company_citations ?? []).map(findingCitation), [finding.company_citations]);
  const [source, setSource] = useState<SourceRef | null>(null);
  const closed = finding.status !== "open";

  // Escape closes the floating card when focus is inside it and no menu is open.
  const [root, setRoot] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (!root || !onClose) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    root.addEventListener("keydown", onKey);
    return () => root.removeEventListener("keydown", onKey);
  }, [root, onClose]);

  return (
    <article
      ref={setRoot}
      aria-label={`${issueNumber(finding)}: ${finding.title}`}
      // An agent's issue wears the AI frame (reference 2); a person's pin a plain rule.
      className={cn(
        "flex w-full flex-col overflow-hidden text-ink",
        isAgent ? "ai-border" : "border border-rule bg-surface",
        // Short enough to fit the drawing's viewer below the bar and tool row, so the footer stays in sight.
        floating ? "max-h-[min(calc(100dvh-280px),640px)] min-h-[260px] rounded-float shadow-pop" : "rounded-card shadow-none",
        className,
      )}
    >
      <header className="flex shrink-0 items-center gap-3 px-5 pt-5 pb-3">
        <AuthorAvatar finding={finding} size={32} />
        <div className="min-w-0 flex-1">
          <p className="truncate text-[16px] leading-6 font-medium" title={finding.author_name}>
            {finding.author_name}
          </p>
          <p className="truncate text-[14px] leading-5 text-muted">{formatDay(finding.created_at) || formatWhen(finding.created_at)}</p>
        </div>
        <span className="shrink-0 text-[13px] font-medium text-muted tabular-nums">{issueNumber(finding)}</span>
        {onClose && floating ? (
          <IconButton label="Close" size={32} className="-mr-2" onClick={onClose}>
            <Icon.Close size={18} />
          </IconButton>
        ) : null}
      </header>

      <div className={cn("scroll-thin min-h-0 flex-1 px-5 pb-2", floating && "overflow-y-auto")}>
        <h3 className="text-[18px] leading-[26px] font-semibold text-balance [overflow-wrap:anywhere]">{finding.title}</h3>
        {closed ? (
          <p className="mt-1.5 flex items-center gap-1.5 text-[14px] text-muted">
            <Chip tone={finding.status === "resolved" ? "ok" : "neutral"}>{STATUS_LABEL[finding.status]}</Chip>
            {finding.status_by ? `by ${finding.status_by}${finding.status_at ? `, ${formatWhen(finding.status_at)}` : ""}` : null}
          </p>
        ) : null}

        {finding.body ? (
          <section className="mt-4">
            <h4 className="label-caps">Summary</h4>
            <p className="mt-1.5 text-[16px] leading-[24px] whitespace-pre-wrap [overflow-wrap:anywhere]">{finding.body}</p>
          </section>
        ) : null}
        {finding.recommendation ? (
          <section className="mt-4">
            <h4 className="label-caps">Recommended actions</h4>
            <p className="mt-1.5 text-[16px] leading-[24px] whitespace-pre-wrap [overflow-wrap:anywhere]">{finding.recommendation}</p>
          </section>
        ) : null}

        {citations.length ? <CompanyCitationSections citations={citations} max={2} className="mt-4" /> : null}

        {finding.source_document_name || ruleText ? (
          <div className="mt-4 space-y-1.5 text-[15px] leading-snug">
            {finding.source_document_name ? (
              <Popover
                side="top"
                label="Guideline passage"
                className="w-[340px] p-4"
                trigger={(props) => (
                  <button {...props} type="button" className="inline-flex max-w-full items-center gap-1.5 text-left font-medium text-accent hover:underline">
                    <span className="truncate">
                      {finding.source_document_name}
                      {finding.source_page != null ? `, page ${finding.source_page}` : ""}
                    </span>
                    <span aria-hidden className="shrink-0 rounded-[4px] bg-danger-soft px-1 text-[10px] leading-4 font-bold text-danger">
                      PDF
                    </span>
                  </button>
                )}
              >
                <p className="text-[13px] text-muted">
                  From {finding.source_document_name}
                  {finding.source_page != null ? `, page ${finding.source_page}` : ""}
                </p>
                <blockquote className="mt-2 border-l-2 border-accent pl-3 text-[15px] leading-snug text-ink">
                  {finding.source_quote ? `“${finding.source_quote}”` : "The passage was not recorded for this issue."}
                </blockquote>
                <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1">
                  {finding.source_document_id ? (
                    <button
                      type="button"
                      onClick={() => setSource({ documentId: finding.source_document_id!, page: finding.source_page, quote: finding.source_quote, fileName: finding.source_document_name })}
                      className="inline-flex items-center gap-1.5 text-[14px] font-medium text-accent hover:underline"
                    >
                      Read it in the source
                    </button>
                  ) : null}
                  {doc?.file_url ? (
                    <a href={doc.file_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-[14px] font-medium text-accent hover:underline">
                      Open the file
                      <Icon.External size={14} />
                    </a>
                  ) : null}
                </div>
              </Popover>
            ) : null}
            {ruleText ? (
              <p className="text-muted [overflow-wrap:anywhere]">
                <span className="font-medium text-ink">Rule:</span> {ruleText}{" "}
                {rule ? (
                  <span className="text-[13px] whitespace-nowrap text-muted" title={rule.kind === "lookup" ? "Checked by an exact lookup in the element index, no model" : "Checked by model judgement on each sheet, with evidence required"}>
                    ({rule.kind === "lookup" ? "lookup" : "judged"})
                  </span>
                ) : null}
              </p>
            ) : null}
          </div>
        ) : null}

        {total ? (
          <div className="mt-4 flex min-h-11 items-center gap-1 rounded-control bg-surface-2 pr-1 pl-3">
            <button type="button" onClick={() => showIssue(finding, step)} title="Show on the drawing" className="flex min-w-0 flex-1 items-center gap-2 py-2 text-left text-[15px]">
              <Icon.Target size={18} className="shrink-0 text-muted" />
              <span className="shrink-0 font-semibold tabular-nums">{labelFor(index.get(ev.sheet_revision_id)) ?? "Sheet"}</span>
              {ev.label ? <span className="truncate text-muted">{ev.label}</span> : null}
            </button>
            {total > 1 ? (
              <span className="flex shrink-0 items-center">
                <span className="px-1 text-[14px] whitespace-nowrap text-muted tabular-nums">
                  {step + 1} of {total}
                </span>
                <IconButton label="Previous evidence" size={32} disabled={step === 0} onClick={() => showIssue(finding, step - 1)}>
                  <Icon.ChevronLeft size={18} />
                </IconButton>
                <IconButton label="Next evidence" size={32} disabled={step >= total - 1} onClick={() => showIssue(finding, step + 1)}>
                  <Icon.ChevronRight size={18} />
                </IconButton>
              </span>
            ) : null}
          </div>
        ) : null}
        {ev?.quote ? <p className="mt-2 text-[14px] leading-snug text-muted">“{ev.quote}”</p> : null}

        {finding.assignee || finding.notice_status || finding.low_confidence ? (
          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            {finding.assignee ? (
              <Chip>
                <Icon.User size={14} />
                <span className="max-w-[200px] truncate">{finding.assignee}</span>
              </Chip>
            ) : null}
            {finding.notice_status ? (
              <Chip tone={finding.notice_status === "approved" ? "ok" : finding.notice_status === "draft" ? "warn" : "neutral"}>
                Notice to {notice ? NOTICE_TO[notice.to_discipline] : "the consultant"}: {finding.notice_status === "approved" ? "approved" : finding.notice_status === "draft" ? "draft" : "discarded"}
              </Chip>
            ) : null}
            {finding.low_confidence ? <Chip tone="warn">Low confidence {Math.round(finding.confidence * 100)}%</Chip> : null}
          </div>
        ) : null}

        <div className="-mx-2 mt-3">
          <Comments finding={finding} projectId={projectId} />
        </div>
        <ErrorText className="mt-2">{error}</ErrorText>
      </div>

      <footer className="flex shrink-0 items-center gap-1 px-4 pt-2 pb-4">
        <IconButton label={finding.feedback === "up" ? "Useful (press again to clear)" : "This was useful"} tooltipSide="top" active={finding.feedback === "up"} aria-pressed={finding.feedback === "up"} onClick={() => act({ type: "feedback", value: "up" })}>
          <Icon.ThumbUp />
        </IconButton>
        <IconButton label={finding.feedback === "down" ? "Not useful (press again to clear)" : "This was not useful"} tooltipSide="top" active={finding.feedback === "down"} aria-pressed={finding.feedback === "down"} onClick={() => act({ type: "feedback", value: "down" })}>
          <Icon.ThumbDown />
        </IconButton>
        <span className="flex-1" />
        <TriageMenu finding={finding} canStopRule={canStopRule} act={act} busy={pending === "status" || pending === "assign"} />
      </footer>
      <SourceReader source={source} onClose={() => setSource(null)} />
    </article>
  );
}
