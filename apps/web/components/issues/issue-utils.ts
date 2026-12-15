/**
 * Shared helpers for issues (the API calls them findings): selecting one and
 * moving the canvas to it, the sheets it touches, and status wording.
 */
import { create } from "zustand";
import type { FindingOut, FindingStatus } from "@/lib/api/types";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { labelFor, type RevisionRef } from "@/components/panels/project-utils";

export const STATUS_LABEL: Record<FindingStatus, string> = { open: "Open", resolved: "Resolved", dismissed: "Dismissed" };

/**
 * Select an issue and move the canvas to one of its evidence locations.
 *
 * Args:
 *     finding: The issue to show.
 *     evidenceIndex: Which evidence item to fit, e.g. 0 for the first.
 */
export function showIssue(finding: FindingOut, evidenceIndex = 0): void {
  const store = useCanvasStore.getState();
  if (!store.showLowConfidence && finding.low_confidence) store.setShowLowConfidence(true);
  store.selectFinding(finding.id, evidenceIndex);
  const ev = finding.evidence[evidenceIndex];
  if (ev) store.focus(ev.sheet_revision_id, ev.bbox_pt);
}

/** Return the labels of the sheets an issue points at, in evidence order, without repeats, e.g. ["A-101", "S-501"]. */
export function issueSheets(finding: FindingOut, index: Map<string, RevisionRef>): string[] {
  const out: string[] = [];
  for (const e of finding.evidence) {
    const label = labelFor(index.get(e.sheet_revision_id));
    if (label && !out.includes(label)) out.push(label);
  }
  return out;
}

/** The text for an issue's number, e.g. "Issue 12"; "Issue" when it has none yet. */
export function issueNumber(finding: Pick<FindingOut, "number">): string {
  return finding.number != null ? `Issue ${finding.number}` : "Issue";
}

/**
 * Which issue the canvas is showing a floating card for right now (null when
 * none). The floating card sets it; the Issues view reads it to decide
 * whether it must show the card itself.
 */
export const useFloatingIssue = create<{ id: string | null; set: (id: string | null) => void }>((set) => ({
  id: null,
  set: (id) => set({ id }),
}));
