"use client";
/**
 * The graph view: the nodes of a knowledge graph and the links between them,
 * drawn as SVG from `layoutGraph`. A node's shape and colour say what kind of
 * thing it is; every edge carries its relation in words; the node the graph
 * was built around sits in the middle with a ring. Selecting a node opens it.
 *
 * Colour: blue for things on drawings (elements solid, sheets outlined), an
 * issue in its author's colour, grey for documents, an ink outline for rules,
 * orange for lessons and a grey outline for company knowledge. Shape repeats
 * the kind, so colour is never the only cue, and the legend names each one.
 */
import { useMemo, useState, type KeyboardEvent, type ReactNode } from "react";
import type { KnowledgeGraph, KnowledgeGraphNode } from "@/lib/api/types";
import { cn } from "@/components/ui/primitives";
import { CENTER_R, LABEL_DY, layoutGraph, NODE_H, NODE_W, SHAPE_DY, SHAPE_R, shortLabel, type PlacedNode } from "./graph-layout";
import { NODE_KIND_LABEL, nodeTarget, targetVerb } from "./knowledge-utils";

type Kind = KnowledgeGraphNode["kind"];

/** Kind colours as CSS variables, with their own steps for the dark surface. */
const KIND_VARS = "[--kg-drawing:#2f6bff] [--kg-lesson:#c2570c] dark:[--kg-drawing:#6c95ff] dark:[--kg-lesson:#e0803a]";
const KIND_ORDER: Kind[] = ["element", "sheet", "issue", "rule", "document", "lesson", "company_entity"];

/** Draw a node's shape centred on (0, 0) with "radius" `r`. */
function Shape({ kind, r, colour }: { kind: Kind; r: number; colour: string | null }) {
  switch (kind) {
    case "company_entity":
      // An entry of the company index: a rounded square in outline.
      return <rect x={-r * 0.8} y={-r * 0.8} width={r * 1.6} height={r * 1.6} rx={r * 0.5} fill="var(--surface)" stroke="var(--muted)" strokeWidth={1.75} />;
    case "element":
      return <rect x={-r * 0.86} y={-r * 0.86} width={r * 1.72} height={r * 1.72} rx={r * 0.34} fill="var(--kg-drawing)" />;
    case "sheet":
      return (
        <>
          <rect x={-r} y={-r * 0.74} width={r * 2} height={r * 1.48} rx={2.5} fill="var(--surface)" stroke="var(--kg-drawing)" strokeWidth={1.75} />
          <rect x={r * 0.2} y={r * 0.14} width={r * 0.56} height={r * 0.36} fill="var(--kg-drawing)" />
        </>
      );
    case "issue":
      return <circle r={r * 0.92} fill={colour ?? "var(--muted)"} />;
    case "rule":
      return <path d={`M0 ${-r}L${r} 0L0 ${r}L${-r} 0Z`} fill="var(--surface)" stroke="var(--ink)" strokeWidth={1.75} strokeLinejoin="round" />;
    case "document": {
      const w = r * 0.78;
      const fold = r * 0.5;
      return <path d={`M${-w} ${-r}H${w - fold}L${w} ${-r + fold}V${r}H${-w}Z`} fill="var(--muted)" strokeLinejoin="round" />;
    }
    case "lesson": {
      const pts = Array.from({ length: 6 }, (_, i) => {
        const a = (Math.PI / 3) * i - Math.PI / 2;
        return `${(Math.cos(a) * r).toFixed(1)},${(Math.sin(a) * r).toFixed(1)}`;
      });
      return <polygon points={pts.join(" ")} fill="var(--kg-lesson)" />;
    }
  }
}

function LegendShape({ kind }: { kind: Kind }) {
  return (
    <svg width={18} height={18} viewBox="-9 -9 18 18" aria-hidden="true" className="shrink-0">
      <Shape kind={kind} r={7} colour={null} />
    </svg>
  );
}

export interface GraphViewProps {
  graph: KnowledgeGraph;
  /** Called when a node is chosen (click, Enter or Space). */
  onOpen?: (node: KnowledgeGraphNode) => void;
  /** Shown under the drawing when no node is under the pointer, e.g. how to read the graph. */
  hint?: ReactNode;
  className?: string;
}

