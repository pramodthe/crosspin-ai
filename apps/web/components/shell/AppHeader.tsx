"use client";
/**
 * The header on the app's pages (docs/ui-redesign-v3.md): the workspace
 * home, the knowledge page and a project's dashboard. (The canvas has its own
 * bar, `ProjectBar`.)
 *
 * Left to right: the mark (to the workspace home), the workspace switcher,
 * a slash and the project's name with its menu inside a project; the page
 * tabs with a blue underline (Canvas, Dashboard, Company knowledge inside a project;
 * Home, Company knowledge on a workspace page); then the agents, the person's avatar
 * (settings and model status) and the green Run review on the right.
 *
 * 64px tall from 1024px up. Narrower, the tabs move to a second 48px row;
 * below 640px the agents collapse to a count. The layout lives in
 * `AppHeader.module.css`; which words and links it shows, in `header-model.ts`.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { NameDialog } from "@/app/p/[projectId]/name-dialog";
import { useWorkspace } from "@/lib/api/hooks";
import { useSession } from "@/lib/agui/session-store";
import { BrandMark } from "@/components/brand/BrandMark";
import { Icon } from "@/components/ui/icons";
import { Menu, MenuItem, MenuLabel, MenuSeparator, Tooltip } from "@/components/ui/overlays";
import { cn } from "@/components/ui/primitives";
import { AccountMenu } from "./AccountMenu";
import styles from "./AppHeader.module.css";
import { HeaderAgents } from "./HeaderAgents";
import { headerTabs, type HeaderProject, type HeaderTab, type NavKey } from "./header-model";
import { RunReviewButton } from "./RunReviewButton";

export type { HeaderProject, NavKey };

export interface AppHeaderProps {
  /** The workspace this page belongs to; null for a project from before workspaces, or an error page. */
  workspaceId: string | null;
  /** Set inside a project: its name leads and the tabs are Canvas, Dashboard and Knowledge. */
  project?: HeaderProject | null;
  /** The tab of the page showing. */
  active: NavKey;
  /** Open the page's own display-name dialog. Leave out and the header shows its own. */
  onChangeName?: () => void;
  /** On the canvas of a project with no workspace, Knowledge opens the panel instead of another page. */
  onKnowledge?: () => void;
}

/** A quiet trigger for the header's menus: text and a chevron, a soft fill on hover. */
const MENU_TRIGGER =
  "flex h-10 min-w-0 items-center gap-1.5 rounded-control px-2.5 text-left transition-colors duration-100 hover:bg-sunken active:bg-rule aria-expanded:bg-sunken";

function Tabs({ tabs, active, label, onKnowledge }: { tabs: HeaderTab[]; active: NavKey; label: string; onKnowledge?: () => void }) {
  return (
    <nav aria-label={label} className={styles.tabs}>
      {tabs.map((tab) => {
        const on = tab.key === active;
        const className = cn(
          "relative flex shrink-0 items-center rounded-[6px] px-3 text-[15px] font-medium whitespace-nowrap transition-colors duration-100 focus-visible:-outline-offset-[6px]",
          on ? "text-accent" : "text-muted hover:text-ink",
        );
        const underline = <span aria-hidden className={cn("absolute inset-x-3 bottom-0 h-0.5 rounded-t-full", on ? "bg-accent" : "bg-transparent")} />;
        // A project without a workspace shows Knowledge as a panel beside the canvas.
        if (tab.key === "knowledge" && onKnowledge && !on) {
          return (
            <button key={tab.key} type="button" onClick={onKnowledge} className={className}>
              {tab.label}
              {underline}
            </button>
          );
        }
        return (
          <Link key={tab.key} href={tab.href} aria-current={on ? "page" : undefined} className={className}>
            {tab.label}
            {underline}
          </Link>
        );
      })}
    </nav>
  );
}

/** The workspace's name as a menu: home, knowledge, start page. */
function WorkspaceSwitcher({ workspaceId, name, prominent, className }: { workspaceId: string | null; name: string; prominent: boolean; className?: string }) {
  const router = useRouter();
  return (
    <Menu
      label="Workspace menu"
      className="w-[248px]"
      trigger={(props) => (
        <button {...props} type="button" className={cn(MENU_TRIGGER, className)}>
          <span className={cn("min-w-0 truncate", prominent ? "text-[17px] font-semibold text-ink" : "max-w-[200px] text-[15px] font-medium text-muted")}>{name}</span>
          <Icon.ChevronDown size={16} className="shrink-0 text-muted" />
        </button>
      )}
    >
      {workspaceId ? (
        <>
          <MenuItem icon={<Icon.Home />} onSelect={() => router.push(`/w/${workspaceId}`)}>
            Workspace home
          </MenuItem>
          <MenuItem icon={<Icon.Knowledge />} onSelect={() => router.push(`/w/${workspaceId}/knowledge`)}>
            Company knowledge
          </MenuItem>
          <MenuSeparator />
        </>
      ) : null}
      <MenuItem icon={<Icon.ArrowRight />} onSelect={() => router.push("/")}>
        Start page
      </MenuItem>
    </Menu>
  );
}

