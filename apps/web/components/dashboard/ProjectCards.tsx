"use client";
/**
 * The workspace's projects as large white cards (docs/ui-redesign-v3.md):
 * each with a preview of its first sheet, its name, open issues, last review
 * and sheets. "New project" is a card in the grid as well as a button in the
 * page's title row, and "Open demo project" adds a fresh copy of the demo.
 * Both put the project in this workspace and open it.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type ComponentProps } from "react";
import { api } from "@/lib/api/client";
import { qk, useProject } from "@/lib/api/hooks";
import type { ProjectSummary } from "@/lib/api/types";
import { currentRevision, groupSheets, formatWhen } from "@/components/panels/project-utils";
import { SheetThumb, thumbHeight } from "@/components/panels/SheetThumb";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { Popover } from "@/components/ui/overlays";
import { Button, Chip, cn, ErrorText, Input, Label } from "@/components/ui/primitives";
import { formatCount } from "./derive";
import { Skeleton, useMeasuredWidth } from "./parts";

type TriggerProps = Parameters<ComponentProps<typeof Popover>["trigger"]>[0];

const PREVIEW_H = 132; // the backdrop the first sheet sits on
const PREVIEW_PAD = 14;

/** The first sheet of a project on a canvas-grey backdrop, sized to fit; a quiet note when there is no sheet yet. */
function FirstSheet({ projectId, sheetCount }: { projectId: string; sheetCount: number }) {
  const project = useProject(projectId);
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const first = project.data ? groupSheets(project.data.sheets)[0]?.sheets[0] : undefined;
  const revision = first ? currentRevision(first) : null;
  // Fit the page inside the backdrop, keeping its proportions.
  const ratio = revision ? thumbHeight(revision, 1000) / 1000 : Math.SQRT1_2;
  const thumbW = Math.max(0, Math.floor(Math.min(width - PREVIEW_PAD * 2, (PREVIEW_H - PREVIEW_PAD * 2) / ratio)));

  return (
    <div ref={ref} className="relative flex items-center justify-center overflow-hidden rounded-t-[9px] border-b border-rule bg-canvas" style={{ height: PREVIEW_H }}>
      {project.isPending && sheetCount > 0 ? (
        <Skeleton className="h-[70%] w-[64%] rounded-[3px]" />
      ) : revision && thumbW > 0 ? (
        <span className="rounded-[3px] shadow-sheet">
          <SheetThumb revision={revision} width={thumbW} className="!rounded-[3px] !border-0" />
        </span>
      ) : (
        <span className="flex flex-col items-center gap-1.5 text-center text-meta text-muted">
          <span className="flex size-8 items-center justify-center rounded-full border border-rule bg-surface text-faint">
            <Icon.Upload size={16} />
          </span>
          {project.isError ? "The preview could not be loaded" : "No sheets yet"}
        </span>
      )}
      {first ? (
        <span className="absolute bottom-2 left-2 rounded-[5px] bg-surface/95 px-1.5 py-px text-meta font-medium text-muted shadow-[0_0_0_1px_var(--rule)]">{first.sheet_number}</span>
      ) : null}
    </div>
  );
}

function ProjectCard({ project }: { project: ProjectSummary }) {
  const open = project.open_issues;
  return (
    <li className="group relative flex min-w-0 flex-col rounded-card border border-rule bg-surface transition-[border-color,box-shadow] hover:border-rule-strong hover:shadow-float">
      <FirstSheet projectId={project.id} sheetCount={project.sheet_count} />
      <div className="flex flex-1 flex-col px-3 pt-2.5 pb-2.5">
        <div className="flex items-start gap-2">
          <h3 className="min-w-0 flex-1 text-secondary font-semibold text-ink">
            {/* The whole card opens the project; the link's hit area is stretched over it. */}
            <Link href={`/p/${project.id}`} className="line-clamp-1 rounded-[4px] [overflow-wrap:anywhere] after:absolute after:inset-0 after:rounded-card" title={project.name}>
              {project.name}
            </Link>
          </h3>
          {project.is_demo ? <Chip title="A made-up house with planted errors">Sample</Chip> : null}
        </div>
        <p className="mt-1 flex items-center gap-1.5 text-meta text-muted tabular-nums">
          <span aria-hidden className={cn("size-1.5 shrink-0 rounded-full", open ? "bg-markup" : "bg-ok")} />
          <span className={open ? "font-medium text-ink" : undefined}>{open ? `${formatCount(open)} open` : "Nothing open"}</span>
          <span aria-hidden>·</span>
          <span>
            {formatCount(project.sheet_count)} {project.sheet_count === 1 ? "sheet" : "sheets"}
          </span>
        </p>
        <div className="mt-1.5 flex items-center justify-between gap-2">
          <p className="min-w-0 truncate text-meta text-muted tabular-nums">{project.last_review_at ? `Reviewed ${formatWhen(project.last_review_at)}` : "Not reviewed yet"}</p>
          <Link
            href={`/p/${project.id}/dashboard`}
            aria-label={`Dashboard of ${project.name}`}
            title="Project dashboard"
            className="relative z-[1] -mr-1.5 -mb-1 inline-flex size-7 shrink-0 items-center justify-center rounded-control text-muted transition-colors hover:bg-sunken hover:text-ink"
          >
            <Icon.Dashboard size={15} />
          </Link>
        </div>
      </div>
    </li>
  );
}

