/**
 * Shapes returned by the API (REST JSON is snake_case) and the AG-UI events
 * streamed by POST /agents/coordinator/run. The source of truth is
 * docs/contract.md; keep this file in step with it.
 *
 * Units: `_pt` = PDF points on the page (1/72 inch, origin top-left, y down);
 * `_mm` = real-world millimetres. Boxes are [x0, y0, x1, y1].
 */

export type BBox = [number, number, number, number];
export type Point = [number, number];
export type Discipline = "architectural" | "structural";
export type SheetStatus = "waiting" | "reading" | "ready" | "failed" | "unsupported";
export type FindingStatus = "open" | "resolved" | "dismissed";

export interface Project {
  id: string;
  workspace_id?: string | null;
  name: string;
  created_at: string;
  is_demo: boolean;
}

export interface DocumentOut {
  id: string;
  file_name: string;
  discipline: Discipline;
  page_count: number;
  created_at: string;
}

export interface ViewOut {
  id: string;
  name: string;
  bbox_pt: BBox;
  scale_denominator: number | null;
  origin_pt: Point;
  source: "title_block" | "view_title" | "user" | "calibration";
}

export interface SheetWarning {
  code: string; // e.g. "scale_mismatch", "needs_confirmation", "no_gridlines"
  message: string;
  bbox_pt?: BBox | null;
}

export interface SheetRevisionOut {
  id: string;
  sheet_id: string | null;
  document_id: string;
  page_index: number; // 0-based page in the PDF at file_url
  discipline: Discipline;
  sheet_number: string | null;
  title: string | null;
  revision: string | null;
  status: SheetStatus;
  status_reason: string | null;
  scale_status: "set" | "not_set" | "user";
  needs_confirmation: boolean;
  revision_conflict: boolean;
  width_pt: number;
  height_pt: number;
  is_current: boolean;
  element_counts: Record<string, number>;
  layers: { name: string; on: boolean }[];
  warnings: SheetWarning[];
  file_url: string; // browser-fetchable PDF address
  views: ViewOut[];
}

export interface SheetOut {
  id: string;
  discipline: Discipline;
  sheet_number: string;
  title: string;
  current_revision_id: string | null;
  revisions: SheetRevisionOut[]; // oldest first
}

export interface CompanyDocumentOut {
  id: string;
  file_name: string;
  created_at: string;
  file_url: string; // browser-fetchable address of the document (guideline citations)
}

export interface ProjectDetail {
  project: Project;
  documents: DocumentOut[];
  sheets: SheetOut[];
  unassigned_revisions: SheetRevisionOut[]; // pages not yet read (no sheet number yet)
  company_documents: CompanyDocumentOut[];
}

export interface ElementOut {
  id: string;
  sheet_revision_id: string;
  view_id: string | null;
  type: string; // title_field | tag | schedule | schedule_row | gridline | grid_intersection | dimension | reference | note | sheet_list_entry | change_region
  tag: string | null;
  tag_kind: string | null;
  text: string | null;
  bbox_pt: BBox;
  bbox_mm: BBox | null;
  position_mm: Point | null;
  attributes: Record<string, unknown>;
  layer: string | null;
  confidence: number;
  source: "reader" | "model" | "user";
}

export interface EvidenceItem {
  sheet_revision_id: string;
  bbox_pt: BBox;
  bbox_mm: BBox | null;
  element_id: string | null;
  quote: string | null;
  label: string | null;
}

