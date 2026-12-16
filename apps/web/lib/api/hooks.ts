/**
 * TanStack Query hooks for server data. Query keys are exported so the chat
 * and the upload flow can invalidate them after agent events.
 */
"use client";

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { libraryPollInterval } from "../../components/company/library-model";
import { api } from "./client";

/** What a knowledge request covers: one project, or every project of a workspace. */
export type KnowledgeScope = { projectId: string } | { workspaceId: string };

function scopeKey(scope: KnowledgeScope): readonly [string, string] {
  return "projectId" in scope ? ["project", scope.projectId] : ["workspace", scope.workspaceId];
}

export const qk = {
  project: (projectId: string) => ["project", projectId] as const,
  elements: (sheetRevisionId: string) => ["elements", sheetRevisionId] as const,
  snap: (sheetRevisionId: string) => ["snap", sheetRevisionId] as const,
  findings: (projectId: string) => ["findings", projectId] as const,
  comments: (findingId: string) => ["comments", findingId] as const,
  measurements: (projectId: string) => ["measurements", projectId] as const,
  ruleLists: (projectId: string) => ["ruleLists", projectId] as const,
  agents: (projectId: string) => ["agents", projectId] as const,
  notices: (projectId: string) => ["notices", projectId] as const,
  latestRun: (projectId: string) => ["latestRun", projectId] as const,
  // Part 2 (docs/contract-v2.md): workspaces, dashboards, agent detail, knowledge
  workspace: (workspaceId: string) => ["workspace", workspaceId] as const,
  dashboards: () => ["dashboard"] as const,
  workspaceDashboard: (workspaceId: string, days: number) => ["dashboard", "workspace", workspaceId, days] as const,
  projectDashboard: (projectId: string, days: number) => ["dashboard", "project", projectId, days] as const,
  agentDetail: (agentId: string, projectId?: string | null) => ["agentDetail", agentId, projectId ?? "none"] as const,
  run: (runId: string) => ["run", runId] as const,
  knowledgeStats: (scope: KnowledgeScope) => ["knowledgeStats", ...scopeKey(scope)] as const,
  lessons: (scope: KnowledgeScope) => ["lessons", ...scopeKey(scope)] as const,
  allLessons: () => ["lessons"] as const,
  workspaceDocuments: (workspaceId: string) => ["workspaceDocuments", workspaceId] as const,
  elementGraph: (projectId: string, elementId: string) => ["graph", projectId, elementId] as const,
  knowledgeSearch: (scope: KnowledgeScope, query: string) => ["knowledgeSearch", ...scopeKey(scope), query] as const,
  // Company knowledge: requirements and past reviews (docs/company-knowledge-v2.md)
  company: (workspaceId: string) => ["company", workspaceId] as const,
  companyDocuments: (workspaceId: string) => ["company", workspaceId, "documents"] as const,
  companyDocument: (documentId: string) => ["companyDocument", documentId] as const,
  /** `version` changes when the document is read again (e.g. its `processed_at`), so the answer is fetched anew. */
  companyLearned: (documentId: string, version: string) => ["companyLearned", documentId, version] as const,
  allCompanyLearned: () => ["companyLearned"] as const,
  reviewPatterns: (workspaceId: string) => ["company", workspaceId, "reviewPatterns"] as const,
  reviewComment: (commentId: string) => ["reviewComment", commentId] as const,
  projectCompanySources: (projectId: string) => ["projectCompanySources", projectId] as const,
  inspectorDocuments: (projectId: string) => ["inspectorDocuments", projectId] as const,
  inspectorRun: (projectId: string) => ["inspectorRun", projectId] as const,
};

export function useProject(projectId: string) {
  return useQuery({
    queryKey: qk.project(projectId),
    queryFn: () => api.getProject(projectId),
    // poll while any page is still being read
    refetchInterval: (q) =>
      q.state.data?.unassigned_revisions.some((r) => r.status === "waiting" || r.status === "reading") ? 1500 : false,
  });
}

export function useElements(sheetRevisionId: string | null) {
  return useQuery({
    queryKey: qk.elements(sheetRevisionId ?? "none"),
    queryFn: () => api.elements(sheetRevisionId as string),
    enabled: !!sheetRevisionId,
    staleTime: Infinity,
  });
}

export function useSnap(sheetRevisionId: string | null) {
  return useQuery({
    queryKey: qk.snap(sheetRevisionId ?? "none"),
    queryFn: () => api.snap(sheetRevisionId as string),
    enabled: !!sheetRevisionId,
    staleTime: Infinity,
  });
}