/**
 * The New project form in a popover, opened from a button or from the card in the grid.
 *
 * Args:
 *     variant: "button" for the title row; "card" for the dashed card at the end of the grid.
 */
export function NewProject({ workspaceId, variant = "button" }: { workspaceId: string; variant?: "button" | "card" }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: (n: string) => api.createProject(n, workspaceId),
    onSuccess: (p) => {
      void queryClient.invalidateQueries({ queryKey: qk.workspace(workspaceId) });
      router.push(`/p/${p.id}`);
    },
  });
  const trigger = (props: TriggerProps) =>
    variant === "card" ? (
      <button
        {...props}
        type="button"
        className="flex h-full min-h-[140px] w-full flex-col items-center justify-center gap-2 rounded-card border border-dashed border-rule-strong bg-transparent px-4 text-center transition-colors hover:border-accent/50 hover:bg-accent-soft/40"
      >
        <span className="flex size-8 items-center justify-center rounded-full bg-accent-soft text-accent">
          <Icon.Plus size={18} />
        </span>
        <span>
          <span className="block text-secondary font-semibold text-ink">New project</span>
          <span className="mt-0.5 block max-w-[30ch] text-meta text-muted">Name it, then upload the PDF sets you already have.</span>
        </span>
      </button>
    ) : (
      <Button {...props} variant="primary" size="md">
        <Icon.Plus size={16} />
        New project
      </Button>
    );
  return (
    <Popover align={variant === "card" ? "start" : "end"} label="New project" className="w-[320px]" trigger={trigger}>
      <form
        className="p-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (name.trim()) create.mutate(name.trim());
        }}
      >
        <Label htmlFor={`ws-new-project-${variant}`}>Project name</Label>
        <Input id={`ws-new-project-${variant}`} data-autofocus placeholder="e.g. 4 Hill Rd" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
        <p className="mt-2 text-secondary text-muted">Then upload your PDF sets on the canvas. Anyone with the project link can open it.</p>
        <ErrorText className="mt-2">{create.error ? errorMessage(create.error) : null}</ErrorText>
        <Button type="submit" variant="primary" size="md" className="mt-3 w-full" busy={create.isPending} disabled={!name.trim()}>
          Create the project
        </Button>
      </form>
    </Popover>
  );
}

/** A button that adds a fresh copy of the demo project to the workspace and opens it, with the reason when it fails. */
export function OpenDemoButton({ workspaceId, variant = "secondary", size = "lg" }: { workspaceId: string; variant?: "primary" | "secondary"; size?: "md" | "lg" }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const demo = useMutation({
    mutationFn: () => api.openDemo(workspaceId),
    onSuccess: (p) => {
      void queryClient.invalidateQueries({ queryKey: qk.workspace(workspaceId) });
      router.push(`/p/${p.id}`);
    },
  });
  return (
    <span className="inline-flex flex-col items-start gap-2">
      <Button variant={variant} size={size} busy={demo.isPending} onClick={() => demo.mutate()}>
        Open demo project
      </Button>
      <ErrorText>{demo.error ? `${errorMessage(demo.error)}. The demo was not added.` : null}</ErrorText>
    </span>
  );
}

/** The grid of project cards, ending with the New project card; skeleton cards while the workspace loads. */
export function ProjectGrid({ workspaceId, projects, loading }: { workspaceId: string; projects: ProjectSummary[] | undefined; loading: boolean }) {
  const list = projects ?? [];
  if (loading) {
    return (
      <div aria-busy="true" aria-label="Loading the projects" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {[0, 1, 2].map((i) => (
          <div key={i} aria-hidden className="overflow-hidden rounded-card border border-rule bg-surface">
            <Skeleton className="h-[208px] w-full rounded-none" />
            <div className="p-4">
              <Skeleton className="h-4 w-44 max-w-full" />
              <Skeleton className="mt-4 h-8 w-full" />
            </div>
          </div>
        ))}
      </div>
    );
  }
  return (
    <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
      {list.map((p) => (
        <ProjectCard key={p.id} project={p} />
      ))}
      <li className="min-w-0">
        <NewProject workspaceId={workspaceId} variant="card" />
      </li>
      {list.length === 0 ? (
        <li className="flex min-w-0 flex-col justify-center rounded-card border border-rule bg-surface px-7 py-7 sm:min-h-[330px] lg:col-span-2">
          <p className="text-card-title font-semibold text-ink">Or start with the demo</p>
          <p className="mt-1.5 max-w-[52ch] text-body text-muted">
            The demo is a made-up house, 12 Example Street, with errors planted for the agents to find. Open it to see a full review, a revision and a drafted notice in a few clicks.
          </p>
          <div className="mt-4">
            <OpenDemoButton workspaceId={workspaceId} variant="primary" size="md" />
          </div>
        </li>
      ) : null}
    </ul>
  );
}
