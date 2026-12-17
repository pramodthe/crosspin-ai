"use client";
/**
 * The project workspace (docs/ui-redesign-v3.md section 2; references 4 and
 * 5): the top bar, the drawing in a white viewer card with its tool row, and
 * one right panel on a soft glow with its icon rail. There is no left panel:
 * sheets are the bar's sheet menu, layers a popover from the tool row.
 * Dropping a PDF anywhere on the drawing uploads it.
 *
 * On a narrow screen the drawing and the panel take turns, chosen from a bar
 * at the bottom.
 *
 * The chat controller lives here, not in the Review view, so a review keeps
 * running while the right panel shows something else.
 */
import dynamic from "next/dynamic";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
import { useFindings, useProject } from "@/lib/api/hooks";
import { ApiError } from "@/lib/api/client";
import type { ProjectDetail } from "@/lib/api/types";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { useSession } from "@/lib/agui/session-store";
import { initialChatState } from "@/lib/agui/chat-state";
import { randomHexId } from "@/lib/agui/input";
import type { IssueCardContext } from "@/components/canvas/CanvasStage";
import { AgentDetailSheet } from "@/components/agents/AgentDetailSheet";
import { useChatController } from "@/components/chat/use-chat";
import { IssueCard } from "@/components/issues/IssueCard";
import { showIssue } from "@/components/issues/issue-utils";
import { parseBBox } from "@/components/knowledge/knowledge-utils";
import { clearCanvasMark, showOnCanvas } from "@/components/knowledge/open-target";
import { RIGHT_VIEWS, useLayout, WIDE_QUERY, type Column, type RightView } from "@/components/panels/layout-store";
import { currentRevision, firstSheetToOpen, revisionIndex } from "@/components/panels/project-utils";
import { RightPanel } from "@/components/panels/RightPanel";
import { useUploadDrawings } from "@/components/panels/UploadDrawings";
import { ViewerToolbar } from "@/components/panels/ViewerToolbar";
import { ProjectBar } from "@/components/shell/ProjectBar";
import { Icon } from "@/components/ui/icons";
import { Button, buttonClass, cn, Spinner } from "@/components/ui/primitives";
import { useMediaQuery } from "@/components/ui/use-media";
import { NameDialog } from "./name-dialog";

const CanvasStage = dynamic(() => import("@/components/canvas/CanvasStage"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center gap-2 bg-canvas text-secondary text-muted">
      <Spinner /> Loading the drawing
    </div>
  ),
});

const COLUMNS: { column: Column; label: string; icon: ReactNode }[] = [
  { column: "canvas", label: "Drawing", icon: <Icon.Canvas /> },
  { column: "panel", label: "Review", icon: <Icon.Review /> },
];

function hasFiles(e: DragEvent): boolean {
  return Array.from(e.dataTransfer?.types ?? []).includes("Files");
}

