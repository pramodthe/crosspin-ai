"use client";
/**
 * Layers (R5): what is drawn on the canvas. The active sheet's PDF layers,
 * the app's own overlays (issue markups, highlights, measurements, revision
 * changes), discipline and sheet toggles, and "Overlay another sheet" to
 * stack a second sheet on the active one by the grid (R6).
 */
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/lib/api/client";
import type { Discipline, ProjectDetail } from "@/lib/api/types";
import { useCanvasStore, type CanvasState } from "@/lib/store/canvas-store";
import { OVERLAY_TINTS } from "@/lib/agent-tools/dispatch";
import { Icon } from "@/components/ui/icons";
import { Button, EmptyState, ErrorText, Label, SectionTitle, Select, Toggle } from "@/components/ui/primitives";
import { currentRevision, DISCIPLINE_LABEL, labelFor, revisionIndex, sheetTitle } from "./project-utils";
import { errorMessage } from "./upload-flow";

const OVERLAYS: { key: keyof CanvasState["overlayVisibility"]; label: string }[] = [
  { key: "pins", label: "Issue markups" },
  { key: "highlights", label: "Highlights" },
  { key: "measurements", label: "Measurements" },
  { key: "changes", label: "Revision changes" },
];

function Dot({ colour }: { colour: string }) {
  return <span aria-hidden className="size-2.5 shrink-0 rounded-full" style={{ background: colour }} />;
}

function OverlayPicker({ project, activeId }: { project: ProjectDetail; activeId: string }) {
  const index = revisionIndex(project);
  const overlay = useCanvasStore((s) => s.overlay);
  const active = index.get(activeId);
  const candidates = project.sheets
    .map((s) => currentRevision(s))
    .filter((r): r is NonNullable<typeof r> => !!r && r.id !== activeId && r.status === "ready")
    // other disciplines first: the usual overlay is architectural on structural
    .sort((a, b) => Number(a.discipline === active?.revision.discipline) - Number(b.discipline === active?.revision.discipline));
  const [otherId, setOtherId] = useState("");
  const [info, setInfo] = useState<string | null>(null);

  const align = useMutation({
    mutationFn: (other: string) => api.align(activeId, other),
    onSuccess: (alignment, other) => {
      const store = useCanvasStore.getState();
      if (alignment.needs_manual_points) {
        store.setAlignPick({ baseSheetRevisionId: activeId, otherSheetRevisionId: other, basePoints: [], otherPoints: [], stage: "base" });
        setInfo(alignment.warning ?? "Fewer than two matching grid intersections were found. Pick two matching points on this sheet, then the same two on the other sheet.");
        return;
      }
      store.setOverlay({ baseSheetRevisionId: activeId, otherSheetRevisionId: other, alignment, opacity: [1, 0.7], tints: OVERLAY_TINTS });
      setInfo(null);
    },
  });

  if (overlay && overlay.baseSheetRevisionId === activeId) {
    const a = overlay.alignment;
    return (
      <div className="space-y-2.5 rounded-card bg-surface-2 p-3 text-[13px]">
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="inline-flex items-center gap-1.5 font-semibold">
            <Dot colour={overlay.tints[0]} />
            {labelFor(index.get(overlay.baseSheetRevisionId)) ?? "Base sheet"}
          </span>
          <span className="text-muted">with</span>
          <span className="inline-flex items-center gap-1.5 font-semibold">
            <Dot colour={overlay.tints[1]} />
            {labelFor(index.get(overlay.otherSheetRevisionId)) ?? "Other sheet"}
          </span>
        </p>
        <p className="leading-snug text-muted">
          Aligned by {a.method === "sheet_position" ? "sheet position" : a.method === "manual" ? "your picked points" : `the grid (${a.matched_labels.length} intersections)`}
          {a.max_mismatch_mm != null ? (
            <>
              , largest mismatch <span className="text-ink tabular-nums">{a.max_mismatch_mm.toFixed(1)} mm</span>
            </>
          ) : null}
          .
        </p>
        {a.warning ? <p className="leading-snug text-warn">{a.warning}</p> : null}
        <Button size="sm" onClick={() => useCanvasStore.getState().setOverlay(null)}>
          End overlay
        </Button>
      </div>
    );
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (otherId) align.mutate(otherId);
      }}
    >
      <Label htmlFor="overlay-other">Overlay {labelFor(active) ?? "this sheet"} with</Label>
      <Select id="overlay-other" value={otherId} onChange={(e) => setOtherId(e.target.value)}>
        <option value="">Choose a sheet</option>
        {candidates.map((r) => (
          <option key={r.id} value={r.id}>
            {`${r.sheet_number}${r.title ? ` ${sheetTitle(r.title)}` : ""} (${DISCIPLINE_LABEL[r.discipline]})`}
          </option>
        ))}
      </Select>
      <Button type="submit" size="sm" busy={align.isPending} disabled={!otherId} className="mt-2">
        Overlay by grid
      </Button>
      {info ? <p className="mt-2 text-[13px] leading-snug text-warn">{info}</p> : null}
      <ErrorText className="mt-2">{align.error ? errorMessage(align.error) : null}</ErrorText>
    </form>
  );
}