export interface FindingOut {
  id: string;
  project_id: string;
  run_id: string | null;
  author_kind: "agent" | "user";
  author_id: string;
  author_name: string; // agent display name, or the person's display name
  colour: string; // hex, identifies the author (R9.2)
  rule_id: string | null;
  rule_key: string | null;
  rule_text: string | null;
  kind: "rule" | "mismatch" | "review_needed" | "possible_effect" | "manual" | "observation"; // "observation": a reviewer agent's own, tied to no rule
  title: string;
  body: string;
  evidence: EvidenceItem[];
  severity: "info" | "check" | "warning";
  confidence: number;
  low_confidence: boolean; // confidence < 0.5 (R21.3)
  status: FindingStatus;
  status_by: string | null;
  status_at: string | null;
  model_served: string | null;
  number: number | null; // issue number within the project: 1, 2, 3, ...
  recommendation: string | null; // a suggested next step for a person
  assignee: string | null; // who is asked to look at it, e.g. "Structural engineer"
  feedback: "up" | "down" | null; // was it useful
  source_document_id: string | null;
  source_document_name: string | null;
  source_page: number | null;
  source_quote: string | null;
  notice_id: string | null;
  notice_status: "draft" | "approved" | "discarded" | null;
  comment_count: number;
  created_at: string;
  updated_at: string;
  /**
   * The company knowledge the issue cites (docs/company-knowledge-v2.md
   * section 4): requirement quotes, and past review comments that raised the
   * same problem ("Raised before"). Empty or absent when none.
   */
  company_citations?: FindingCompanyCitation[];
}

/**
 * One company citation stored with an issue. `source_kind` "review_comment"
 * is a past reviewer's comment on the same problem (the `comment_id` and
 * reviewer fields are set); anything else is a requirement: a quoted line of
 * a company document (`document`, `page`, `line`, `quote`).
 */
export interface FindingCompanyCitation {
  source_kind?: "company_entity" | "company_document" | "review_comment";
  // A requirement (part 1 shape)
  entity_id?: string | null;
  entity_type?: string | null;
  /** What the requirement is about, e.g. "Window tags in schedule". */
  name?: string | null;
  document_id?: string | null;
  /** The document's file name. */
  document?: string | null;
  document_kind?: string | null;
  page?: number | null;
  line?: number | null;
  quote?: string | null;
  /** E.g. "qa.md, line 7". */
  label?: string | null;
  // A past review comment ("Raised before")
  comment_id?: string | null;
  file_name?: string | null;
  sheet_number?: string | null;
  project_name?: string | null;
  reviewer?: string | null;
  reviewer_role?: ReviewerRole | string | null;
  /** The comment as the reviewer wrote it. */
  text?: string | null;
  pattern_id?: string | null;
  pattern_title?: string | null;
}

export interface CommentOut {
  id: string;
  finding_id: string;
  author_name: string;
  body: string;
  created_at: string;
}

export interface MeasurementOut {
  id: string;
  sheet_revision_id: string;
  kind: "length" | "area";
  points_pt: Point[];
  value: number; // mm for length, m2 for area
  dx_mm: number | null;
  dy_mm: number | null;
  author_name: string;
  created_at: string;
}

export interface RuleOut {
  id: string;
  rule_list_id: string;
  key: string;
  text: string;
  kind: "lookup" | "judged";
  interpretation: string;
  enabled: boolean;
  confirmed: boolean;
  dry_run_count: number | null;
  source: "built_in" | "company_document" | "user";
  source_document_name: string | null;
  source_page: number | null;
  source_quote: string | null;
  /** "company": a rule of the workspace's company library, shared by every project; "project": this project's own. */
  scope?: "company" | "project";
  /** False when the rule's company document is switched off for this project, so reviews here skip it. */
  source_enabled?: boolean;
}

export interface RuleListOut {
  id: string;
  key: string;
  name: string;
  agent_id: string;
  source: "built_in" | "company_document" | "user";
  rules: RuleOut[];
  /** "company": a list of the company library, shared by every project of the workspace. */
  scope?: "company" | "project";
  /** The company document the list was proposed from; null otherwise. */
  source_document_id?: string | null;
  /** False when that document is switched off for this project. */
  source_enabled?: boolean;
}

export interface AgentOut {
  id: string;
  name: string;
  role: string;
  colour: string;
  rule_count: number;
  kind: "chat" | "reviewer";
}

export interface ElementChange {
  kind: "added" | "removed" | "changed" | "moved";
  element_type: string;
  tag: string | null;
  new_element_id: string | null;
  old_element_id: string | null;
  changed_attributes: Record<string, [unknown, unknown]>;
  bbox_pt: BBox;
  description: string;
  related_tag: string | null;
}

