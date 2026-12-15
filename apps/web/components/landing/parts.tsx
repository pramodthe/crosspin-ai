/**
 * Static pieces that look like the product, for the landing page's pictures:
 * an agent's avatar, the issue card (reference 2), the "Thinking..." step
 * timeline (reference 1), the prompt box, and the PDF viewer's header and
 * tool row.
 *
 * They carry fixed sample content and do nothing when clicked, so the
 * pictures are `aria-hidden` where they are used and described in words.
 */
import {
  ArrowUp,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Cloud,
  Crosshair,
  Ellipsis,
  Highlighter,
  Info,
  Maximize2,
  MessageCircle,
  PenLine,
  Redo2,
  SquarePen,
  ThumbsDown,
  ThumbsUp,
  Trash,
  Undo2,
  type LucideIcon,
} from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/components/ui/cn";
import { agentIdentity, type AgentIdentity } from "@/lib/agents/identity";
import { keepWhole } from "./drawing";

/** The four agents as the landing page shows them. */
export const AGENTS = {
  coordinator: agentIdentity("coordinator"),
  architecture: agentIdentity("architecture"),
  company: agentIdentity("company-assistant"),
  cross: agentIdentity("cross-discipline"),
} as const;

/** Lucide's outline style, as everywhere in the product: 20 px, stroke 1.75. */
export const ICON = { size: 20, strokeWidth: 1.75 } as const;

/** An agent's avatar: its colour with its glyph in white. */
export function AgentAvatar({ agent, size = 36 }: { agent: AgentIdentity; size?: number }) {
  return (
    <span
      className="inline-flex shrink-0 items-center justify-center rounded-full text-white"
      style={{ width: size, height: size, background: agent.colour, boxShadow: `0 0 0 3px color-mix(in srgb, ${agent.colour} 16%, transparent)` }}
    >
      <svg
        width={size * 0.5}
        height={size * 0.5}
        viewBox="0 0 16 16"
        aria-hidden="true"
        fill={agent.glyph.filled ? "currentColor" : "none"}
        stroke={agent.glyph.filled ? "none" : "currentColor"}
        strokeWidth="1.7"
        strokeLinejoin="round"
        strokeLinecap="round"
      >
        <path d={agent.glyph.d} />
      </svg>
    </span>
  );
}

/** A person's avatar: initials on a soft tint. */
export function PersonAvatar({ initials, tint, size = 32 }: { initials: string; tint: string; size?: number }) {
  return (
    <span
      className="inline-flex shrink-0 items-center justify-center rounded-full text-[12px] font-semibold text-ink ring-2 ring-white"
      style={{ width: size, height: size, background: tint }}
    >
      {initials}
    </span>
  );
}

/** The red "PDF" file badge. */
export function PdfBadge({ className }: { className?: string }) {
  return <span className={cn("inline-flex h-[18px] items-center rounded-[4px] bg-[#E5484D] px-1 text-[9px] leading-none font-bold tracking-[0.02em] text-white", className)}>PDF</span>;
}

/** A citation link with its PDF badge, as in the issue and lesson cards. */
export function Cite({ children }: { children: ReactNode }) {
  return (
    <span className="whitespace-nowrap">
      <span className="text-accent">{children}</span> <PdfBadge className="relative -top-px" />
    </span>
  );
}

function StaticIconButton({ icon: Icon, className }: { icon: LucideIcon; className?: string }) {
  return (
    <span className={cn("inline-flex size-9 items-center justify-center rounded-control text-muted", className)}>
      <Icon {...ICON} />
    </span>
  );
}

/** The viewer's header: file name, revision menu, and the expand and more buttons. */
export function ViewerHeader({ fileName, revision }: { fileName: string; revision: string }) {
  return (
    <div className="flex h-14 items-center gap-3 border-b border-rule px-4">
      <PdfBadge />
      <span className="truncate text-[15px] font-medium text-ink">{fileName}</span>
      <span className="inline-flex shrink-0 items-center gap-1 text-[15px] text-muted">
        {revision}
        <ChevronDown size={16} strokeWidth={1.75} />
      </span>
      <span className="flex-1" />
      <span className="hidden items-center sm:flex">
        <StaticIconButton icon={Maximize2} className="size-8" />
        <StaticIconButton icon={Ellipsis} className="size-8" />
      </span>
    </div>
  );
}

/** The viewer's tool row: markup tools, then undo, redo and delete. */
export function ToolRow({ compact = false }: { compact?: boolean }) {
  const tools: LucideIcon[] = [Cloud, PenLine, Highlighter, Crosshair];
  return (
    <div className="flex h-14 items-center gap-0.5 border-b border-rule px-3">
      <StaticIconButton icon={SquarePen} className="text-ink" />
      <span className="mx-0.5 inline-flex h-9 items-center gap-0.5 px-1">
        <span className="size-[18px] rounded-[5px] bg-markup" />
        <ChevronDown size={14} strokeWidth={1.75} className="text-faint" />
      </span>
      <span className="mx-2 h-6 w-px bg-rule" />
      {tools.map((t, i) => (
        <StaticIconButton key={i} icon={t} className={cn(compact && i > 1 && "hidden sm:inline-flex")} />
      ))}
      <StaticIconButton icon={Undo2} className="hidden sm:inline-flex" />
      <StaticIconButton icon={Redo2} className="hidden sm:inline-flex" />
      <StaticIconButton icon={Trash} className="hidden md:inline-flex" />
    </div>
  );
}