/** The project's name as a menu: copy its link, rename (later), open another project. */
function ProjectSwitcher({ project, workspaceId }: { project: HeaderProject; workspaceId: string | null }) {
  const router = useRouter();
  const workspace = useWorkspace(workspaceId);
  const [copied, setCopied] = useState(false);
  const others = (workspace.data?.projects ?? []).filter((p) => p.id !== project.id).slice(0, 6);
  return (
    <Menu
      label="Project menu"
      className="w-[280px]"
      trigger={(props) => (
        <button {...props} type="button" className={cn(MENU_TRIGGER, "min-w-[72px] shrink")} title={project.name || undefined} aria-label={project.name ? `${project.name}: project menu` : "Project menu"}>
          {project.name ? <span className="min-w-0 truncate text-[17px] font-semibold text-ink">{project.name}</span> : <span aria-hidden className="h-4 w-36 rounded-full bg-sunken" />}
          <Icon.ChevronDown size={16} className="shrink-0 text-muted" />
        </button>
      )}
    >
      <MenuItem
        icon={copied ? <Icon.Check /> : <Icon.Link />}
        keepOpen
        description={copied ? "Copied. Anyone with the link can open the project." : "Anyone with the link can open the project."}
        onSelect={() => {
          void navigator.clipboard?.writeText(`${window.location.origin}/p/${project.id}`).then(() => setCopied(true));
        }}
      >
        Copy project link
      </MenuItem>
      <MenuItem icon={<Icon.Pencil />} disabled description="Not available yet">
        Rename project
      </MenuItem>
      {workspaceId ? (
        <>
          <MenuSeparator />
          {others.length ? <MenuLabel>Open another project</MenuLabel> : null}
          {others.map((p) => (
            <MenuItem key={p.id} icon={<Icon.Folder />} description={`${p.is_demo ? "Sample, " : ""}${p.open_issues} open ${p.open_issues === 1 ? "issue" : "issues"}`} onSelect={() => router.push(`/p/${p.id}`)}>
              <span className="block truncate">{p.name}</span>
            </MenuItem>
          ))}
          <MenuItem icon={<Icon.Home />} onSelect={() => router.push(`/w/${workspaceId}`)}>
            All projects
          </MenuItem>
        </>
      ) : (
        <>
          <MenuSeparator />
          <MenuItem icon={<Icon.ArrowRight />} onSelect={() => router.push("/")}>
            Start page
          </MenuItem>
        </>
      )}
    </Menu>
  );
}

export function AppHeader({ workspaceId, project, active, onChangeName, onKnowledge }: AppHeaderProps) {
  const workspace = useWorkspace(workspaceId);
  const loadIdentity = useSession((s) => s.loadIdentity);
  const [ownDialog, setOwnDialog] = useState(false);
  useEffect(() => {
    loadIdentity();
  }, [loadIdentity]);

  const changeName = onChangeName ?? (() => setOwnDialog(true));
  const workspaceName = workspace.data?.workspace.name ?? (workspaceId ? "Workspace" : "Crosspin AI");
  const home = workspaceId ? `/w/${workspaceId}` : "/";
  const tabs = headerTabs(workspaceId, project);

  return (
    <header data-tabs={tabs.length ? undefined : "none"} className={cn(styles.header, "relative shrink-0 border-b border-rule bg-surface text-ink")}>
      {/* The canvas has no page title of its own: the project's name is its heading. */}
      {project && active === "canvas" ? <h1 className="sr-only">{project.name}</h1> : null}

      <div className={styles.left}>
        <Tooltip label={workspaceId ? "Workspace home" : "Start page"}>
          <Link
            href={home}
            aria-label={workspaceId ? `${workspaceName}: workspace home` : "Crosspin AI: start page"}
            className="flex size-10 shrink-0 items-center justify-center rounded-control transition-colors duration-100 hover:bg-sunken"
          >
            <BrandMark size={26} />
          </Link>
        </Tooltip>

        {project ? (
          <>
            {workspaceId ? (
              <>
                {/* Inside a project the workspace's name needs room: from 1280px. Narrower, the mark leads home. */}
                <WorkspaceSwitcher workspaceId={workspaceId} name={workspaceName} prominent={false} className="ml-1 hidden min-w-[96px] shrink-[4] xl:flex" />
                <span aria-hidden className="hidden shrink-0 px-0.5 text-[18px] font-light text-rule-strong xl:block">
                  /
                </span>
              </>
            ) : null}
            <ProjectSwitcher project={project} workspaceId={workspaceId} />
            {project.isDemo ? (
              <Tooltip label="12 Example Street, Sampleton is a made-up project. Its errors are planted.">
                <span tabIndex={0} className="ml-1 hidden h-[22px] shrink-0 items-center rounded-full border border-rule px-2 text-[12px] font-medium text-muted sm:inline-flex">
                  Sample
                </span>
              </Tooltip>
            ) : null}
          </>
        ) : (
          <WorkspaceSwitcher workspaceId={workspaceId} name={workspaceName} prominent className="ml-1" />
        )}
      </div>

      {tabs.length ? <Tabs tabs={tabs} active={active} label={project ? "Project pages" : "Workspace pages"} onKnowledge={onKnowledge} /> : null}

      <div className={styles.right}>
        {project ? <HeaderAgents projectId={project.id} /> : null}
        <AccountMenu onChangeName={changeName} workspaceId={workspaceId} />
        {project ? <RunReviewButton projectId={project.id} onCanvas={active === "canvas"} /> : null}
      </div>

      {onChangeName ? null : <NameDialog open={ownDialog} onClose={() => setOwnDialog(false)} />}
    </header>
  );
}
