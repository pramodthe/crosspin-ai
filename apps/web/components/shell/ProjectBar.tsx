"use client";
/**
 * The project workspace's top bar (docs/ui-redesign-v3.md section 2), 64 px:
 *
 *     ←  12 Example Street ▾   A-101 Ground floor plan ▾   Rev B ▾      ◉◉◉◉  (you)  [Run review ▾]
 *
 * The back arrow leads to the project list. The project's name opens a menu
 * (dashboard, knowledge, copy link, other projects). The sheet menu lists
 * every sheet with its preview and open issues, and uploads more; the
 * revision menu switches between revisions of the open sheet. On the right:
 * the agents' avatars, the person's avatar (settings and model status), and
 * the one green Run review.
 *
 * Below 640 px the project's name and the agents fold away; the sheet menu,
 * the revision and Run review stay.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { useFindings, useWorkspace } from "@/lib/api/hooks";
import type { ProjectDetail } from "@/lib/api/types";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { currentRevision, revisionIndex, sheetTitle } from "@/components/panels/project-utils";
import { SheetsPanel, openIssuesByRevision } from "@/components/panels/SheetsPanel";
import { Icon } from "@/components/ui/icons";
import { Menu, MenuItem, MenuLabel, MenuSeparator, Popover, Tooltip } from "@/components/ui/overlays";
import { cn } from "@/components/ui/primitives";
import { AccountMenu } from "./AccountMenu";
import { HeaderAgents } from "./HeaderAgents";
import { knowledgeHref } from "./header-model";
import { RunReviewButton } from "./RunReviewButton";

/** A quiet trigger for the bar's menus: text and a chevron, a soft fill on hover. */
const TRIGGER =
  "flex h-8 min-w-0 items-center gap-1.5 rounded-control px-2 text-left transition-colors duration-100 hover:bg-sunken aria-expanded:bg-sunken";

function ProjectMenu({ project }: { project: ProjectDetail }) {
  const router = useRouter();
  const p = project.project;
  const workspace = useWorkspace(p.workspace_id ?? null);
  const [copied, setCopied] = useState(false);
  const others = (workspace.data?.projects ?? []).filter((x) => x.id !== p.id).slice(0, 5);
  return (
    <Menu
      label="Project menu"
      className="w-[300px]"
      trigger={(props) => (
        <button {...props} type="button" className={cn(TRIGGER, "hidden max-w-[min(420px,30vw)] shrink sm:flex")} title={p.name}>
          <span className="min-w-0 truncate text-secondary font-semibold text-ink">{p.name}</span>
          {p.is_demo ? <span className="hidden shrink-0 rounded-full bg-sunken px-2 py-0.5 text-meta font-medium text-muted lg:inline">Sample</span> : null}
          <Icon.ChevronDown size={16} className="shrink-0 text-muted" />
        </button>
      )}
    >
      <MenuItem icon={<Icon.Dashboard />} description="What needs attention, how the reviews went" onSelect={() => router.push(`/p/${p.id}/dashboard`)}>
        Project dashboard
      </MenuItem>
      {p.workspace_id ? (
        <MenuItem icon={<Icon.Knowledge />} description="Your practice's library, its graph, search and lessons" onSelect={() => router.push(knowledgeHref(p.id, p.workspace_id))}>
          Company knowledge
        </MenuItem>
      ) : null}
      <MenuItem
        icon={copied ? <Icon.Check /> : <Icon.Link />}
        keepOpen
        description={copied ? "Copied. Anyone with the link can open the project." : "Anyone with the link can open the project."}
        onSelect={() => {
          void navigator.clipboard?.writeText(`${window.location.origin}/p/${p.id}`).then(() => setCopied(true));
        }}
      >
        Copy project link
      </MenuItem>
      {others.length ? (
        <>
          <MenuSeparator />
          <MenuLabel>Other projects</MenuLabel>
          {others.map((o) => (
            <MenuItem key={o.id} icon={<Icon.Folder />} description={`${o.open_issues} open ${o.open_issues === 1 ? "issue" : "issues"}`} onSelect={() => router.push(`/p/${o.id}`)}>
              <span className="block truncate">{o.name}</span>
            </MenuItem>
          ))}
        </>
      ) : null}
    </Menu>
  );
}

