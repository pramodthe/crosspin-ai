/**
 * Typed client for the REST API (docs/contract.md). Every function throws an
 * `ApiError` carrying the server's `detail` message on a non-2xx response.
 *
 * Every request carries the session token (`Authorization: Bearer <token>`,
 * see `lib/auth/token.ts`). A 401 means the session is missing or expired:
 * the token is forgotten and the person is sent to `/login?next=<this page>`
 * (except for log-in and sign-up, where 401 means a wrong password).
 */
import { authHeader, clearSessionToken, handleUnauthorized, setSessionToken } from "../auth/token";
import type {
  AgentOut,
  Alignment,
  BBox,
  CommentOut,
  CrossDisciplineResult,
  Discipline,
  ElementOut,
  EvidenceItem,
  FindingOut,
  FindingStatus,
  MeasurementOut,
  NoticeOut,
  Point,
  Project,
  ProjectDetail,
  RevisionChanges,
  RuleListOut,
  RuleOut,
  RunReport,
  SheetRevisionOut,
  DocumentOut,
  CompanyDocumentOut,
  AgentDetail,
  Dashboard,
  KnowledgeAnswer,
  KnowledgeGraph,
  KnowledgeSourceKind,
  KnowledgeStats,
  LessonOut,
  InspectorDocument,
  InspectorRun,
  Workspace,
  WorkspaceDetail,
  GuestResult,
  LoginResult,
  Me,
  SignupResult,
  CompanyDocumentDetail,
  CompanyDocumentGroup,
  CompanyDocumentKind,
  CompanyDocumentLearned,
  CompanyLibraryDocument,
  ProjectCompanySource,
  ReviewCommentDetail,
  ReviewPatternOut,
} from "./types";

export const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Read the server's `detail` message from an error response. */
async function errorFrom(res: Response): Promise<ApiError> {
  let detail = res.statusText;
  try {
    const data = await res.json();
    detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? data);
  } catch {
    /* not JSON */
  }
  return new ApiError(res.status, detail);
}