export interface ChangeRegion {
  kind: "added" | "removed";
  bbox_pt: BBox;
  near_element_id: string | null;
  near_tag: string | null;
}

export interface RevisionChanges {
  sheet_id: string;
  sheet_number: string;
  old_revision_id: string;
  new_revision_id: string;
  old_revision: string | null;
  new_revision: string | null;
  element_changes: ElementChange[];
  regions: ChangeRegion[];
}

export interface NoticeOut {
  id: string;
  project_id: string;
  run_id: string | null;
  to_discipline: Discipline;
  subject: string;
  body: string;
  status: "draft" | "approved" | "discarded";
  finding_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface CrossDisciplineResult {
  run_id: string | null;
  changes: RevisionChanges[];
  findings: FindingOut[];
  notices: NoticeOut[];
  message: string;
}

export interface Alignment {
  transform: [number, number, number, number, number, number]; // other page pt -> base page pt
  method: "grid" | "manual" | "sheet_position";
  matched_labels: string[];
  max_mismatch_mm: number | null;
  scale_factor: number;
  warning: string | null;
  needs_manual_points: boolean;
}

export interface RunAgentReport {
  id: string;
  name: string;
  checks_total: number;
  checks_done: number;
  passed: number;
  flagged: number;
  not_applicable: number;
  not_completed: number;
  findings: number;
}

export interface RunReport {
  run_id: string;
  kind: "review" | "cross_discipline";
  status: "running" | "finished" | "stopped" | "failed";
  started_at: string;
  finished_at: string | null;
  duration_s: number | null;
  agents: RunAgentReport[];
  models: { model: string; count: number }[];
  not_completed: { rule_key: string; sheet_number: string | null; reason: string }[];
  not_run: { rule_key: string; reason: string }[];
  scope_statement: string; // e.g. "Checked 5 sheets against 7 rules." (R21.2)
  /** Every rule in scope with its outcome, so nothing unchecked looks clean (R19.7). */
  rules?: {
    rule_id: string;
    rule_key: string | null;
    rule_text: string | null;
    agent_id: string | null;
    kind: "lookup" | "judged" | null;
    status: "passed" | "flagged" | "not_applicable" | "not_completed" | "not_run";
    /** "company": a rule of the workspace's company library. */
    scope?: "company" | "project";
    passed: number;
    flagged: number;
    not_applicable: number;
    not_completed: number;
  }[];
  findings_total?: number;
  first_finding_s?: number | null;
  /** How many of the rules that ran came from the company library. */
  company_rules?: number;
  /** Online reviews only: what each reviewer agent reported when it finished, by agent id. */
  agent_reports?: Record<string, ReviewerAgentReport>;
}

/** A reviewer agent's own report at the end of an online review. */
export interface ReviewerAgentReport {
  status: "finished" | "stopped" | "failed"; // "stopped": it reached its budget of requests or time
  summary: string;
  issues_raised: number[]; // numbers of the issues it raised itself with raise_issue
  checks_not_completed: string[]; // e.g. "arch-core.wet-areas-waterproofing on A-201"
  model_requests: number;
}

// ---------------------------------------------------------------------------
// AG-UI (camelCase on the wire, as the protocol defines)
// ---------------------------------------------------------------------------

/** The canvas state sent with every message (R12.1). */
export interface CanvasContext {
  projectId: string;
  activeSheetRevisionId: string | null;
  activeSheetNumber: string | null;
  visibleRegionPt: BBox | null;
  selection: { elementIds: string[]; elements: { id: string; type: string; tag: string | null }[]; findingId: string | null };
  visibleLayers: string[];
  hiddenLayers: string[];
  overlay: { baseSheetRevisionId: string; otherSheetRevisionId: string } | null;
  recentEvents: { kind: "upload" | "revision" | "finding_status" | "company_document"; detail: string; at: string }[];
}

export interface AgUiMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
}

export interface RunAgentInput {
  threadId: string;
  runId: string;
  state: Record<string, unknown>;
  messages: AgUiMessage[];
  tools: never[];
  context: { description: string; value: string }[]; // [{description: "canvas_state", value: JSON.stringify(CanvasContext)}]
  forwardedProps: { projectId: string; visitorId: string; displayName: string; includedAgentIds: string[] };
}