export function LayersPanel({ project }: { project: ProjectDetail }) {
  const activeId = useCanvasStore((s) => s.activeSheetRevisionId);
  const visibility = useCanvasStore((s) => s.pdfLayerVisibility);
  const overlayVisibility = useCanvasStore((s) => s.overlayVisibility);
  const hiddenDisciplines = useCanvasStore((s) => s.hiddenDisciplines);
  const hiddenSheets = useCanvasStore((s) => s.hiddenSheetRevisionIds);
  const overlay = useCanvasStore((s) => s.overlay);
  const store = useCanvasStore.getState;

  const index = revisionIndex(project);
  const active = activeId ? index.get(activeId) : undefined;
  if (!activeId || !active) {
    return (
      <EmptyState icon={<Icon.Layers />} title="No sheet is open">
        Open a sheet from the Sheets list to see its layers.
      </EmptyState>
    );
  }

  const layers = active.revision.layers;
  const vis = visibility[activeId] ?? {};
  const disciplines = Array.from(new Set(project.sheets.map((s) => s.discipline))) as Discipline[];
  const onCanvas = overlay && overlay.baseSheetRevisionId === activeId ? [overlay.baseSheetRevisionId, overlay.otherSheetRevisionId] : [activeId];

  return (
    <div className="space-y-4 px-3 pt-2 pb-6">
      <section>
        <SectionTitle
          className="px-2"
          actions={
            layers.length ? (
              <>
                <Button size="xs" variant="ghost" onClick={() => layers.forEach((l) => store().setPdfLayer(activeId, l.name, true))}>
                  All on
                </Button>
                <Button size="xs" variant="ghost" onClick={() => layers.forEach((l) => store().setPdfLayer(activeId, l.name, false))}>
                  All off
                </Button>
              </>
            ) : null
          }
        >
          PDF layers
        </SectionTitle>
        {layers.length ? (
          layers.map((l) => <Toggle key={l.name} checked={vis[l.name] !== false} onChange={(on) => store().setPdfLayer(activeId, l.name, on)} label={<span className="tabular-nums">{l.name}</span>} />)
        ) : (
          <p className="px-2 text-[13px] leading-snug text-muted">{labelFor(active) ?? "This sheet"} has no PDF layers. The toggles below still work.</p>
        )}
      </section>

      <section>
        <SectionTitle className="px-2">On the canvas</SectionTitle>
        {OVERLAYS.map((o) => (
          <Toggle key={o.key} checked={overlayVisibility[o.key]} onChange={(on) => store().setOverlayVisibility(o.key, on)} label={o.label} />
        ))}
      </section>

      <section>
        <SectionTitle className="px-2">Disciplines and sheets</SectionTitle>
        {disciplines.map((d) => (
          <Toggle key={d} checked={!hiddenDisciplines.includes(d)} onChange={() => store().toggleDiscipline(d)} label={DISCIPLINE_LABEL[d]} />
        ))}
        {onCanvas.map((id, i) => (
          <Toggle
            key={id}
            checked={!hiddenSheets.includes(id)}
            onChange={() => store().toggleSheetRevision(id)}
            label={labelFor(index.get(id)) ?? "Sheet"}
            leading={overlay && onCanvas.length > 1 ? <Dot colour={overlay.tints[i]} /> : undefined}
          />
        ))}
      </section>

      <section className="px-2">
        <SectionTitle>Overlay another sheet</SectionTitle>
        <OverlayPicker project={project} activeId={activeId} />
      </section>
    </div>
  );
}
