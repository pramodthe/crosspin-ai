"use client";
/**
 * The tool pill that floats over the top left corner of the canvas: the
 * canvas tools as outline icons, the snap switch, and Layers, which opens the
 * layer toggles and the overlay picker in a popover. The tools are the
 * canvas's own (`TOOL_DEFS`): picking one here is the same as pressing its
 * key on the canvas.
 */
import type { ReactNode } from "react";
import type { ProjectDetail } from "@/lib/api/types";
import { useCanvasStore, type Tool } from "@/lib/store/canvas-store";
import { TOOL_DEFS } from "@/components/canvas/CanvasChrome";
import { Icon } from "@/components/ui/icons";
import { Popover, Tooltip } from "@/components/ui/overlays";
import { cn } from "@/components/ui/primitives";
import { LayersPanel } from "./LayersPanel";

const TOOL_ICON: Partial<Record<Tool, ReactNode>> = {
  pan: <Icon.Move />,
  select: <Icon.Select />,
  measure: <Icon.Measure />,
  area: <Icon.Area />,
  pin: <Icon.Pin />,
  calibrate: <Icon.Target />,
};

const BUTTON =
  "relative inline-flex size-8 shrink-0 items-center justify-center rounded-[6px] transition-colors duration-100 disabled:cursor-not-allowed disabled:opacity-35 [&_svg]:size-[18px]";

function pick(tool: Tool) {
  const s = useCanvasStore.getState();
  if (s.alignPick) s.setAlignPick(null);
  s.setTool(tool);
}

export function ViewerToolbar({ project }: { project: ProjectDetail }) {
  const tool = useCanvasStore((s) => s.tool);
  const snap = useCanvasStore((s) => s.snapEnabled);
  const hasSheet = useCanvasStore((s) => !!s.activeSheetRevisionId);
  const overlay = useCanvasStore((s) => s.overlay);

  return (
    <div role="toolbar" aria-label="Canvas tools" className="scroll-thin pointer-events-auto flex h-10 shrink-0 items-center gap-0.5 overflow-x-auto rounded-card border border-rule bg-surface px-1 shadow-float">
      {TOOL_DEFS.map((t) => {
        const on = tool === t.tool;
        return (
          <Tooltip key={t.tool} label={t.label} shortcut={t.keys}>
            <button
              type="button"
              aria-label={t.label}
              aria-pressed={on}
              aria-keyshortcuts={t.keys}
              disabled={!hasSheet && t.tool !== "pan"}
              onClick={() => pick(t.tool)}
              className={cn(BUTTON, on ? "bg-accent-soft text-accent" : "text-ink hover:bg-sunken")}
            >
              {TOOL_ICON[t.tool] ?? t.icon}
            </button>
          </Tooltip>
        );
      })}
      <span aria-hidden className="mx-1 h-5 w-px shrink-0 bg-rule" />
      <Tooltip label={snap ? "Snap to lines: on" : "Snap to lines: off"}>
        <button type="button" aria-label="Snap to lines" aria-pressed={snap} onClick={() => useCanvasStore.getState().setSnapEnabled(!snap)} className={cn(BUTTON, snap ? "bg-accent-soft text-accent" : "text-ink hover:bg-sunken")}>
          <Icon.Snap />
        </button>
      </Tooltip>
      <Popover
        label="Layers"
        className="w-[min(340px,calc(100vw-16px))]"
        trigger={(props, open) => (
          <button {...props} type="button" className={cn("inline-flex h-8 shrink-0 items-center gap-1.5 rounded-[6px] px-2 text-secondary font-medium transition-colors", open || overlay ? "bg-accent-soft text-accent" : "text-ink hover:bg-sunken")}>
            <Icon.Layers size={18} />
            Layers
            {overlay ? <span role="img" aria-label="An overlay is on" className="size-2 rounded-full bg-accent" /> : null}
          </button>
        )}
      >
        <LayersPanel project={project} />
      </Popover>
    </div>
  );
}