export type BrowserToolName =
  | "canvas_go_to"
  | "canvas_highlight"
  | "canvas_clear_highlights"
  | "canvas_set_layers"
  | "canvas_overlay"
  | "canvas_show_measure"
  | "notice_review";

export interface CanvasGoToArgs {
  sheetRevisionId: string;
  bboxPt?: BBox | null;
  label?: string | null;
}
export interface CanvasHighlightArgs {
  sheetRevisionId: string;
  items: { elementId?: string | null; bboxPt: BBox; label?: string | null }[];
  colour?: string | null;
  label?: string | null;
}
export interface CanvasSetLayersArgs {
  sheetRevisionId?: string | null;
  layers?: Record<string, boolean>;
  overlays?: Partial<Record<"pins" | "highlights" | "measurements" | "changes", boolean>>;
}
export interface CanvasOverlayArgs {
  baseSheetRevisionId: string;
  otherSheetRevisionId: string;
  alignment: Alignment;
}
export interface CanvasShowMeasureArgs {
  sheetRevisionId: string;
  pointsPt: [Point, Point];
  distanceMm: number;
  dxMm: number;
  dyMm: number;
}
export interface NoticeReviewArgs {
  notice: NoticeOut;
}

export type AgUiEvent =
  | { type: "RUN_STARTED"; threadId: string; runId: string }
  | { type: "RUN_FINISHED"; threadId: string; runId: string }
  | { type: "RUN_ERROR"; message: string; code?: string | null }
  | { type: "TEXT_MESSAGE_START"; messageId: string; role: "assistant" }
  | { type: "TEXT_MESSAGE_CONTENT"; messageId: string; delta: string }
  | { type: "TEXT_MESSAGE_END"; messageId: string }
  | { type: "TOOL_CALL_START"; toolCallId: string; toolCallName: string; parentMessageId?: string | null }
  | { type: "TOOL_CALL_ARGS"; toolCallId: string; delta: string }
  | { type: "TOOL_CALL_END"; toolCallId: string }
  | { type: "TOOL_CALL_RESULT"; messageId: string; toolCallId: string; content: string; role?: "tool" }
  | { type: "STATE_SNAPSHOT"; snapshot: { run?: RunProgressState | null } }
  | { type: "STATE_DELTA"; delta: unknown[] }
  | { type: "STEP_STARTED"; stepName: string }
  | { type: "STEP_FINISHED"; stepName: string }
  | { type: "CUSTOM"; name: CustomEventName; value: unknown };

export type CustomEventName =
  | "finding.created" // value: FindingOut
  | "finding.updated" // value: FindingOut
  | "run.progress" // value: RunProgressState
  | "run.report" // value: RunReport
  | "agent.presence" // value: AgentPresence (status "done" removes it)
  | "agent.step" // value: AgentStep - which stage a reviewer is at, for the "who did what" timeline
  | "action" // value: { text: string } - a short "action taken" line for the chat (R11.4)
  | "changes.detected" // value: RevisionChanges[]
  | "notice.drafted" // value: NoticeOut
  | "knowledge.cited"; // value: { query: string; hits: KnowledgeHit[] } - sources the Coordinator used

export interface RunProgressState {
  id: string;
  status: "running" | "finished" | "stopped" | "failed";
  agents: { id: string; name: string; colour: string; checks_done: number; checks_total: number; findings: number }[];
}

/** One stage of one agent's work, started or done (e.g. "Lookup checks"). */
export interface AgentStep {
  runId: string | null;
  agentId: string;
  agentName: string;
  colour: string;
  step: string; // "read" | "lookup" | "judged" | "cross" | "compare" | "links"
  label: string;
  status: "started" | "done";
  detail: string | null; // e.g. "7 rules, 9 issues so far"
}

export interface AgentPresence {
  agentId: string;
  agentName: string;
  colour: string;
  sheetRevisionId: string;
  bboxPt: BBox | null;
  status: string; // e.g. "Checking tags", or "done"
}