/** "A-101 Ground floor plan ▾": every sheet with its preview and open issues, and Upload PDF. */
function SheetMenu({ project, onUpload }: { project: ProjectDetail; onUpload: () => void }) {
  const activeId = useCanvasStore((s) => s.activeSheetRevisionId);
  const index = useMemo(() => revisionIndex(project), [project]);
  const findings = useFindings(project.project.id);
  const active = activeId ? index.get(activeId) : undefined;
  const openHere = activeId ? (openIssuesByRevision(findings.data ?? [], false).get(activeId) ?? 0) : 0;
  const number = active?.revision.sheet_number ?? (active ? `Page ${active.revision.page_index + 1}` : null);
  const title = active ? sheetTitle(active.sheet?.title || active.revision.title) : null;

  return (
    <Popover
      label="Sheets"
      className="w-[min(440px,calc(100vw-16px))]"
      trigger={(props) => (
        <button {...props} type="button" className={cn(TRIGGER, "max-w-[min(420px,52vw)]")} aria-label={number ? `${number}: choose a sheet` : "Choose a sheet"}>
          <Icon.Sheets size={16} className="shrink-0 text-muted" />
          {number ? (
            <span className="flex min-w-0 items-baseline gap-2">
              <span className="shrink-0 text-secondary font-semibold text-ink">{number}</span>
              {title ? <span className="hidden truncate text-secondary text-muted md:inline">{title}</span> : null}
            </span>
          ) : (
            <span className="text-secondary font-medium text-muted">{project.sheets.length ? "Choose a sheet" : "No sheets yet"}</span>
          )}
          {openHere ? (
            <span className="ml-0.5 hidden h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-markup px-1 text-[10px] leading-none font-semibold text-white tabular-nums sm:inline-flex" aria-label={`${openHere} open issues on this sheet`}>
              {openHere}
            </span>
          ) : null}
          <Icon.ChevronDown size={16} className="shrink-0 text-muted" />
        </button>
      )}
    >
      {(close) => (
        <SheetsPanel
          project={project}
          onUpload={() => {
            close();
            onUpload();
          }}
          onOpened={close}
        />
      )}
    </Popover>
  );
}

/** "Rev B ▾": the revisions of the open sheet, newest first. Plain text when there is only one. */
function RevisionMenu({ project }: { project: ProjectDetail }) {
  const activeId = useCanvasStore((s) => s.activeSheetRevisionId);
  const index = useMemo(() => revisionIndex(project), [project]);
  const active = activeId ? index.get(activeId) : undefined;
  const sheet = active?.sheet ?? null;
  if (!active) return null;
  const revisions = sheet ? [...sheet.revisions].reverse() : [active.revision];
  const label = active.revision.revision ? `Rev ${active.revision.revision}` : "No revision";
  const latest = sheet ? currentRevision(sheet) : null;
  if (revisions.length < 2) {
    return <span className="hidden h-8 shrink-0 items-center px-2 text-secondary text-muted tabular-nums sm:flex">{label}</span>;
  }
  return (
    <Menu
      label="Revisions of this sheet"
      className="w-[240px]"
      trigger={(props) => (
        <button {...props} type="button" className={cn(TRIGGER, "shrink-0")}>
          <span className="text-secondary font-medium text-ink tabular-nums">{label}</span>
          <Icon.ChevronDown size={16} className="shrink-0 text-muted" />
        </button>
      )}
    >
      {revisions.map((r) => (
        <MenuItem
          key={r.id}
          checked={r.id === active.revision.id}
          description={r.id === latest?.id ? "Latest" : r.revision_conflict ? "Waiting for confirmation" : undefined}
          onSelect={() => {
            const s = useCanvasStore.getState();
            s.setActiveSheet(r.id);
            s.focus(r.id, null);
          }}
        >
          {r.revision ? `Rev ${r.revision}` : "No revision"}
        </MenuItem>
      ))}
    </Menu>
  );
}

export interface ProjectBarProps {
  project: ProjectDetail;
  /** Open the file picker to upload a PDF set. */
  onUpload: () => void;
  /** Open the display-name dialog. */
  onChangeName: () => void;
}

export function ProjectBar({ project, onUpload, onChangeName }: ProjectBarProps) {
  const p = project.project;
  const back = p.workspace_id ? `/w/${p.workspace_id}` : "/";
  return (
    <header className="relative z-20 flex h-12 shrink-0 items-center gap-1 border-b border-rule bg-surface pr-3 pl-2">
      {/* The canvas has no page title of its own: the project's name is its heading. */}
      <h1 className="sr-only">{p.name}</h1>
      <Tooltip label={p.workspace_id ? "All projects" : "Start page"}>
        <Link href={back} aria-label={p.workspace_id ? "Back to all projects" : "Back to the start page"} className="flex size-8 shrink-0 items-center justify-center rounded-control text-muted transition-colors hover:bg-sunken hover:text-ink">
          <Icon.ArrowLeft size={18} />
        </Link>
      </Tooltip>
      <ProjectMenu project={project} />
      <span aria-hidden className="mx-1 hidden h-5 w-px shrink-0 bg-rule sm:block" />
      <SheetMenu project={project} onUpload={onUpload} />
      <RevisionMenu project={project} />

      <span className="min-w-2 flex-1" />

      <div className="hidden items-center sm:flex">
        <HeaderAgents projectId={p.id} />
      </div>
      <AccountMenu onChangeName={onChangeName} workspaceId={p.workspace_id ?? null} />
      <span className="ml-2">
        <RunReviewButton projectId={p.id} onCanvas />
      </span>
    </header>
  );
}
