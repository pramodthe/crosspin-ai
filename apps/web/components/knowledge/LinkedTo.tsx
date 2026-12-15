"use client";
/**
 * "Linked to": what the element selected on the canvas is linked to, from
 * the graph endpoint: its schedule row, the sheet that references it, the
 * issue that points at it. Selecting a row moves the canvas to that thing.
 */
import type { ReactNode } from "react";
import { useElementGraph } from "@/lib/api/hooks";
import type { KnowledgeGraphNode } from "@/lib/api/types";
import { Skeleton } from "@/components/dashboard/parts";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { cn, ErrorText } from "@/components/ui/primitives";
import { linkedItems, nodeTarget, NODE_KIND_LABEL, targetVerb, type LinkedItem, type OpenTarget } from "./knowledge-utils";

const KIND_ICON: Record<KnowledgeGraphNode["kind"], (size: number) => ReactNode> = {
  element: (s) => <Icon.Tag size={s} />,
  sheet: (s) => <Icon.Sheets size={s} />,
  issue: (s) => <Icon.Issues size={s} />,
  rule: (s) => <Icon.Rule size={s} />,
  document: (s) => <Icon.File size={s} />,
  lesson: (s) => <Icon.Lesson size={s} />,
  company_entity: (s) => <Icon.File size={s} />,
};

function Row({ item, onOpen }: { item: LinkedItem; onOpen: (target: OpenTarget) => void }) {
  const target = nodeTarget(item.node);
  return (
    <li>
      <button
        type="button"
        disabled={!target}
        onClick={() => target && onOpen(target)}
        title={target ? targetVerb(target) : undefined}
        className={cn("group flex w-full items-start gap-3 rounded-control px-3 py-2 text-left transition-colors enabled:hover:bg-surface-2 enabled:active:bg-sunken disabled:cursor-default", item.hops > 1 && "pl-6")}
      >
        <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-[7px] bg-sunken text-muted" style={item.node.kind === "issue" && item.node.colour ? { background: item.node.colour, color: "#fff" } : undefined}>
          {(KIND_ICON[item.node.kind] ?? KIND_ICON.element)(15)}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-x-1.5 text-[13px] leading-5 text-muted">
            {item.forward ? null : <Icon.ArrowRight size={10} className="rotate-180 text-faint" />}
            {item.relation}
            {item.forward ? <Icon.ArrowRight size={10} className="text-faint" /> : null}
            {item.through ? <span className="text-faint">through {item.through}</span> : null}
          </span>
          <span className="block text-[15px] leading-[22px] font-medium text-ink [overflow-wrap:anywhere]">{item.node.label}</span>
          {item.node.sub_label ? <span className="block text-[13px] leading-5 text-muted [overflow-wrap:anywhere]">{item.node.sub_label}</span> : <span className="block text-[13px] leading-5 text-muted">{NODE_KIND_LABEL[item.node.kind]}</span>}
        </span>
        {target ? <Icon.Target size={13} className="mt-1 shrink-0 text-faint opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" /> : null}
      </button>
    </li>
  );
}

export function LinkedTo({ projectId, element, onOpen }: { projectId: string; element: { id: string; type: string; tag: string | null }; onOpen: (target: OpenTarget) => void }) {
  const graph = useElementGraph(projectId, element.id);
  const items = linkedItems(graph.data);
  const name = element.tag || element.type.replace(/_/g, " ");

  return (
    <section aria-label={`Linked to ${name}`} className="rounded-card border border-rule">
      <header className="flex min-h-12 items-center gap-2 px-4">
        <Icon.Link size={18} className="shrink-0 text-muted" />
        <h3 className="min-w-0 flex-1 truncate text-[16px] font-semibold text-ink">
          Linked to <span className="tabular-nums">{name}</span>
        </h3>
        {items.length ? <span className="shrink-0 text-[14px] text-muted tabular-nums">{items.length}</span> : null}
      </header>
      <div className="border-t border-rule px-1 py-1">
        {graph.isPending ? (
          <div aria-busy="true" aria-label="Loading links" className="px-2 py-1.5">
            <Skeleton className="h-8 w-full" />
            <Skeleton className="mt-2 h-8 w-4/5" />
          </div>
        ) : graph.isError ? (
          <ErrorText className="m-2">{errorMessage(graph.error)}. The links could not be loaded; select the element again to retry.</ErrorText>
        ) : items.length ? (
          <ul>
            {items.map((item) => (
              <Row key={item.node.id} item={item} onOpen={onOpen} />
            ))}
          </ul>
        ) : (
          <p className="px-3 py-2.5 text-[14px] leading-snug text-muted">Nothing is linked to this element. Links are found when sheets are read: a tag to its schedule row, a reference to its sheet, an issue to its evidence.</p>
        )}
      </div>
    </section>
  );
}