function Shell({ project }: { project: ProjectDetail }) {
  const projectId = project.project.id;
  useChatController(project);
  const findings = useFindings(projectId);
  const column = useLayout((s) => s.column);
  const setColumn = useLayout((s) => s.setColumn);
  const wide = useMediaQuery(WIDE_QUERY);
  const selectedIssue = useCanvasStore((s) => s.selection.findingId);
  const upload = useUploadDrawings(projectId);
  const [dragging, setDragging] = useState(0);
  const [nameOpen, setNameOpen] = useState(false);

  useEffect(() => {
    useLayout.getState().load();
    if (!useSession.getState().displayName) setNameOpen(true);
  }, []);

  // A link from a notice ("...?findings=<id>") opens that issue once the issues have loaded.
  const linked = useRef(false);
  useEffect(() => {
    if (linked.current || !findings.data) return;
    linked.current = true;
    const id = new URLSearchParams(window.location.search).get("findings")?.split(",")[0];
    const target = id ? findings.data.find((f) => f.id === id) : undefined;
    if (target) showIssue(target);
  }, [findings.data]);

  // Links from the dashboard and the knowledge page: "?sheet=A-101" opens that sheet, "?rev=<id>&bbox=x0,y0,x1,y1"
  // fits and marks a place on a sheet revision, and "?panel=knowledge" shows a right-panel view.
  const placed = useRef(false);
  useEffect(() => {
    if (placed.current) return;
    placed.current = true;
    const params = new URLSearchParams(window.location.search);
    const panel = params.get("panel");
    if (panel && RIGHT_VIEWS.includes(panel as RightView)) useLayout.getState().showRight(panel as RightView);
    const rev = params.get("rev");
    const sheetNumber = params.get("sheet");
    const sheet = sheetNumber ? project.sheets.find((s) => s.sheet_number.toLowerCase() === sheetNumber.toLowerCase()) : undefined;
    const target = rev && revisionIndex(project).has(rev) ? rev : sheet ? (currentRevision(sheet)?.id ?? null) : null;
    if (target) showOnCanvas(target, parseBBox(params.get("bbox")));
    if (target && panel) useLayout.getState().setColumn("panel");
    else if (target) useLayout.getState().setColumn("canvas");
  }, [project]);

  // The mark such a link leaves on the sheet goes once the person selects something else.
  useEffect(
    () =>
      useCanvasStore.subscribe((s, prev) => {
        if (s.selection.findingId !== prev.selection.findingId || s.selection.elementIds !== prev.selection.elementIds) clearCanvasMark();
      }),
    [],
  );

  // On a narrow screen the canvas card is out of sight while the panel is up: show the issue in Feedback.
  useEffect(() => {
    const layout = useLayout.getState();
    if (!wide && selectedIssue && layout.column === "panel" && layout.rightView !== "issues") layout.showRight("issues");
  }, [selectedIssue, wide]);

  const issueCard = useCallback((ctx: IssueCardContext) => <IssueCard finding={ctx.finding} evidenceIndex={ctx.evidenceIndex} onClose={ctx.close} project={project} variant="floating" />, [project]);

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-canvas text-ink">
      <ProjectBar project={project} onUpload={upload.pick} onChangeName={() => setNameOpen(true)} />
      {upload.element}

      {/* The drawing fills everything under the bar; the panel docks beside it. */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <main
          aria-label="Drawing"
          className={cn("relative z-[1] min-h-0 min-w-0 flex-1", column === "canvas" ? "flex" : "hidden lg:flex")}
          onDragEnter={(e) => {
            if (!hasFiles(e)) return;
            e.preventDefault();
            setDragging((n) => n + 1);
          }}
          onDragOver={(e) => {
            if (hasFiles(e)) e.preventDefault();
          }}
          onDragLeave={(e) => {
            if (hasFiles(e)) setDragging((n) => Math.max(0, n - 1));
          }}
          onDrop={(e) => {
            if (!hasFiles(e)) return;
            e.preventDefault();
            setDragging(0);
            upload.choose(e.dataTransfer.files?.[0] ?? null);
          }}
        >
          {/* The canvas, edge to edge, with the tools floating over its top left corner. */}
          <div className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
            <div className="relative min-h-0 flex-1">
              <CanvasStage project={project} issueCard={issueCard} chrome="external" />
              <div className="pointer-events-none absolute top-3 left-3 z-10 flex max-w-[calc(100%-24px)]">
                <ViewerToolbar project={project} />
              </div>
            </div>
            {dragging > 0 ? (
              <div className="pointer-events-none absolute inset-3 z-30 flex flex-col items-center justify-center gap-3 rounded-card border-2 border-dashed border-accent bg-accent-soft/90 text-center">
                <Icon.Upload size={28} className="text-accent" />
                <p className="px-4 text-card-title font-semibold text-ink">Drop the PDF to upload it</p>
                <p className="text-secondary text-muted">Each page becomes a sheet at true scale.</p>
              </div>
            ) : null}
          </div>
        </main>
        <RightPanel project={project} className={column === "panel" ? "flex" : "hidden lg:flex"} />
      </div>

      <nav aria-label="Workspace columns" className="grid h-16 shrink-0 grid-cols-2 border-t border-rule bg-surface lg:hidden">
        {COLUMNS.map((c) => (
          <button
            key={c.column}
            type="button"
            aria-pressed={column === c.column}
            onClick={() => setColumn(c.column)}
            className={cn("flex flex-col items-center justify-center gap-1 text-compact font-medium transition-colors", column === c.column ? "text-accent" : "text-muted hover:text-ink")}
          >
            {c.icon}
            {c.label}
          </button>
        ))}
      </nav>

      <NameDialog open={nameOpen} onClose={() => setNameOpen(false)} />
      <AgentDetailSheet />
    </div>
  );
}

export function Workspace({ projectId }: { projectId: string }) {
  const project = useProject(projectId);
  const loadIdentity = useSession((s) => s.loadIdentity);

  // Start each project with a clean canvas and chat.
  useEffect(() => {
    const canvas = useCanvasStore.getState();
    if (canvas.projectId !== projectId) {
      useCanvasStore.setState({
        activeSheetRevisionId: null,
        overlay: null,
        alignPick: null,
        highlights: [],
        changeHighlights: [],
        liveMeasure: null,
        agentPresence: [],
        recentEvents: [],
        selection: { elementIds: [], elements: [], findingId: null, evidenceIndex: 0 },
      });
      useSession.setState({ changes: [], uploads: [], chat: initialChatState(randomHexId()) });
      canvas.setProject(projectId);
    }
  }, [projectId]);

  useEffect(() => {
    loadIdentity();
  }, [loadIdentity]);

  // Open the first ready sheet when nothing valid is active.
  const data = project.data;
  useEffect(() => {
    if (!data) return;
    const active = useCanvasStore.getState().activeSheetRevisionId;
    if (active && revisionIndex(data).has(active)) return;
    const first = firstSheetToOpen(data);
    if (first) useCanvasStore.getState().setActiveSheet(first);
  }, [data]);

  if (project.isPending) {
    return (
      <div className="flex h-dvh items-center justify-center gap-2 bg-canvas text-secondary text-muted">
        <Spinner /> Opening the project
      </div>
    );
  }
  if (project.isError || !data) {
    const notFound = project.error instanceof ApiError && project.error.status === 404;
    return (
      <div className="flex h-dvh flex-col items-center justify-center gap-3 bg-paper px-6 text-center">
        <h1 className="text-page-title font-semibold tracking-[-0.02em]">{notFound ? "This project was not found" : "The project could not be loaded"}</h1>
        <p className="max-w-[46ch] text-body text-muted">
          {notFound
            ? "Check the link. Project links cannot be guessed, so a typo leads nowhere."
            : `${project.error instanceof Error ? project.error.message : "Unknown error"}. Check that the API is running, then try again.`}
        </p>
        <div className="mt-3 flex gap-2">
          {!notFound ? (
            <Button variant="primary" size="md" onClick={() => project.refetch()}>
              Try again
            </Button>
          ) : null}
          <Link href="/" className={buttonClass("secondary", "md")}>
            Go to the start page
          </Link>
        </div>
      </div>
    );
  }

  return <Shell project={data} />;
}