export function GraphView({ graph, onOpen, hint, className }: GraphViewProps) {
  const layout = useMemo(() => layoutGraph(graph), [graph]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const kinds = KIND_ORDER.filter((k) => layout.nodes.some((n) => n.node.kind === k));
  const active = activeId ? layout.nodes.find((n) => n.node.id === activeId) : undefined;
  const touching = useMemo(() => {
    const set = new Set<string>();
    if (!activeId) return set;
    for (const e of layout.edges) {
      if (e.edge.from === activeId) set.add(e.edge.to);
      if (e.edge.to === activeId) set.add(e.edge.from);
    }
    return set;
  }, [activeId, layout.edges]);

  if (!layout.nodes.length) return null;

  const open = (n: PlacedNode) => onOpen?.(n.node);
  const onKey = (e: KeyboardEvent<SVGGElement>, n: PlacedNode) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      open(n);
    }
  };
  const describe = (node: KnowledgeGraphNode) => `${node.label}${node.sub_label ? `, ${node.sub_label}` : ""} (${NODE_KIND_LABEL[node.kind].toLowerCase()})`;

  return (
    <div className={cn(KIND_VARS, className)}>
      <div className="scroll-thin overflow-x-auto" onPointerLeave={() => setActiveId(null)}>
        <svg
          viewBox={`0 0 ${layout.width} ${layout.height}`}
          role="group"
          aria-label={`Graph of ${layout.nodes.length} linked ${layout.nodes.length === 1 ? "item" : "items"} and ${layout.edges.length} ${layout.edges.length === 1 ? "link" : "links"}`}
          className="mx-auto block h-auto w-full"
          style={{ maxWidth: layout.width, minWidth: Math.min(layout.width, Math.round(layout.width * 0.74)) }}
        >
          <defs>
            <marker id="kg-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M1 1.2 7 4 1 6.8Z" fill="var(--faint)" />
            </marker>
            <marker id="kg-arrow-lit" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M1 1.2 7 4 1 6.8Z" fill="var(--ink)" />
            </marker>
          </defs>

          {layout.edges.map((e) => {
            const lit = activeId != null && (e.edge.from === activeId || e.edge.to === activeId);
            return <path key={e.key} d={e.d} fill="none" stroke={lit ? "var(--ink)" : "var(--rule-strong)"} strokeWidth={lit ? 1.5 : 1.25} opacity={activeId != null && !lit ? 0.4 : 1} markerEnd={lit ? "url(#kg-arrow-lit)" : "url(#kg-arrow)"} />;
          })}

          {/* Relation labels sit over the lines, with a halo in the card's colour so the line does not strike through them. */}
          {layout.edges.map((e) => {
            const lit = activeId != null && (e.edge.from === activeId || e.edge.to === activeId);
            if (!(lit || (e.labelShown && activeId == null))) return null;
            return (
              <text key={e.key} x={e.labelX} y={e.labelY + 3.5} textAnchor="middle" fontSize={11.5} fill={lit ? "var(--ink)" : "var(--muted)"} stroke="var(--surface)" strokeWidth={4} strokeLinejoin="round" paintOrder="stroke" className="pointer-events-none select-none">
                {e.label}
              </text>
            );
          })}

          {layout.nodes.map((n) => {
            const r = n.isCenter ? CENTER_R : SHAPE_R;
            const dim = activeId != null && n.node.id !== activeId && !touching.has(n.node.id);
            const target = nodeTarget(n.node);
            const canOpen = !!onOpen && !!target;
            return (
              <g
                key={n.node.id}
                transform={`translate(${n.x} ${n.y})`}
                role={canOpen ? "button" : "img"}
                tabIndex={0}
                aria-label={`${describe(n.node)}${n.isCenter ? ", the centre" : ""}${canOpen ? `. ${targetVerb(target)}.` : ""}`}
                opacity={dim ? 0.4 : 1}
                className={cn("outline-none", canOpen && "cursor-pointer")}
                onPointerEnter={() => setActiveId(n.node.id)}
                onFocus={() => setActiveId(n.node.id)}
                onBlur={() => setActiveId(null)}
                onClick={canOpen ? () => open(n) : undefined}
                onKeyDown={canOpen ? (e) => onKey(e, n) : undefined}
              >
                <title>{describe(n.node)}</title>
                {/* The hit area is the whole node box, not just the small shape. */}
                <rect x={-NODE_W / 2} y={-NODE_H / 2} width={NODE_W} height={NODE_H} rx={8} fill={n.node.id === activeId ? "var(--sunken)" : "transparent"} />
                <g transform={`translate(0 ${SHAPE_DY})`}>
                  {n.isCenter ? <circle r={r + 5} fill="none" stroke="var(--ink)" strokeWidth={1.5} /> : null}
                  <Shape kind={n.node.kind} r={r} colour={n.node.colour} />
                </g>
                <text y={LABEL_DY + 4 + (n.isCenter ? 2 : 0)} textAnchor="middle" fontSize={12.5} fontWeight={n.isCenter ? 700 : 500} fill="var(--ink)" className="select-none">
                  {shortLabel(n.node.label)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <div className="mt-3 flex min-h-10 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-rule pt-3">
        <ul aria-label="What the shapes mean" className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
          {kinds.map((k) => (
            <li key={k} className="inline-flex items-center gap-1.5 text-[13px] text-ink">
              <LegendShape kind={k} />
              {NODE_KIND_LABEL[k]}
            </li>
          ))}
        </ul>
        <p aria-live="polite" className="min-w-0 text-[13px] leading-snug text-muted">
          {active ? (
            <>
              <span className="font-semibold text-ink">{active.node.label}</span>
              {active.node.sub_label ? `, ${active.node.sub_label}` : ""}
              {onOpen && nodeTarget(active.node) ? <span className="text-faint">. {targetVerb(nodeTarget(active.node))}</span> : null}
            </>
          ) : (
            hint
          )}
        </p>
      </div>
    </div>
  );
}