export interface IssueCardProps {
  agent: AgentIdentity;
  date: string;
  title: string;
  summary: ReactNode;
  actions: ReactNode;
  /** The evidence line, e.g. "A-101, grid A". */
  evidence?: string;
  className?: string;
}

/**
 * The issue card (reference 2): the gradient frame, the agent's avatar, name
 * and date, a bold title, SUMMARY, RECOMMENDED ACTIONS, thumbs and Triage.
 */
export function IssueCard({ agent, date, title, summary, actions, evidence, className }: IssueCardProps) {
  return (
    <article className={cn("ai-border p-5 text-ink sm:p-6", className)}>
      <header className="flex items-center gap-3">
        <AgentAvatar agent={agent} size={36} />
        <div className="min-w-0">
          <p className="text-[16px] leading-5 font-medium">{agent.name}</p>
          <p className="mt-0.5 text-[14px] leading-5 text-muted">{date}</p>
        </div>
      </header>
      <h3 className="mt-4 text-[18px] leading-[26px] font-semibold text-balance">{keepWhole(title)}</h3>
      <p className="label-caps mt-4">Summary</p>
      <div className="mt-1.5 text-[15px] leading-[23px] sm:text-[16px] sm:leading-6">{summary}</div>
      <p className="label-caps mt-4">Recommended actions</p>
      <div className="mt-1.5 text-[15px] leading-[23px] sm:text-[16px] sm:leading-6">{actions}</div>
      {evidence ? (
        <div className="mt-4 flex items-center gap-2 rounded-control bg-surface-2 px-3 py-2 text-[14px] text-muted">
          <span className="min-w-0 flex-1 truncate">{keepWhole(evidence)}</span>
          <span className="tabular-nums">1 of 2</span>
          <ChevronLeft size={16} strokeWidth={1.75} className="text-faint" />
          <ChevronRight size={16} strokeWidth={1.75} />
        </div>
      ) : null}
      <footer className="mt-5 flex items-center gap-1">
        <StaticIconButton icon={ThumbsUp} className="-ml-2" />
        <StaticIconButton icon={ThumbsDown} />
        <span className="flex-1" />
        <span className="inline-flex h-10 items-center gap-2 rounded-control border border-rule-strong bg-surface px-4 text-[15px] font-medium text-ink">
          <MessageCircle size={18} strokeWidth={1.75} className="text-[#F97316]" />
          Triage
        </span>
      </footer>
    </article>
  );
}

export interface TimelineStep {
  icon: LucideIcon;
  title: string;
  detail: string;
  /** "done" steps are grey with a tick when `ticks` is on; the "active" one is dark. */
  state: "done" | "active";
}

/**
 * The agent work timeline (reference 1): icon, title and a grey line of
 * detail per step, joined by a thin vertical line.
 */
export function Timeline({ steps, ticks = false }: { steps: TimelineStep[]; ticks?: boolean }) {
  return (
    <ol className="relative">
      {steps.map((s, i) => {
        const last = i === steps.length - 1;
        const Icon = s.icon;
        const active = s.state === "active";
        return (
          <li key={s.title} className="relative flex gap-3.5 pb-5 last:pb-0">
            {/* the thin line joining this step to the next */}
            {!last ? <span aria-hidden="true" className="absolute top-8 bottom-1 left-[11px] w-px bg-rule-strong" /> : null}
            <span className={cn("relative mt-0.5 flex size-6 shrink-0 items-center justify-center", active ? "text-ink" : "text-faint")}>
              <Icon size={22} strokeWidth={1.6} />
            </span>
            <div className="min-w-0 flex-1">
              <p className={cn("flex items-center gap-2 text-[16px] leading-6 sm:text-[17px]", active ? "font-medium text-ink" : "text-muted")}>
                <span className={cn(active && "drc-shimmer")}>{s.title}</span>
                {ticks && s.state === "done" ? <Check size={16} strokeWidth={2.25} className="text-ok" aria-label="done" /> : null}
              </p>
              <p className={cn("mt-0.5 text-[14px] leading-[21px] sm:text-[15px] sm:leading-[22px]", active ? "text-ink/80" : "text-[#6B7280]")}>{s.detail}</p>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** The prompt box: large text and a round blue send button. */
export function PromptBox({ text }: { text: string }) {
  return (
    <div className="rounded-card border border-rule bg-surface p-4 shadow-[0_1px_2px_rgb(17_24_39/0.04)] sm:p-5">
      <p className="text-[17px] leading-[26px] text-ink sm:text-[19px] sm:leading-[28px]">{text}</p>
      <div className="mt-3 flex items-center justify-end gap-3">
        <Info size={22} strokeWidth={1.5} className="text-faint" />
        <span className="flex size-10 items-center justify-center rounded-[10px] bg-accent text-white">
          <ArrowUp size={22} strokeWidth={2} />
        </span>
      </div>
    </div>
  );
}

/** A white drawing sheet card: paper with a soft lift, the sheet's SVG inside. */
export function SheetCard({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("overflow-hidden rounded-[6px] border border-rule bg-white shadow-sheet", className)}>{children}</div>;
}