// ---------------------------------------------------------------------------
// Part 2: workspaces, dashboard, agent detail, knowledge (docs/contract-v2.md)
// ---------------------------------------------------------------------------

export interface Workspace {
  id: string;
  name: string;
  created_at: string;
  /** True: a scanned or flattened sheet may be sent to the vision model, in tiles, to be read. */
  vision_reading: boolean;
}

export interface ProjectSummary {
  id: string;
  name: string;
  created_at: string;
  is_demo: boolean;
  sheet_count: number;
  revision_count: number;
  open_issues: number;
  resolved_issues: number;
  last_review_at: string | null;
  last_activity_at: string | null;
}

export interface WorkspaceDetail {
  workspace: Workspace;
  projects: ProjectSummary[]; // newest activity first
}

export interface DashboardTotals {
  projects: number;
  sheets: number;
  sheet_revisions: number;
  elements: number;
  links: number;
  issues_open: number;
  issues_resolved: number;
  issues_dismissed: number;
  reviews: number;
  knowledge_chunks: number;
  lessons: number;
  company_documents: number;
  notices_drafted: number;
  notices_approved: number;
}

export interface Dashboard {
  scope: "workspace" | "project";
  generated_at: string;
  days: number;
  totals: DashboardTotals;
  issues_by_agent: { agent_id: string; agent_name: string; colour: string; open: number; resolved: number; dismissed: number }[];
  issues_by_sheet: { sheet_number: string; project_id: string; open: number; resolved: number; dismissed: number }[]; // most issues first, at most 12
  /** Rule quality: how each rule's issues ended, so noisy rules stand out. */
  issues_by_rule: {
    rule_key: string;
    rule_text: string | null;
    agent_id: string | null;
    raised: number;
    resolved: number;
    dismissed: number;
    thumbs_up: number;
    thumbs_down: number;
  }[];
  issues_over_time: { date: string; raised: number; resolved: number }[]; // one entry per day, oldest first
  reviews: {
    run_id: string;
    project_id: string;
    project_name: string;
    kind: "review" | "cross_discipline";
    started_at: string;
    duration_s: number | null;
    checks: number;
    issues: number;
    not_completed: number;
    agent_ids: string[];
  }[]; // latest first, at most 20
  model_usage: { model: string; requests: number; input_tokens: number; output_tokens: number; failed: number }[];
  activity: {
    at: string;
    kind: "review" | "upload" | "issue_resolved" | "issue_dismissed" | "notice" | "document" | "lesson";
    project_id: string | null;
    project_name: string | null;
    text: string; // e.g. "Revision B of A-101 uploaded"
    actor: string | null; // a person's name or an agent's name
  }[]; // latest first, at most 30
}

export interface AgentDetail extends AgentOut {
  instructions: string;
  triggers: string[]; // "on_request" | "on_revision" | "on_company_document"
  scope: { disciplines: Discipline[] };
  limits: { max_findings_per_rule: number; min_confidence: number };
  rule_lists: { key: string; name: string; rule_count: number }[];
  /** Everything this agent may do; anything else is refused by the server. */
  tools: { name: string; kind: "server" | "browser"; description: string }[];
}

/**
 * "company_entity": an entry of the company index the agents use (no screen of its own);
 * "review_comment": a comment from a past review (docs/company-knowledge-v2.md section 2).
 */
export type KnowledgeSourceKind = "element" | "company_document" | "issue" | "lesson" | "company_entity" | "review_comment";

export interface KnowledgePathStep {
  from_label: string; // e.g. "W3 on A-101"
  relation: string; // e.g. "scheduled_by", "supports", "evidence", "from_rule", "quotes"
  to_label: string; // e.g. "W3 row on A-501"
}

export interface KnowledgeHit {
  chunk_id: string;
  source_kind: KnowledgeSourceKind;
  source_id: string; // element id, company document id, finding id or lesson id
  title: string;
  text: string; // a snippet, at most about 400 characters
  score: number; // 0..1, higher is closer
  via: "semantic" | "keyword" | "hybrid" | "graph";
  path: KnowledgePathStep[]; // for graph hits: how it was reached; empty otherwise
  project_id: string | null;
  project_name: string | null;
  sheet_revision_id: string | null;
  sheet_number: string | null;
  bbox_pt: BBox | null; // for element hits: where it is on the sheet
  meta: Record<string, unknown>; // e.g. { page: 1, line: 3, tag: "W3", issue_number: 10, status: "open" }; a review comment: { comment_id, reviewer, reviewer_role, file_name, page, project_name }
}