async function request<T>(method: string, path: string, body?: unknown, init?: RequestInit): Promise<T> {
  const isForm = typeof FormData !== "undefined" && body instanceof FormData;
  const { headers: extraHeaders, ...rest } = init ?? {};
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers: {
      ...(body && !isForm ? { "Content-Type": "application/json" } : {}),
      ...authHeader(),
      ...(extraHeaders as Record<string, string> | undefined),
    },
    body: body === undefined ? undefined : isForm ? (body as FormData) : JSON.stringify(body),
    ...rest,
  });
  if (!res.ok) {
    if (res.status === 401) handleUnauthorized(path);
    throw await errorFrom(res);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Keep the token of a new session, then hand the result back. */
function remember<R extends { token: string }>(result: R): R {
  setSessionToken(result.token);
  return result;
}

/** The browser's time zone, e.g. "Australia/Sydney", so dashboard days are local days. */
function viewerTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export const api = {
  health: () =>
    request<{
      status: string;
      llm: "configured" | "offline";
      provider?: string;
      model?: string;
      database?: "postgresql" | "sqlite";
      storage?: string;
      embeddings?: { provider: string; model: string; fallback: boolean };
    }>("GET", "/health"),

  // accounts and sessions: signup, login and guest keep the new token themselves
  signup: (email: string, password: string, name: string) =>
    request<SignupResult>("POST", "/auth/signup", { email, password, name }).then(remember),
  login: (email: string, password: string) => request<LoginResult>("POST", "/auth/login", { email, password }).then(remember),
  guest: () => request<GuestResult>("POST", "/auth/guest").then(remember),
  /** End the session on the server and forget the token; works offline too. */
  logout: () =>
    request<void>("POST", "/auth/logout")
      .catch(() => undefined)
      .finally(clearSessionToken),
  me: () => request<Me>("GET", "/auth/me"),

  // projects
  createProject: (name: string, workspaceId?: string | null) => request<Project>("POST", "/projects", { name, workspace_id: workspaceId ?? null }),
  openDemo: (workspaceId?: string | null) => request<Project>("POST", "/projects/demo", { workspace_id: workspaceId ?? null }),

  // workspaces and dashboards (docs/contract-v2.md)
  createWorkspace: (name: string) => request<Workspace>("POST", "/workspaces", { name }),
  workspace: (workspaceId: string) => request<WorkspaceDetail>("GET", `/workspaces/${workspaceId}`),
  /** Only the workspace's owner may change its settings; a member gets 403. */
  patchWorkspaceSettings: (workspaceId: string, body: { vision_reading?: boolean }) =>
    request<Workspace>("PATCH", `/workspaces/${workspaceId}/settings`, body),
  workspaceDashboard: (workspaceId: string, days = 30) =>
    request<Dashboard>("GET", `/workspaces/${workspaceId}/dashboard?days=${days}&tz=${encodeURIComponent(viewerTimeZone())}`),
  projectDashboard: (projectId: string, days = 30) =>
    request<Dashboard>("GET", `/projects/${projectId}/dashboard?days=${days}&tz=${encodeURIComponent(viewerTimeZone())}`),
  agentDetail: (agentId: string, projectId?: string) =>
    request<AgentDetail>("GET", `/agents/${agentId}${projectId ? `?project_id=${projectId}` : ""}`),

  // knowledge
  searchKnowledge: (scope: { projectId: string } | { workspaceId: string }, query: string, opts?: { limit?: number; kinds?: KnowledgeSourceKind[]; expand?: boolean }) =>
    request<KnowledgeAnswer>(
      "POST",
      "projectId" in scope ? `/projects/${scope.projectId}/knowledge/search` : `/workspaces/${scope.workspaceId}/knowledge/search`,
      { query, limit: opts?.limit ?? 8, kinds: opts?.kinds ?? null, expand: opts?.expand ?? true },
    ),
  knowledgeStats: (scope: { projectId: string } | { workspaceId: string }) =>
    request<KnowledgeStats>("GET", "projectId" in scope ? `/projects/${scope.projectId}/knowledge/stats` : `/workspaces/${scope.workspaceId}/knowledge/stats`),
  reindexKnowledge: (projectId: string) => request<{ indexed: number; skipped: number }>("POST", `/projects/${projectId}/knowledge/reindex`),
  graph: (projectId: string, around: { elementId: string } | { tag: string }, hops = 2) =>
    request<KnowledgeGraph>(
      "GET",
      `/projects/${projectId}/graph?${"elementId" in around ? `element_id=${around.elementId}` : `tag=${encodeURIComponent(around.tag)}`}&hops=${hops}`,
    ),
  workspaceDocuments: (workspaceId: string) =>
    request<(CompanyDocumentOut & { project_id: string; project_name: string })[]>("GET", `/workspaces/${workspaceId}/company-documents`),
  lessons: (scope: { projectId: string } | { workspaceId: string }) =>
    request<LessonOut[]>("GET", "projectId" in scope ? `/projects/${scope.projectId}/lessons` : `/workspaces/${scope.workspaceId}/lessons`),
  generateLessons: (projectId: string) => request<LessonOut[]>("POST", `/projects/${projectId}/lessons/generate`),
  patchLesson: (id: string, body: { status?: LessonOut["status"]; title?: string; body?: string; takeaways?: string[] }) =>
    request<LessonOut>("PATCH", `/lessons/${id}`, body),
  lessonToRule: (id: string) => request<RuleOut>("POST", `/lessons/${id}/rule`),
  getProject: (projectId: string) => request<ProjectDetail>("GET", `/projects/${projectId}`),

  // inspectors: checks from an uploaded document (a code, a standard)
  inspectorDocuments: (projectId: string) => request<InspectorDocument[]>("GET", `/projects/${projectId}/inspector-documents`),
  startInspectorRun: (projectId: string, body: { document_id: string; disciplines?: Discipline[] | null }) =>
    request<InspectorRun>("POST", `/projects/${projectId}/inspectors/run`, body),
  /** The project's latest run, or null when none has been started in this API process. */
  inspectorRun: (projectId: string) => request<InspectorRun | null>("GET", `/projects/${projectId}/inspectors/run`),

  // files and documents
  upload: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ blob_url: string; file_name: string; size: number }>("POST", "/uploads", form);
  },
  registerDocument: (projectId: string, blobUrl: string, fileName: string, discipline: Discipline) =>
    request<{ document: DocumentOut; sheet_revisions: SheetRevisionOut[] }>("POST", `/projects/${projectId}/documents`, {
      blob_url: blobUrl,
      file_name: fileName,
      discipline,
    }),
  ingest: (sheetRevisionId: string) => request<SheetRevisionOut>("POST", `/sheet-revisions/${sheetRevisionId}/ingest`),
  finalizeDocument: (documentId: string, visitorId: string) =>
    request<{ links: number; cross_discipline: CrossDisciplineResult }>("POST", `/documents/${documentId}/finalize`, {
      visitor_id: visitorId,
    }),
  suggestDiscipline: (projectId: string, fileName: string) =>
    request<{ discipline: Discipline | null; reason: string }>("POST", `/projects/${projectId}/suggest-discipline`, { file_name: fileName }),

  // sheets
  patchSheetRevision: (
    id: string,
    body: { title_fields?: Partial<Record<"sheet_number" | "title" | "revision" | "scale", string>>; confirm_revision?: boolean },
  ) => request<SheetRevisionOut>("PATCH", `/sheet-revisions/${id}`, body),
  calibrate: (id: string, p1Pt: Point, p2Pt: Point, distanceMm: number) =>
    request<SheetRevisionOut>("POST", `/sheet-revisions/${id}/calibrate`, { p1_pt: p1Pt, p2_pt: p2Pt, distance_mm: distanceMm }),
  addView: (id: string, bboxPt: BBox, scaleDenominator: number, name: string) =>
    request<SheetRevisionOut>("POST", `/sheet-revisions/${id}/views`, { bbox_pt: bboxPt, scale_denominator: scaleDenominator, name }),
  elements: (id: string, type?: string) =>
    request<ElementOut[]>("GET", `/sheet-revisions/${id}/elements${type ? `?type=${encodeURIComponent(type)}` : ""}`),
  element: (elementId: string) => request<ElementOut>("GET", `/elements/${elementId}`),
  snap: (id: string) => request<{ segments: [number, number, number, number][] }>("GET", `/sheet-revisions/${id}/snap`),
  changes: (sheetId: string, fromRevisionId?: string, toRevisionId?: string) => {
    const q = new URLSearchParams();
    if (fromRevisionId) q.set("from", fromRevisionId);
    if (toRevisionId) q.set("to", toRevisionId);
    return request<RevisionChanges>("GET", `/sheets/${sheetId}/changes?${q}`);
  },
  align: (baseId: string, otherId: string, manualPoints?: { base: Point[]; other: Point[] }) =>
    request<Alignment>("POST", "/alignments", { base_id: baseId, other_id: otherId, manual_points: manualPoints ?? null }),

  // measurements
  measurements: (projectId: string) => request<MeasurementOut[]>("GET", `/projects/${projectId}/measurements`),
  addMeasurement: (sheetRevisionId: string, body: { kind: "length" | "area"; points_pt: Point[]; author_name: string }) =>
    request<MeasurementOut>("POST", `/sheet-revisions/${sheetRevisionId}/measurements`, body),
  deleteMeasurement: (id: string) => request<void>("DELETE", `/measurements/${id}`),

  // findings
  findings: (projectId: string, includeLowConfidence = true) =>
    request<FindingOut[]>("GET", `/projects/${projectId}/findings?include_low_confidence=${includeLowConfidence}`),
  createFinding: (projectId: string, body: { title: string; body: string; evidence: EvidenceItem[]; author_name: string }) =>
    request<FindingOut>("POST", `/projects/${projectId}/findings`, body),
  setFindingStatus: (id: string, status: FindingStatus, statusBy: string, disableRule = false) =>
    request<FindingOut>("PATCH", `/findings/${id}`, { status, status_by: statusBy, disable_rule: disableRule }),
  /** Triage an issue: any of status (needs status_by), assignee, feedback. "" clears assignee or feedback. */
  patchFinding: (
    id: string,
    body: { status?: FindingStatus; status_by?: string; disable_rule?: boolean; assignee?: string; feedback?: "up" | "down" | "" },
  ) => request<FindingOut>("PATCH", `/findings/${id}`, body),
  comments: (findingId: string) => request<CommentOut[]>("GET", `/findings/${findingId}/comments`),
  addComment: (findingId: string, authorName: string, body: string) =>
    request<CommentOut>("POST", `/findings/${findingId}/comments`, { author_name: authorName, body }),
  /** Download every finding as CSV, with the session header, as "<project>-findings.csv". */
  downloadFindingsCsv: async (projectId: string): Promise<void> => {
    const path = `/projects/${projectId}/findings.csv`;
    const res = await fetch(`${API_BASE}${path}`, { headers: authHeader() });
    if (!res.ok) {
      if (res.status === 401) handleUnauthorized(path);
      throw await errorFrom(res);
    }
    const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? "findings.csv";
    const url = URL.createObjectURL(await res.blob());
    const link = Object.assign(document.createElement("a"), { href: url, download: name });
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  },

  // rules and company documents
  ruleLists: (projectId: string) => request<RuleListOut[]>("GET", `/projects/${projectId}/rule-lists`),
  addRule: (ruleListId: string, text: string) => request<RuleOut>("POST", `/rule-lists/${ruleListId}/rules`, { text }),
  patchRule: (id: string, body: { enabled?: boolean; confirmed?: boolean; text?: string }) => request<RuleOut>("PATCH", `/rules/${id}`, body),
  deleteRule: (id: string) => request<void>("DELETE", `/rules/${id}`),
  registerCompanyDocument: (projectId: string, blobUrl: string, fileName: string) =>
    request<{ company_document: CompanyDocumentOut; rule_list: RuleListOut; discarded: number }>(
      "POST",
      `/projects/${projectId}/company-documents`,
      { blob_url: blobUrl, file_name: fileName },
    ),

  // company knowledge: requirements and past reviews (docs/company-knowledge-v2.md section 4)
  /** The workspace's company documents, newest first; `group` keeps one group only. */
  companyDocuments: (workspaceId: string, group?: CompanyDocumentGroup | null) =>
    request<CompanyLibraryDocument[]>("GET", `/workspaces/${workspaceId}/company-documents${group ? `?group=${group}` : ""}`),
  /** Add an uploaded file to company knowledge, e.g. with `kind` "requirements" or "past_review". Without `kind` the API guesses it. */
  addCompanyDocument: (workspaceId: string, blobUrl: string, fileName: string, kind?: CompanyDocumentKind | null) =>
    request<CompanyLibraryDocument>("POST", `/workspaces/${workspaceId}/company-documents`, { blob_url: blobUrl, file_name: fileName, ...(kind ? { kind } : {}) }),
  companyDocument: (documentId: string) => request<CompanyDocumentDetail>("GET", `/company-documents/${documentId}`),
  retryCompanyDocument: (documentId: string) => request<CompanyLibraryDocument>("POST", `/company-documents/${documentId}/retry`),
  /** Delete a document; the answer counts what went, e.g. `{deleted, rules_deleted, comments}`. */
  deleteCompanyDocument: (documentId: string) => request<Record<string, number | string> | undefined>("DELETE", `/company-documents/${documentId}`),
  /** What a document gave: a requirements document's checks, or a past review's comments and recurring problems. */
  companyDocumentLearned: (documentId: string) => request<CompanyDocumentLearned>("GET", `/company-documents/${documentId}/learned`),
  /** Switch every check of a requirements document on or off; answers how many changed. */
  setDocumentChecks: (documentId: string, enabled: boolean) => request<{ changed: number }>("POST", `/company-documents/${documentId}/checks`, { enabled }),
  /** The problems reviewers keep flagging, most comments first. */
  reviewPatterns: (workspaceId: string) => request<ReviewPatternOut[]>("GET", `/workspaces/${workspaceId}/review-patterns`),
  /** Switch a recurring problem's check on or off ("Check for this in every review"), or rename it. */
  patchReviewPattern: (patternId: string, body: { check_enabled?: boolean; title?: string }) => request<ReviewPatternOut>("PATCH", `/review-patterns/${patternId}`, body),
  /** One past review comment with its file, page size and the other comments of the same file. */
  reviewComment: (commentId: string) => request<ReviewCommentDetail>("GET", `/review-comments/${commentId}`),
  projectCompanySources: (projectId: string) => request<ProjectCompanySource[]>("GET", `/projects/${projectId}/company-sources`),
  /** Switch one company document on or off for one project; the project's agents stop or start using it. */
  setProjectCompanySource: (projectId: string, documentId: string, enabled: boolean) =>
    request<ProjectCompanySource[]>("PUT", `/projects/${projectId}/company-sources/${documentId}`, { enabled }),

  // agents, runs, notices
  agents:(projectId: string) => request<AgentOut[]>("GET", `/agents?project_id=${projectId}`),
  run: (runId: string) => request<RunReport>("GET", `/runs/${runId}`),
  latestRun: (projectId: string) => request<RunReport | null>("GET", `/projects/${projectId}/runs/latest`),
  notices: (projectId: string) => request<NoticeOut[]>("GET", `/projects/${projectId}/notices`),
  patchNotice: (id: string, body: { subject?: string; body?: string; status?: "draft" | "approved" | "discarded" }) =>
    request<NoticeOut>("PATCH", `/notices/${id}`, body),

  // demo helpers (R20.3)
  demoUploadRevisionB: (projectId: string) =>
    request<{ document: DocumentOut; sheet_revisions: SheetRevisionOut[] }>("POST", `/projects/${projectId}/demo/revision-b`),
  demoUploadChecklist: (projectId: string) =>
    request<{ company_document: CompanyDocumentOut; rule_list: RuleListOut; discarded: number }>(
      "POST",
      `/projects/${projectId}/demo/checklist`,
    ),
};

export const AGENT_RUN_URL = `${API_BASE}/agents/coordinator/run`;
