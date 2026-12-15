"use client";
/**
 * What the knowledge index holds: how many entries came from each kind of
 * source, which embedding model made them searchable by meaning, and a plain
 * warning when that model could not be loaded and the fallback is in use.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { qk, useKnowledgeStats, type KnowledgeScope } from "@/lib/api/hooks";
import type { KnowledgeSourceKind } from "@/lib/api/types";
import { formatCount, plural } from "@/components/dashboard/derive";
import { Card, Skeleton } from "@/components/dashboard/parts";
import { formatWhen } from "@/components/panels/project-utils";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { Button, ErrorText } from "@/components/ui/primitives";
import { SourceIcon } from "./HitCard";

const KIND_ROWS: { kind: KnowledgeSourceKind; label: string }[] = [
  { kind: "element", label: "From drawings" },
  { kind: "company_document", label: "From documents" },
  { kind: "review_comment", label: "Past reviews" },
  { kind: "issue", label: "Issues" },
  { kind: "lesson", label: "Lessons" },
];

const PROVIDER_LABEL: Record<string, string> = {
  local: "On this server",
  fireworks: "Fireworks",
  hash: "Word hashes (no language model)",
};

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1.5">
      <dt className="shrink-0 text-[14px] text-muted">{label}</dt>
      <dd className="min-w-0 text-right text-[14px] font-medium text-ink [overflow-wrap:anywhere]">{value}</dd>
    </div>
  );
}

export function IndexStats({ scope, className }: { scope: KnowledgeScope; className?: string }) {
  const stats = useKnowledgeStats(scope);
  const queryClient = useQueryClient();
  const projectId = "projectId" in scope ? scope.projectId : null;
  const reindex = useMutation({
    mutationFn: () => api.reindexKnowledge(projectId as string),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: qk.knowledgeStats(scope) }),
  });
  const data = stats.data;
  const largest = data ? Math.max(1, ...KIND_ROWS.map((r) => data.chunks_by_kind?.[r.kind] ?? 0)) : 1;

  return (
    <Card
      variant="plain"
      className={className}
      title="Search index"
      subtitle={data ? `${plural(data.chunks, "entry", "entries")} can be found by meaning and by words` : "What the knowledge base can search"}
      actions={
        projectId ? (
          <Button size="sm" busy={reindex.isPending} onClick={() => reindex.mutate()} title="Read this project's sheets, documents, issues and lessons into the index again">
            {reindex.isPending ? null : <Icon.Retry size={13} />}
            Rebuild
          </Button>
        ) : null
      }
    >
      {stats.isPending ? (
        <div aria-busy="true" aria-label="Loading the index details">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} className="mb-2.5 h-5 w-full" />
          ))}
        </div>
      ) : stats.isError || !data ? (
        <ErrorText>{errorMessage(stats.error)}. Check that the API is running, then reload.</ErrorText>
      ) : (
        <>
          {data.fallback ? (
            <p role="status" className="mb-3 flex gap-2 rounded-control bg-warn-soft px-2.5 py-2 text-[13px] leading-snug text-warn">
              <Icon.Warning size={14} className="mt-px shrink-0" />
              <span>The embedding model could not be loaded, so the index is using word hashes instead. Matching by meaning is rough until the model is available; tags, sheet numbers and exact words still match.</span>
            </p>
          ) : null}

          {/* One row per kind of source: its name, a bar against the largest kind, and the count. */}
          <ul aria-label="Index entries by source" className="border-t border-rule pt-1.5">
            {KIND_ROWS.map((row) => {
              const n = data.chunks_by_kind?.[row.kind] ?? 0;
              return (
                <li key={row.kind} className="flex min-h-10 items-center gap-3 py-1">
                  <span className="flex size-7 shrink-0 items-center justify-center rounded-[6px] border border-rule bg-surface text-muted">
                    <SourceIcon kind={row.kind} size={14} />
                  </span>
                  <span className="w-[120px] shrink-0 truncate text-[14px] text-ink">{row.label}</span>
                  {/* One neutral bar per kind: the length is the message, so it stays slate. */}
                  <span className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-sunken">
                    <span className="block h-full rounded-full bg-ink/70" style={{ width: n ? `${Math.max(3, (n / largest) * 100)}%` : 0 }} />
                  </span>
                  <span className={n ? "w-12 shrink-0 text-right text-[14px] font-semibold text-ink tabular-nums" : "w-12 shrink-0 text-right text-[14px] text-faint tabular-nums"}>{formatCount(n)}</span>
                </li>
              );
            })}
          </ul>

          <dl className="mt-2 border-t border-rule pt-1.5">
            <Fact label="Embedding model" value={data.embedding_model || "Not reported"} />
            <Fact label="Runs" value={PROVIDER_LABEL[data.embedding_provider] ?? data.embedding_provider} />
            <Fact label="Last indexed" value={formatWhen(data.last_indexed_at) || "Not yet"} />
          </dl>
          {reindex.isSuccess ? (
            <p className="mt-2 text-[13px] leading-snug text-ok">
              Rebuilt: {plural(reindex.data.indexed, "entry", "entries")} indexed, {formatCount(reindex.data.skipped)} unchanged.
            </p>
          ) : null}
          <ErrorText className="mt-2">{reindex.error ? errorMessage(reindex.error) : null}</ErrorText>
        </>
      )}
    </Card>
  );
}