export interface KnowledgeGraphNode {
  id: string;
  kind: "element" | "sheet" | "issue" | "rule" | "document" | "lesson" | "company_entity";
  label: string; // e.g. "W3", "A-501", "Issue 10"
  sub_label: string | null; // e.g. "window tag on A-101"
  project_id: string | null;
  sheet_revision_id: string | null;
  bbox_pt: BBox | null;
  colour: string | null; // for issues: the author's colour
}

export interface KnowledgeGraphEdge {
  from: string;
  to: string;
  relation: string;
  basis: string | null; // e.g. "same_mark", "named_in_row"
  confidence: number | null;
}

export interface KnowledgeGraph {
  center: string | null; // node id the graph was built around, if one
  nodes: KnowledgeGraphNode[];
  edges: KnowledgeGraphEdge[];
}

export interface KnowledgeAnswer {
  query: string;
  hits: KnowledgeHit[]; // best first
  graph: KnowledgeGraph; // the hits and what links them
  embedding_provider: string; // "local" | "fireworks" | "hash"
}

export interface KnowledgeStats {
  chunks: number;
  chunks_by_kind: Record<KnowledgeSourceKind, number>;
  documents: number;
  lessons: number;
  embedding_provider: string;
  embedding_model: string;
  fallback: boolean; // true when the configured provider could not load and "hash" is used
  last_indexed_at: string | null;
}

export interface LessonOut {
  id: string;
  workspace_id: string | null;
  project_id: string | null;
  project_name: string | null;
  title: string;
  body: string;
  takeaways: string[];
  finding_ids: string[];
  issue_numbers: number[]; // the issue numbers behind `finding_ids`
  rule_key: string | null;
  source_documents: { id: string; file_name: string; file_url: string }[];
  status: "new" | "accepted" | "archived";
  created_by: string;
  created_at: string;
  updated_at: string;
}

// ---------------------------------------------------------------------------
// Accounts and sessions (POST /auth/signup, /auth/login, /auth/guest; GET /auth/me)
// ---------------------------------------------------------------------------

/** An account. A guest has no email and stops working at `expires_at`. */
export interface UserOut {
  id: string;
  email: string | null; // lower case; null for a guest
  name: string;
  is_guest: boolean;
  created_at: string;
  expires_at: string | null; // guests only (7 days); null for a normal account
}

/** A workspace the signed-in person belongs to, and as what. */
export interface WorkspaceMembership extends Workspace {
  role: "owner" | "member";
}

/** A new session. Send `token` as `Authorization: Bearer <token>`; it is shown only once. */
export interface LoginResult {
  token: string;
  user: UserOut;
}

/** A new account with its first workspace ("<name>'s workspace") and a session. */
export interface SignupResult extends LoginResult {
  workspace: Workspace;
}

/** A guest with a workspace of their own holding a fresh demo copy, and a session. */
export interface GuestResult extends SignupResult {
  project: Project;
}

/** GET /auth/me: the signed-in person and their workspaces, in the order they joined them. */
export interface Me {
  user: UserOut;
  workspaces: WorkspaceMembership[];
}


// ---------------------------------------------------------------------------
// Company knowledge: requirements and past reviews (docs/company-knowledge-v2.md section 4)
// ---------------------------------------------------------------------------

/**
 * What a company document is. New uploads say "requirements" or
 * "past_review"; documents from part 1 keep their older kinds, which the API
 * maps to a group (`CompanyDocumentGroup`).
 */
export type CompanyDocumentKind = "requirements" | "past_review" | "standard" | "specification" | "details" | "spreadsheet" | "past_project" | "other";

/** The two groups of company knowledge: what to follow, and what past reviewers flagged. */
export type CompanyDocumentGroup = "requirements" | "past_reviews";

