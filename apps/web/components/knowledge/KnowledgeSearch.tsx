"use client";
/**
 * "Ask the knowledge base": a search box, the results, and for the full page
 * a graph of how the results connect.
 *
 * The search covers what was read from the drawings, the practice's
 * documents, the issues and the lessons learned. Each result says how it was
 * found; results reached by following links show the path. Nothing here
 * answers in prose: it shows sources, and the person reads them.
 */
import { useState, type FormEvent } from "react";
import { useKnowledgeSearch, type KnowledgeScope } from "@/lib/api/hooks";
import type { KnowledgeGraphNode, KnowledgeHit } from "@/lib/api/types";
import { EmptyPanel, ErrorPanel, Skeleton } from "@/components/dashboard/parts";
import { Icon } from "@/components/ui/icons";
import { Button, cn, DISPLAY, ErrorText, Input, Spinner } from "@/components/ui/primitives";
import { errorMessage } from "@/components/panels/upload-flow";
import { GraphView } from "./GraphView";
import { HitCard } from "./HitCard";
import { hitTarget, nodeTarget, type OpenTarget } from "./knowledge-utils";

export interface KnowledgeSearchProps {
  scope: KnowledgeScope;
  /** "page" is the full knowledge page (results beside the graph); "panel" is the narrow panel beside the canvas. */
  variant: "page" | "panel";
  /** Open a sheet, an issue, a document or a lesson. */
  onOpen: (target: OpenTarget) => void;
  /** Questions offered before the first search, e.g. "lintel over W3". */
  suggestions?: string[];
  placeholder?: string;
  /** False inside one project, where naming the project on every result is noise. */
  showProject?: boolean;
  /** Says what is searched, under the box, before the first search. */
  scopeNote?: string;
}

