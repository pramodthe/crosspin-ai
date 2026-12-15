"use client";
/**
 * Changes view (R10.2 to R10.4): what changed between revisions, per sheet,
 * with old and new values. The list comes from this session's uploads and
 * agent events plus `GET /sheets/{id}/changes` for every sheet with more than
 * one revision. Clicking a change highlights it on the canvas and moves there.
 */
import { useQueries } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import type { ElementChange, ProjectDetail, RevisionChanges } from "@/lib/api/types";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { useSession } from "@/lib/agui/session-store";
import { changesToHighlights } from "@/lib/agui/effects";
import { Icon } from "@/components/ui/icons";
import { Button, Chip, EmptyState, LoadingLine, PanelHeader, type Tone } from "@/components/ui/primitives";
import { describeChange } from "./changes-utils";
import { CollapseRight } from "./CollapseRight";
import { compareSheetNumbers, currentRevision } from "./project-utils";

// The same meaning as the clouds on the drawing: added green, removed red, changed amber.
const KIND_TONE: Record<ElementChange["kind"], Tone> = { added: "ok", removed: "danger", changed: "warn", moved: "neutral" };
const KIND_LABEL: Record<ElementChange["kind"], string> = { added: "Added", removed: "Removed", changed: "Changed", moved: "Moved" };

function show(c: RevisionChanges, highlight: ReturnType<typeof changesToHighlights>) {
  const store = useCanvasStore.getState();
  store.setChangeHighlights(highlight);
  if (!store.overlayVisibility.changes) store.setOverlayVisibility("changes", true);
  const first = highlight[0];
  store.focus(first?.sheetRevisionId ?? c.new_revision_id, first?.bboxPt ?? null);
}

function single(c: RevisionChanges, part: { element?: ElementChange; region?: RevisionChanges["regions"][number] }): RevisionChanges {
  return { ...c, element_changes: part.element ? [part.element] : [], regions: part.region ? [part.region] : [] };
}

const ROW = "flex min-h-11 w-full items-start gap-3 rounded-control px-3 py-2.5 text-left transition-colors hover:bg-surface-2 active:bg-sunken";

/** Collect every known revision comparison: fetched ones, then this session's (which win for the same pair). */
export function useAllChanges(project: ProjectDetail): { changes: RevisionChanges[]; loading: boolean } {
  const sessionChanges = useSession((s) => s.changes);
  const multi = project.sheets.filter((s) => s.revisions.length > 1);
  const fetched = useQueries({
    queries: multi.map((s) => ({
      queryKey: ["changes", s.id, currentRevision(s)?.id ?? "none"],
      queryFn: () => api.changes(s.id),
      staleTime: 60_000,
      retry: 0,
    })),
  });
  const byKey = new Map<string, RevisionChanges>();
  const key = (c: RevisionChanges) => `${c.sheet_id}:${c.old_revision_id}:${c.new_revision_id}`;
  for (const q of fetched) if (q.data) byKey.set(key(q.data), q.data);
  for (const c of sessionChanges) byKey.set(key(c), c);
  return { changes: Array.from(byKey.values()).sort((a, b) => compareSheetNumbers(a.sheet_number, b.sheet_number)), loading: fetched.some((q) => q.isPending) };
}

export function ChangesView({ project }: { project: ProjectDetail }) {
  const { changes: all, loading } = useAllChanges(project);
  const highlighted = useCanvasStore((s) => s.changeHighlights.length > 0);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PanelHeader leading={<CollapseRight />} title="Changes" description="What changed between revisions. Select a change to see it clouded on the drawing.">
        {highlighted ? (
          <Button size="xs" variant="ghost" onClick={() => useCanvasStore.getState().setChangeHighlights([])}>
            Clear
          </Button>
        ) : null}
      </PanelHeader>
      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto pb-8">
        {all.length === 0 ? (
          loading ? (
            <LoadingLine>Comparing revisions</LoadingLine>
          ) : (
            <EmptyState icon={<Icon.Changes />} title="No revision changes yet">
              Upload a new revision of a sheet to see what changed{project.project.is_demo ? ". On the demo, use “Upload revision B” in the Review panel" : ""}.
            </EmptyState>
          )
        ) : (
          all.map((c) => {
            const highlights = changesToHighlights([c]);
            const count = c.element_changes.length + c.regions.length;
            return (
              <section key={`${c.sheet_id}:${c.new_revision_id}`} className="border-b border-rule px-2 pt-4 pb-3 last:border-b-0">
                <header className="flex min-h-9 items-center gap-2 px-3">
                  <h3 className="text-[17px] font-semibold">{c.sheet_number}</h3>
                  <span className="inline-flex items-center gap-1 text-[14px] text-muted tabular-nums">
                    Rev {c.old_revision ?? "–"}
                    <Icon.ArrowRight size={14} className="text-faint" />
                    Rev {c.new_revision ?? "–"}
                  </span>
                  <span className="flex-1" />
                  <Button size="xs" variant="ghost" disabled={!count} onClick={() => show(c, highlights)}>
                    Show all {count}
                  </Button>
                </header>
                {count === 0 ? (
                  <p className="px-3 pb-2 text-[15px] text-muted">No differences were found between these revisions.</p>
                ) : (
                  <ul>
                    {c.element_changes.map((e, i) => {
                      const d = describeChange(e);
                      return (
                        <li key={`e${i}`}>
                          <button type="button" className={ROW} onClick={() => show(c, changesToHighlights([single(c, { element: e })]))}>
                            <Chip tone={KIND_TONE[e.kind]} className="mt-px w-[68px] justify-center">
                              {KIND_LABEL[e.kind]}
                            </Chip>
                            <span className="min-w-0 flex-1">
                              <span className="block text-[15px] leading-[22px]">{d.what}</span>
                              {d.values.map(([from, to], j) => (
                                <span key={j} className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[14px] leading-5 tabular-nums">
                                  <span className="text-muted line-through decoration-faint">{from}</span>
                                  <Icon.ArrowRight size={14} className="text-faint" />
                                  <span className="font-semibold text-ink">{to}</span>
                                </span>
                              ))}
                            </span>
                          </button>
                        </li>
                      );
                    })}
                    {c.regions.map((r, i) => (
                      <li key={`r${i}`}>
                        <button type="button" className={ROW} onClick={() => show(c, changesToHighlights([single(c, { region: r })]))}>
                          <Chip tone={r.kind === "added" ? "ok" : "danger"} className="mt-px w-[68px] justify-center">
                            {r.kind === "added" ? "Added" : "Removed"}
                          </Chip>
                          <span className="min-w-0 flex-1 text-[15px] leading-[22px]">
                            Line work{r.near_tag ? ` near ${r.near_tag}` : ""}
                            <span className="mt-0.5 block text-[14px] text-muted">Not explained by a tagged element</span>
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            );
          })
        )}
      </div>
    </div>
  );
}