/** Where a company document is in its processing: queued, then reading, then extracting (learning from it), then ready or failed. */
export type CompanyDocumentStatus = "queued" | "reading" | "extracting" | "ready" | "failed";

/** How far the current step has gone, e.g. `{step: "extracting", done: 12, total: 40}`. Any field may be missing. */
export interface CompanyDocumentProgress {
  step?: string | null;
  done?: number | null;
  total?: number | null;
}

/** How a document was read: with a model ("ai") or by headings and patterns only ("structural"). */
export interface CompanyExtraction {
  mode?: "ai" | "structural" | null;
  model?: string | null;
  /** True when a limit (pages, rows, model budget) stopped the reading early. */
  truncated?: boolean | null;
}

/** What a requirements document gave: the checks found in it and how many are switched on. */
export interface RequirementsLearned {
  checks_found: number;
  checks_on: number;
}

/** What a past review gave: the comments read, who wrote them, on how many sheets, into how many recurring problems. */
export interface PastReviewLearned {
  comments_read: number;
  reviewers: string[];
  sheets: number;
  patterns: number;
}

/** One document of company knowledge (`CompanyDocumentOut` in the contract). */
export interface CompanyLibraryDocument {
  id: string;
  workspace_id: string;
  /** Null for a company-wide document; set for a project-only upload. */
  project_id: string | null;
  project_name?: string | null;
  file_name: string;
  kind: CompanyDocumentKind;
  /** Requirements or past reviews; older servers leave it out (see `documentGroup`). */
  group?: CompanyDocumentGroup | null;
  status: CompanyDocumentStatus;
  /** Why it failed, in words; null otherwise. */
  error: string | null;
  progress: CompanyDocumentProgress | null;
  page_count: number;
  row_count: number;
  rule_count: number;
  extraction: CompanyExtraction | null;
  /** What it gave once ready; null or absent before. */
  learned?: RequirementsLearned | PastReviewLearned | null;
  created_at: string;
  processed_at: string | null;
  uploaded_by_name: string | null;
  /** How many projects of the workspace have it switched on. */
  used_by_projects?: number;
  /** Browser-fetchable address of the original file (signed). */
  file_url?: string | null;
}

/** `GET /company-documents/{id}`: the document with its text, one entry per page (or worksheet). */
export interface CompanyDocumentDetail extends CompanyLibraryDocument {
  /** `title`: a worksheet's name for a spreadsheet, or a drawing-like page's title. */
  pages: { page: number; lines: string[]; title?: string | null; sheet?: string | null; thumbnail_url?: string | null }[];
}

/** A company document as one project sees it: on (its agents use it) or switched off. */
export interface ProjectCompanySource extends CompanyLibraryDocument {
  enabled: boolean;
}

/** One check a requirements document gave: a company rule, with the line it was read from. */
export interface RequirementCheck {
  rule_id: string;
  /** The check in plain words, e.g. "Every window tag has a row in the window schedule." */
  title: string;
  /** The document's own words, found word for word. */
  quote: string | null;
  /** 1 is the first page. */
  page: number | null;
  /** 1 is the first line of the page; null when the quote is no longer found. */
  line: number | null;
  /** On and confirmed: reviews apply it. */
  enabled: boolean;
  /** "lookup" runs without a model; "judged" needs one. */
  kind?: "lookup" | "judged" | null;
}

/** Who wrote a past review comment. */
export type ReviewerRole = "certifier" | "council" | "engineer" | "builder" | "client" | "consultant" | "other";

/** How a comment was made: a PDF markup, an item of a letter, or a row of a register. */
export type MarkupKind = "cloud" | "rectangle" | "ellipse" | "callout" | "note" | "text" | "arrow" | "highlight" | "ink" | "letter_item" | "register_row";