function ResultsSkeleton({ compact }: { compact: boolean }) {
  return (
    <div aria-busy="true" aria-label="Searching" className={compact ? "space-y-1" : "space-y-2.5"}>
      {[0, 1, 2].map((i) => (
        <div key={i} className={cn("flex gap-3", compact ? "px-2 py-2.5" : "rounded-card border border-rule bg-surface px-4 py-3.5")}>
          <Skeleton className={compact ? "size-7 shrink-0" : "size-9 shrink-0"} />
          <div className="min-w-0 flex-1">
            <Skeleton className="h-4 w-2/5" />
            <Skeleton className="mt-2 h-3 w-1/4" />
            <Skeleton className="mt-2.5 h-3 w-full" />
            <Skeleton className="mt-1.5 h-3 w-4/5" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function KnowledgeSearch({ scope, variant, onOpen, suggestions = [], placeholder, showProject = true, scopeNote }: KnowledgeSearchProps) {
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [showGraph, setShowGraph] = useState(false);
  const search = useKnowledgeSearch(scope, query);
  const page = variant === "page";

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setQuery(text.trim());
  };
  const ask = (q: string) => {
    setText(q);
    setQuery(q);
  };
  const clear = () => {
    setText("");
    setQuery("");
  };
  const openHit = (hit: KnowledgeHit) => {
    const target = hitTarget(hit);
    if (target) onOpen(target);
  };
  const openNode = (node: KnowledgeGraphNode) => {
    const target = nodeTarget(node);
    if (target) onOpen(target);
  };

  const answer = search.data;
  const hits = answer?.hits ?? [];
  const graph = answer?.graph;
  const hasGraph = !!graph && graph.nodes.length > 1 && graph.edges.length > 0;
  const hashOnly = answer?.embedding_provider === "hash";

  return (
    <div>
      <form onSubmit={submit} role="search" aria-label="Ask the knowledge base">
        <div className="relative flex">
          <div className="relative min-w-0 flex-1">
            <Icon.Search size={page ? 22 : 18} className={cn("pointer-events-none absolute top-1/2 -translate-y-1/2 text-muted", page ? "left-5" : "left-3")} />
            <Input
              type="search"
              aria-label="Ask the knowledge base"
              placeholder={placeholder ?? "Ask the knowledge base"}
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                if (!e.target.value.trim()) setQuery("");
              }}
              maxLength={300}
              className={cn("[&::-webkit-search-cancel-button]:hidden", page ? "h-16 rounded-float border-rule pr-[124px] pl-14 text-[18px] shadow-float" : "h-11 rounded-card border-rule pr-11 pl-10 text-[16px]")}
            />
          </div>
          {page ? (
            <Button type="submit" variant="primary" size="md" className="absolute top-2 right-2 h-12 rounded-[12px] px-6 text-[16px]" disabled={!text.trim()} busy={search.isFetching && !!query}>
              Search
            </Button>
          ) : text.trim() ? (
            // In the panel the field submits on Enter; a small round button appears once there is a question.
            <button type="submit" aria-label="Search" className="absolute top-1/2 right-1.5 flex size-8 -translate-y-1/2 items-center justify-center rounded-full bg-accent text-white transition-colors hover:bg-accent-hover">
              {search.isFetching && !!query ? <Spinner className="size-3.5" /> : <Icon.ArrowRight size={18} />}
            </button>
          ) : null}
        </div>
      </form>

      {!query ? (
        <div className={cn("flex flex-wrap items-center", page ? "mt-4 gap-2" : "mt-2.5 gap-2")}>
          {suggestions.length ? <span className={cn("text-muted", page ? "mr-1 text-[15px]" : "text-[14px]")}>Try</span> : null}
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => ask(s)}
              className={cn(
                "inline-flex max-w-full items-center gap-1.5 rounded-full border border-rule bg-surface text-ink transition-colors hover:border-accent/40 hover:bg-accent-soft",
                page ? "h-9 px-3.5 text-[15px]" : "h-8 px-3 text-[14px]",
              )}
            >
              <Icon.Search size={15} className="shrink-0 text-faint" />
              <span className="truncate">{s}</span>
            </button>
          ))}
          {scopeNote && page ? <span className="basis-full text-[13px] leading-snug text-muted">{scopeNote}</span> : null}
        </div>
      ) : null}

      {query ? (
        <div className={page ? "mt-6" : "mt-3"}>
          {search.isPending ? (
            <ResultsSkeleton compact={!page} />
          ) : search.isError ? (
            page ? (
              <ErrorPanel what="The search" error={search.error} onRetry={() => search.refetch()} />
            ) : (
              <ErrorText>{errorMessage(search.error)}. Check that the API is running, then search again.</ErrorText>
            )
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <p className={cn("text-muted", page ? "text-[16px]" : "text-[14px]")} aria-live="polite">
                  {hits.length ? `${hits.length} ${hits.length === 1 ? "result" : "results"} for` : "Nothing found for"} <span className="font-semibold text-ink [overflow-wrap:anywhere]">&ldquo;{answer?.query ?? query}&rdquo;</span>
                </p>
                <button type="button" onClick={clear} className={cn("rounded-control px-2 font-medium text-muted transition-colors hover:bg-sunken hover:text-ink", page ? "h-9 text-[15px]" : "h-8 text-[14px]")}>
                  Clear
                </button>
              </div>

              {hashOnly && hits.length ? (
                <p className={cn("mt-2 flex gap-2 rounded-control bg-warn-soft px-3.5 py-2.5 leading-snug text-warn", page ? "text-[15px]" : "text-[14px]")}>
                  <Icon.Info size={18} className="mt-0.5 shrink-0" />
                  Matching by meaning is running without its language model, so results lean on exact words. Tags and sheet numbers still match exactly.
                </p>
              ) : null}

              {!hits.length ? (
                <p className={cn("mt-2 rounded-control bg-surface-2 px-4 py-3.5 leading-relaxed text-muted", page ? "text-[16px]" : "text-[14px]")}>
                  Try a tag or a sheet number (W3, A-501), or fewer words. Only sheets that have been read, documents that were added, issues and lessons are searched.
                </p>
              ) : page ? (
                <div className="mt-4">
                  <ol className="space-y-3">
                    {hits.map((hit) => (
                      <HitCard key={hit.chunk_id} hit={hit} query={query} onOpen={openHit} showProject={showProject} />
                    ))}
                  </ol>
                  {/* The graph is there when it is wanted, not always on screen. */}
                  <div className="mt-5">
                    <Button variant="secondary" size="md" aria-expanded={showGraph} onClick={() => setShowGraph((v) => !v)}>
                      <Icon.Link size={18} />
                      {showGraph ? "Hide how they connect" : "Show how they connect"}
                    </Button>
                  </div>
                  {showGraph ? (
                    <section aria-labelledby="kg-graph-title" className="mt-4 rounded-float border border-rule bg-surface px-5 pt-5 pb-4 sm:px-6">
                      <h2 id="kg-graph-title" className={cn(DISPLAY, "text-[22px] leading-7 text-ink")}>
                        How the results connect
                      </h2>
                      {hasGraph ? (
                        <>
                          <p className="mt-1 text-[15px] leading-snug text-muted">Each line is a link the reader found between two things. Arrows point the way the link runs.</p>
                          <GraphView graph={graph} onOpen={openNode} hint="Point at a node to see what it is; select it to open it." className="mt-3" />
                        </>
                      ) : (
                        <EmptyPanel title="No links between these results" className="mt-3" size="md">
                          The graph shows what a tag, a sheet or an issue is linked to. Search for one by name, e.g. W3 or A-501, to see its schedule rows, the sheets it is on and the issues about it.
                        </EmptyPanel>
                      )}
                    </section>
                  ) : null}
                </div>
              ) : (
                <ol className="-mx-2 mt-1">
                  {hits.map((hit) => (
                    <HitCard key={hit.chunk_id} hit={hit} query={query} onOpen={openHit} showProject={showProject} compact />
                  ))}
                </ol>
              )}
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}
