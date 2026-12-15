"use client";
/**
 * One issue as a compact row: who raised it, its number and title, where it
 * is, who it is assigned to and its status. Used under a checklist rule, in
 * the agents' work card and on the dashboard. Clicking selects the issue.
 */
import type { FindingOut } from "@/lib/api/types";
import { AuthorAvatar } from "@/components/agents/AgentAvatar";
import { Icon } from "@/components/ui/icons";
import { Chip, cn } from "@/components/ui/primitives";
import { STATUS_LABEL } from "./issue-utils";

/** The small mark for an issue's status: a red dot when open, a green tick when resolved, a dash when dismissed. */
export function StatusMark({ status, className }: { status: FindingOut["status"]; className?: string }) {
  return (
    <span role="img" aria-label={STATUS_LABEL[status]} title={STATUS_LABEL[status]} className={cn("flex size-5 shrink-0 items-center justify-center", className)}>
      {status === "open" ? <span className="size-2 rounded-full bg-markup" /> : status === "resolved" ? <Icon.Check size={16} className="text-ok" strokeWidth={2.25} /> : <Icon.Minus size={16} className="text-faint" />}
    </span>
  );
}

export interface IssueRowProps {
  finding: FindingOut;
  selected?: boolean;
  onSelect: (finding: FindingOut) => void;
  /** Sheet labels to show under the title, e.g. ["A-101", "S-501"]. Leave out to hide the line. */
  sheets?: string[];
  /** Hide the avatar when the row already sits under its author (a work card). */
  showAuthor?: boolean;
  className?: string;
}

export function IssueRow({ finding, selected = false, onSelect, sheets, showAuthor = true, className }: IssueRowProps) {
  const closed = finding.status !== "open";
  const meta = [sheets && sheets.length ? sheets.join(", ") : null, finding.comment_count ? `${finding.comment_count} ${finding.comment_count === 1 ? "comment" : "comments"}` : null].filter(Boolean);
  return (
    <button
      type="button"
      onClick={() => onSelect(finding)}
      aria-current={selected ? "true" : undefined}
      title={finding.title}
      className={cn(
        "group flex min-h-11 w-full items-start gap-3 rounded-control px-2 py-2.5 text-left transition-colors duration-75",
        selected ? "bg-accent-soft" : "hover:bg-surface-2 active:bg-sunken",
        className,
      )}
    >
      {showAuthor ? <AuthorAvatar finding={finding} size={24} labelled /> : null}
      <span className={cn("w-6 shrink-0 pt-px text-right text-[14px] leading-5 tabular-nums", selected ? "font-semibold text-accent" : "text-muted")}>{finding.number ?? "–"}</span>
      <span className="min-w-0 flex-1">
        <span className={cn("line-clamp-2 text-[15px] leading-[22px] [overflow-wrap:anywhere]", closed ? "text-muted" : "text-ink")}>{finding.title}</span>
        {meta.length || finding.assignee || finding.low_confidence ? (
          <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-muted">
            {meta.length ? <span className="tabular-nums">{meta.join(", ")}</span> : null}
            {finding.assignee ? (
              <Chip className="h-5 px-2 text-[12px]">
                <Icon.User size={12} />
                <span className="max-w-[120px] truncate">{finding.assignee}</span>
              </Chip>
            ) : null}
            {finding.low_confidence ? (
              <Chip tone="warn" className="h-5 px-2 text-[12px]">
                Low confidence
              </Chip>
            ) : null}
          </span>
        ) : null}
      </span>
      <StatusMark status={finding.status} className="mt-px" />
    </button>
  );
}
