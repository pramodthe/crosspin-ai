"use client";
/**
 * The canvas the workspace places in the centre (docs/ui-redesign-v3.md section 2).
 *
 * Default export. Everything except the two props comes from the canvas store
 * and the query hooks. Konva and PDF.js need the browser, so the real
 * workspace is loaded on the client only.
 */
import dynamic from "next/dynamic";
import type { ReactNode } from "react";
import type { FindingOut, ProjectDetail } from "@/lib/api/types";

/** What the canvas hands to the issue card it floats beside a selected markup. */
export interface IssueCardContext {
  finding: FindingOut;
  /** Which evidence item of the finding is shown on the canvas now. */
  evidenceIndex: number;
  /** Close the card and clear the selection. */
  close: () => void;
}

export interface CanvasStageProps {
  project: ProjectDetail;
  /** Renders the card for the selected issue; the canvas positions it next to the markup. */
  issueCard?: (ctx: IssueCardContext) => ReactNode;
  /**
   * "floating" (default): the tool pill and the sheet chip float over the drawing.
   * "external": the page shows the tool row and the sheet's name itself (the
   * workspace's viewer card, docs/ui-redesign-v3.md section 2), so the canvas
   * leaves them out and keeps only the zoom and read-out pills.
   */
  chrome?: "floating" | "external";
}

const CanvasWorkspace = dynamic(() => import("./CanvasWorkspace"), {
  ssr: false,
  loading: () => <div className="dot-grid flex h-full items-center justify-center text-secondary text-muted">Opening the canvas…</div>,
});

export default function CanvasStage(props: CanvasStageProps) {
  return <CanvasWorkspace {...props} />;
}