/** Findings refetch every 5 s so findings created by other viewers appear (tech.md 6). */
export function useFindings(projectId: string) {
  return useQuery({ queryKey: qk.findings(projectId), queryFn: () => api.findings(projectId), refetchInterval: 5000 });
}

export function useComments(findingId: string | null) {
  return useQuery({
    queryKey: qk.comments(findingId ?? "none"),
    queryFn: () => api.comments(findingId as string),
    enabled: !!findingId,
  });
}

export function useMeasurements(projectId: string) {
  return useQuery({ queryKey: qk.measurements(projectId), queryFn: () => api.measurements(projectId) });
}

export function useRuleLists(projectId: string) {
  return useQuery({ queryKey: qk.ruleLists(projectId), queryFn: () => api.ruleLists(projectId) });
}

export function useAgents(projectId: string) {
  return useQuery({ queryKey: qk.agents(projectId), queryFn: () => api.agents(projectId) });
}

export function useNotices(projectId: string) {
  return useQuery({ queryKey: qk.notices(projectId), queryFn: () => api.notices(projectId) });
}

/** The latest stored review run of the project (null when none has run), for rule statuses after a reload. */
export function useLatestRun(projectId: string) {
  return useQuery({ queryKey: qk.latestRun(projectId), queryFn: () => api.latestRun(projectId) });
}

// ---------------------------------------------------------------------------
// Part 2 (docs/contract-v2.md): workspaces, dashboards, agent detail, knowledge
// ---------------------------------------------------------------------------

/** A workspace and a summary of each of its projects. Disabled while `workspaceId` is empty. */
export function useWorkspace(workspaceId: string | null | undefined) {
  return useQuery({
    queryKey: qk.workspace(workspaceId ?? "none"),
    queryFn: () => api.workspace(workspaceId as string),
    enabled: !!workspaceId,
  });
}

/** The practice's dashboard. A new time range keeps the previous numbers on screen until the new ones arrive. */
export function useWorkspaceDashboard(workspaceId: string, days: number) {
  return useQuery({
    queryKey: qk.workspaceDashboard(workspaceId, days),
    queryFn: () => api.workspaceDashboard(workspaceId, days),
    placeholderData: keepPreviousData,
  });
}

/** One project's dashboard. A new time range keeps the previous numbers on screen until the new ones arrive. */
export function useProjectDashboard(projectId: string, days: number) {
  return useQuery({
    queryKey: qk.projectDashboard(projectId, days),
    queryFn: () => api.projectDashboard(projectId, days),
    placeholderData: keepPreviousData,
  });
}

/** Everything about one agent: when it runs, its rules, its limits and the tools it may use. Disabled while `agentId` is null. */
export function useAgentDetail(agentId: string | null, projectId?: string | null) {
  return useQuery({
    queryKey: qk.agentDetail(agentId ?? "none", projectId),
    queryFn: () => api.agentDetail(agentId as string, projectId ?? undefined),
    enabled: !!agentId,
    staleTime: 60_000,
  });
}

/** One stored run's report, for the review history. Disabled while `runId` is null. */
export function useRun(runId: string | null) {
  return useQuery({ queryKey: qk.run(runId ?? "none"), queryFn: () => api.run(runId as string), enabled: !!runId });
}

/** What the knowledge index holds for a project or a workspace. */
export function useKnowledgeStats(scope: KnowledgeScope) {
  return useQuery({ queryKey: qk.knowledgeStats(scope), queryFn: () => api.knowledgeStats(scope) });
}

/** The lessons learned of a project or a workspace, as the API orders them. */
export function useLessons(scope: KnowledgeScope) {
  return useQuery({ queryKey: qk.lessons(scope), queryFn: () => api.lessons(scope) });
}

/** Every company document in the workspace, each with the project it was added to. */
export function useWorkspaceDocuments(workspaceId: string) {
  return useQuery({ queryKey: qk.workspaceDocuments(workspaceId), queryFn: () => api.workspaceDocuments(workspaceId) });
}

/** What an element is linked to, up to two hops away. Disabled while `elementId` is null. */
export function useElementGraph(projectId: string, elementId: string | null) {
  return useQuery({
    queryKey: qk.elementGraph(projectId, elementId ?? "none"),
    queryFn: () => api.graph(projectId, { elementId: elementId as string }),
    enabled: !!elementId,
    staleTime: 30_000,
  });
}