/** One comment from a past review, as the reviewer wrote it (`ReviewCommentOut`). */
export interface ReviewCommentOut {
  id: string;
  document_id: string;
  file_name: string;
  /** The reviewer's own numbering, e.g. "7"; null when none. */
  number: string | null;
  /** The page of the file it is on; 1 is the first page. */
  page: number;
  sheet_number: string | null;
  sheet_title: string | null;
  project_name: string | null;
  /** The markup's box `[x0, y0, x1, y1]` in PDF points, origin top-left, y down; null for letters and registers. */
  rect: BBox | null;
  markup_kind: MarkupKind | string;
  /** The markup's author or the letter's sender, e.g. "Sample Building Surveying (made-up)". */
  reviewer: string;
  reviewer_role: ReviewerRole | string;
  /** The comment as written. */
  text: string;
  /** The drawing words the markup points at, e.g. "W5". */
  target_text: string | null;
  /** E.g. "Closed" in a register. */
  status_in_source: string | null;
  commented_at: string | null;
  pattern_id: string | null;
}

/** `GET /review-comments/{id}`: one comment with its file, the page size and the other comments of the same file. */
export interface ReviewCommentDetail extends ReviewCommentOut {
  /** Signed address of the file the comment is in. */
  file_url: string;
  /** The page's size in PDF points, `[width, height]`; null when the file has no pages (a register). */
  page_size: [number, number] | null;
  /** The ids of every comment of the same file, in order (this one included). */
  siblings: string[];
  /** The recurring problem it belongs to; null when none. */
  pattern_title?: string | null;
}

/** The check a recurring problem suggests: a company rule. "lookup" runs without a model; "judged" needs one. */
export interface ReviewPatternCheck {
  rule_id: string;
  kind: "lookup" | "judged";
  enabled: boolean;
}

/** A problem reviewers keep flagging, grouped from past review comments (`ReviewPatternOut`). */
export interface ReviewPatternOut {
  id: string;
  /** General and plain, e.g. "Window and door tags missing from the schedule". */
  title: string;
  /** One or two sentences: what reviewers ask for. */
  description: string;
  category: string;
  comment_count: number;
  project_count: number;
  reviewer_roles: (ReviewerRole | string)[];
  check: ReviewPatternCheck | null;
  /** Up to 3 comments, varied reviewers first. */
  examples: ReviewCommentOut[];
  documents: { id: string; file_name: string }[];
}

/** `GET /company-documents/{id}/learned` for a requirements document. */
export interface RequirementsLearnedDetail {
  group?: "requirements";
  checks: RequirementCheck[];
}

/** `GET /company-documents/{id}/learned` for a past review. */
export interface PastReviewLearnedDetail {
  group?: "past_reviews";
  comments: ReviewCommentOut[];
  patterns: ReviewPatternOut[];
}

export type CompanyDocumentLearned = RequirementsLearnedDetail | PastReviewLearnedDetail;

// ---------------------------------------------------------------------------
// Inspectors: checks from a document the practice uploaded (inspectors.runs)
// ---------------------------------------------------------------------------

/** One topic of an uploaded document: the passages an inspector checks. */
export interface InspectorTopic {
  key: string;
  title: string;
  passages: number;
}

/** An uploaded document that gives inspectors, with its topics. */
export interface InspectorDocument {
  document_id: string;
  file_name: string;
  kind: string;
  inspectors: InspectorTopic[];
}

/** One inspector's progress in a run. */
export interface InspectorStatus {
  key: string;
  title: string;
  /** Hex colour of the inspector's dot and bar, e.g. "#e11d48". */
  colour: string;
  status: "waiting" | "scanning" | "done" | "stopped" | "failed";
  /** The sheet it is reading now, e.g. "A-101"; null while waiting or done. */
  current_sheet: string | null;
  sheets_total: number;
  sheets_done: number;
  findings: number;
  rejected: number;
  seconds: number;
  summary: string;
}

/** `GET /projects/{id}/inspectors/run`: one run of a document's inspectors. */
export interface InspectorRun {
  id: string;
  project_id: string;
  document_id: string;
  document_name: string;
  status: "running" | "finished" | "failed";
  /** Why nothing ran or why it failed; empty otherwise. */
  reason: string;
  sheets: string[];
  inspectors: InspectorStatus[];
  /** Issues stored so far, in `FindingOut` shape. */
  findings: FindingOut[];
  rejected: number;
  started_at: string;
  finished_at: string | null;
}
