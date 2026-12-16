"use client";
/**
 * The right panel (docs/ui-redesign-v3.md section 2; references 4 and 5): one
 * 400 px card that floats on a soft violet and blue glow, showing one of five
 * views chosen from the 56 px icon rail at the window's right edge: Review
 * (the prompt box and the agents' work), Feedback (the issues), Checklist,
 * Knowledge and Changes. The card is resizable from its left edge; choosing
 * the active icon again folds it away, leaving the rail.
 *
 * On a narrow screen the rail turns into a row of tabs above the view, and
 * the panel fills the screen when it is in view.
 */
import { useMemo, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { useFindings, useRuleLists } from "@/lib/api/hooks";
import type { ProjectDetail } from "@/lib/api/types";
import { useSession } from "@/lib/agui/session-store";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { ReviewView } from "@/components/chat/ReviewView";
import { Icon } from "@/components/ui/icons";
import { Tooltip } from "@/components/ui/overlays";
import { cn } from "@/components/ui/primitives";
import { ChangesView, useAllChanges } from "./ChangesView";
import { ChecklistView } from "./ChecklistView";
import { InspectorsView } from "./InspectorsView";
import { IssuesView } from "./IssuesView";
import { KnowledgeView } from "./KnowledgeView";
import { RIGHT_MAX, RIGHT_MIN, useLayout, type RightView } from "./layout-store";
import { isCompanyRule } from "./checklist";

export const VIEWS: { view: RightView; label: string; icon: ReactNode }[] = [
  { view: "review", label: "Review", icon: <Icon.Review /> },
  { view: "issues", label: "Feedback", icon: <Icon.Issues /> },
  { view: "checklist", label: "Checklist", icon: <Icon.Checklist /> },
  { view: "inspectors", label: "Inspectors", icon: <Icon.Inspectors /> },
  { view: "knowledge", label: "Knowledge", icon: <Icon.Guidelines /> },
  { view: "changes", label: "Changes", icon: <Icon.Changes /> },
];

function Rail({ project }: { project: ProjectDetail }) {
  const projectId = project.project.id;
  const view = useLayout((s) => s.rightView);
  const open = useLayout((s) => s.rightOpen);
  const toggleRight = useLayout((s) => s.toggleRight);
  const findings = useFindings(projectId);
  const lists = useRuleLists(projectId);
  const showLow = useCanvasStore((s) => s.showLowConfidence);
  const running = useSession((s) => s.chat.running);
  const { changes } = useAllChanges(project);

  const openIssues = useMemo(() => (findings.data ?? []).filter((f) => f.status === "open" && (showLow || !f.low_confidence)).length, [findings.data, showLow]);
  // Only a project's own uploads wait for confirmation; company checks are switched on or off in the company library.
  const toConfirm = useMemo(() => (lists.data ?? []).reduce((n, l) => n + l.rules.filter((r) => !r.confirmed && !isCompanyRule(r, l)).length, 0), [lists.data]);
  const changeCount = changes.reduce((n, c) => n + c.element_changes.length + c.regions.length, 0);

  const badge = (v: RightView): { text: string; label: string; tone: string } | null => {
    if (v === "issues" && openIssues) return { text: openIssues > 99 ? "99+" : String(openIssues), label: `${openIssues} open`, tone: "bg-markup text-white" };
    if (v === "knowledge" && toConfirm) return { text: String(toConfirm), label: `${toConfirm} to confirm`, tone: "bg-warn text-white" };
    if (v === "changes" && changeCount) return { text: String(changeCount), label: `${changeCount} changes`, tone: "bg-ink text-surface" };
    return null;
  };

  return (
    <nav
      aria-label="Panel views"
      className="order-first flex h-14 shrink-0 items-center justify-around gap-1 border-b border-rule bg-surface px-2 lg:order-none lg:h-auto lg:w-14 lg:flex-col lg:justify-start lg:gap-2 lg:border-b-0 lg:border-l lg:px-0 lg:py-3"
    >
      {VIEWS.map((v) => {
        const active = open && view === v.view;
        const b = badge(v.view);
        return (
          <Tooltip key={v.view} label={v.label} side="left">
            <button
              type="button"
              aria-label={b ? `${v.label}, ${b.label}` : v.label}
              aria-pressed={active}
              onClick={() => toggleRight(v.view)}
              className={cn("relative flex size-10 items-center justify-center rounded-control transition-colors duration-100", active ? "bg-accent-soft text-accent" : "text-muted hover:bg-sunken hover:text-ink")}
            >
              {v.icon}
              {b ? <span aria-hidden className={cn("absolute -top-1 -right-1 flex h-[18px] min-w-[18px] items-center justify-center rounded-full px-1 text-[11px] leading-none font-semibold tabular-nums ring-2 ring-surface", b.tone)}>{b.text}</span> : null}
              {/* The agents are at work: a small pulsing dot on Review. */}
              {v.view === "review" && running ? <span aria-hidden className="drc-pulse absolute top-1 right-1 size-2 rounded-full bg-ok ring-2 ring-surface" /> : null}
            </button>
          </Tooltip>
        );
      })}
    </nav>
  );
}

export function RightPanel({ project, className }: { project: ProjectDetail; className?: string }) {
  const view = useLayout((s) => s.rightView);
  const open = useLayout((s) => s.rightOpen);
  const width = useLayout((s) => s.rightWidth);
  const setRightWidth = useLayout((s) => s.setRightWidth);

  const startResize = (e: ReactPointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = width;
    const move = (ev: PointerEvent) => setRightWidth(startW + (startX - ev.clientX));
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      document.body.style.cursor = "";
      setRightWidth(useLayout.getState().rightWidth, true);
    };
    document.body.style.cursor = "col-resize";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  return (
    <div className={cn("min-h-0 w-full shrink-0 flex-col lg:w-auto lg:flex-row", className)}>
      <div className={cn("relative min-h-0 min-w-0 flex-1 lg:w-[var(--right-w)] lg:flex-none lg:py-3 lg:pr-3 lg:pl-1", open ? "flex" : "flex lg:hidden")} style={{ ["--right-w" as string]: `${width}px` }}>
        {/* The soft glow the panel floats on (wide screens only). */}
        <div aria-hidden className="ai-glow hidden lg:block" style={{ ["--glow-x1" as string]: "85%", ["--glow-y1" as string]: "88%", ["--glow-x2" as string]: "20%", ["--glow-y2" as string]: "8%", ["--glow-blur" as string]: "40px" }} />
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize the panel"
          aria-valuemin={RIGHT_MIN}
          aria-valuemax={RIGHT_MAX}
          aria-valuenow={width}
          tabIndex={0}
          onPointerDown={startResize}
          onKeyDown={(e) => {
            if (e.key === "ArrowLeft") setRightWidth(width + 16, true);
            if (e.key === "ArrowRight") setRightWidth(width - 16, true);
          }}
          className="absolute top-3 bottom-3 -left-1 z-10 hidden w-2 cursor-col-resize rounded-full transition-colors hover:bg-accent/25 focus-visible:bg-accent/30 focus-visible:outline-none lg:block"
        />
        <aside aria-label={VIEWS.find((v) => v.view === view)?.label} className="relative z-[1] flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-surface lg:rounded-float lg:border lg:border-rule lg:shadow-float">
          {view === "review" ? <ReviewView project={project} /> : null}
          {view === "issues" ? <IssuesView project={project} /> : null}
          {view === "checklist" ? <ChecklistView project={project} /> : null}
          {view === "inspectors" ? <InspectorsView project={project} /> : null}
          {view === "knowledge" ? <KnowledgeView project={project} /> : null}
          {view === "changes" ? <ChangesView project={project} /> : null}
        </aside>
      </div>
      <Rail project={project} />
    </div>
  );
}
