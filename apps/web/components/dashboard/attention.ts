"use client";
/**
 * The open issues behind "What needs attention" (docs/ui-redesign-v3.md
 * section 3), for one project or every project of a workspace.
 *
 * The dashboard answer counts issues but does not list them, so this reads
 * each project's issues and sheets (the same queries the canvas uses, so they
 * are shared from the cache) and groups the open ones by sheet.
 */
import { useQueries } from "@tanstack/react-query";
import { useMemo } from "react";
import { api } from "@/lib/api/client";
import { qk } from "@/lib/api/hooks";
import { revisionIndex, sheetTitle } from "@/components/panels/project-utils";
import { attentionGroups, type AttentionGroup, type AttentionIssue } from "./derive";

/** At most this many projects are read for a workspace, newest first. */
export const ATTENTION_PROJECTS = 12;

/**
 * Read and group the open issues of some projects.
 *
 * Args:
 *     projects: The projects to read, e.g. the workspace's; their names label the groups.
 *
 * Returns:
 *     `groups` (see `attentionGroups`), `loading` while any project is still
 *     loading, and `failed` when one could not be read. Low-confidence issues
 *     are left out, as on the canvas by default.
 */
export function useAttention(projects: { id: string; name: string }[]): { groups: AttentionGroup[]; loading: boolean; failed: boolean } {
  const list = projects.slice(0, ATTENTION_PROJECTS);
  const findings = useQueries({ queries: list.map((p) => ({ queryKey: qk.findings(p.id), queryFn: () => api.findings(p.id) })) });
  const details = useQueries({ queries: list.map((p) => ({ queryKey: qk.project(p.id), queryFn: () => api.getProject(p.id) })) });

  const loading = findings.some((q) => q.isPending) || details.some((q) => q.isPending);
  const failed = findings.some((q) => q.isError) || details.some((q) => q.isError);
  const stamp = findings.map((q) => q.dataUpdatedAt).join(",") + details.map((q) => q.dataUpdatedAt).join(",");
  const ids = list.map((p) => `${p.id}:${p.name}`).join(",");

  const groups = useMemo(() => {
    const issues: AttentionIssue[] = [];
    list.forEach((p, i) => {
      const detail = details[i]?.data;
      const index = detail ? revisionIndex(detail) : new Map();
      for (const f of findings[i]?.data ?? []) {
        if (f.status !== "open" || f.low_confidence) continue;
        const ref = f.evidence[0] ? index.get(f.evidence[0].sheet_revision_id) : undefined;
        issues.push({
          id: f.id,
          projectId: p.id,
          projectName: detail?.project.name ?? p.name,
          number: f.number,
          title: f.title,
          authorKind: f.author_kind,
          authorId: f.author_id,
          authorName: f.author_name,
          colour: f.colour,
          sheet: ref?.revision.sheet_number ?? null,
          sheetTitle: ref ? sheetTitle(ref.sheet?.title || ref.revision.title) || null : null,
          createdAt: f.created_at,
        });
      }
    });
    return attentionGroups(issues);
    // `stamp` changes whenever any of the queries' data does.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stamp, ids]);

  return { groups, loading, failed };
}