/**
 * Ask the knowledge base a question. Disabled while `query` is blank.
 *
 * Args:
 *     scope: One project (plus its workspace's documents and lessons) or a whole workspace.
 *     query: What to look for, e.g. "lintel over W3".
 */
export function useKnowledgeSearch(scope: KnowledgeScope, query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: qk.knowledgeSearch(scope, q),
    queryFn: () => api.searchKnowledge(scope, q),
    enabled: q.length > 0,
    staleTime: 30_000,
  });
}

// ---------------------------------------------------------------------------
// Company knowledge: requirements and past reviews (docs/company-knowledge-v2.md)
// ---------------------------------------------------------------------------

/** The workspace's company documents (both groups), newest first. Polls every 1.5 s while a document is being processed, and stops when none is. */
export function useCompanyDocuments(workspaceId: string | null | undefined) {
  return useQuery({
    queryKey: qk.companyDocuments(workspaceId ?? "none"),
    queryFn: () => api.companyDocuments(workspaceId as string),
    enabled: !!workspaceId,
    refetchInterval: (q) => libraryPollInterval(q.state.data),
  });
}

/** One company document with its text, for the source reader. Disabled while `documentId` is null. */
export function useCompanyDocument(documentId: string | null) {
  return useQuery({
    queryKey: qk.companyDocument(documentId ?? "none"),
    queryFn: () => api.companyDocument(documentId as string),
    enabled: !!documentId,
    staleTime: 60_000,
  });
}

/**
 * What one company document gave: a requirements document's checks, or a
 * past review's comments and recurring problems. Disabled while `documentId`
 * is null (e.g. the row is folded).
 *
 * Args:
 *     documentId: The document.
 *     version: Changes when the document is read again, e.g. its `processed_at`.
 */
export function useCompanyLearned(documentId: string | null, version: string | null | undefined) {
  return useQuery({
    queryKey: qk.companyLearned(documentId ?? "none", version ?? ""),
    queryFn: () => api.companyDocumentLearned(documentId as string),
    enabled: !!documentId,
  });
}

/**
 * The problems reviewers keep flagging, most comments first.
 *
 * Args:
 *     workspaceId: The workspace; disabled while empty.
 *     poll: True while a past review is still being read, so new problems appear as they are learned.
 */
export function useReviewPatterns(workspaceId: string | null | undefined, poll = false) {
  return useQuery({
    queryKey: qk.reviewPatterns(workspaceId ?? "none"),
    queryFn: () => api.reviewPatterns(workspaceId as string),
    enabled: !!workspaceId,
    refetchInterval: poll ? 3000 : false,
  });
}

/**
 * One past review comment, for the markup viewer. Stepping to another
 * comment keeps the last one on screen until the new one arrives.
 * Disabled while `commentId` is null.
 */
export function useReviewComment(commentId: string | null) {
  return useQuery({
    queryKey: qk.reviewComment(commentId ?? "none"),
    queryFn: () => api.reviewComment(commentId as string),
    enabled: !!commentId,
    placeholderData: keepPreviousData,
    // The file address is signed for about an hour; a comment seen recently need not be fetched again.
    staleTime: 5 * 60_000,
  });
}

/** The company documents as one project sees them, each switched on or off. Polls while one is being processed. */
export function useProjectCompanySources(projectId: string) {
  return useQuery({
    queryKey: qk.projectCompanySources(projectId),
    queryFn: () => api.projectCompanySources(projectId),
    refetchInterval: (q) => libraryPollInterval(q.state.data),
  });
}

/** The project's uploaded documents that give inspectors, with their topics. */
export function useInspectorDocuments(projectId: string) {
  return useQuery({
    queryKey: qk.inspectorDocuments(projectId),
    queryFn: () => api.inspectorDocuments(projectId),
    staleTime: 15_000,
  });
}

/**
 * The project's latest inspector run, polled every second while it runs.
 * Each new finding refreshes the project's issues so its pin appears on the
 * canvas as soon as the inspector's sheet is done.
 */
export function useInspectorRun(projectId: string, enabled: boolean) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: qk.inspectorRun(projectId),
    queryFn: () => api.inspectorRun(projectId),
    enabled,
    refetchInterval: (q) => (q.state.data?.status === "running" ? 1000 : false),
  });
  const count = query.data?.findings.length ?? 0;
  const last = useRef(-1);
  useEffect(() => {
    if (count === last.current) return;
    last.current = count;
    if (count > 0) void queryClient.invalidateQueries({ queryKey: qk.findings(projectId) });
  }, [count, projectId, queryClient]);
  return query;
}
