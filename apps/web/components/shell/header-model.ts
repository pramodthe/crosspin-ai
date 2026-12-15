/**
 * What the app header shows, worked out without React so it can be tested:
 * the page tabs for a screen, the model status written for people, and the
 * one-line tooltip on each agent's avatar.
 *
 * The header itself is `AppHeader.tsx`; these functions only decide words and
 * links.
 */

/** The screens the header's tabs lead to. */
export type NavKey = "home" | "canvas" | "dashboard" | "knowledge";

/** A project as the header needs it. */
export interface HeaderProject {
  id: string;
  name: string;
  isDemo: boolean;
}

/** One page tab: its label and address. */
export interface HeaderTab {
  key: NavKey;
  label: string;
  href: string;
}

/**
 * Return the address of the Knowledge screen for a project.
 *
 * Args:
 *     projectId: The project, e.g. "3d2e...".
 *     workspaceId: Its workspace; null or undefined for a project from before workspaces.
 *
 * Returns:
 *     The workspace's knowledge page filtered to the project, or the canvas
 *     with its Knowledge panel open when the project has no workspace.
 */
export function knowledgeHref(projectId: string, workspaceId: string | null | undefined): string {
  return workspaceId ? `/w/${workspaceId}/knowledge?project=${projectId}` : `/p/${projectId}?panel=knowledge`;
}

/**
 * Return the page tabs for a screen.
 *
 * Args:
 *     workspaceId: The workspace the screen belongs to; null when it has none.
 *     project: Set inside a project.
 *
 * Returns:
 *     Canvas, Dashboard and Company knowledge inside a project; Home and Company knowledge on
 *     a workspace screen; empty when there is neither (an error page).
 */
export function headerTabs(workspaceId: string | null, project: HeaderProject | null | undefined): HeaderTab[] {
  if (project) {
    return [
      { key: "canvas", label: "Canvas", href: `/p/${project.id}` },
      { key: "dashboard", label: "Dashboard", href: `/p/${project.id}/dashboard` },
      { key: "knowledge", label: "Company knowledge", href: knowledgeHref(project.id, workspaceId) },
    ];
  }
  if (workspaceId) {
    return [
      { key: "home", label: "Home", href: `/w/${workspaceId}` },
      { key: "knowledge", label: "Company knowledge", href: `/w/${workspaceId}/knowledge` },
    ];
  }
  return [];
}

// ---------------------------------------------------------------------------
// Model status
// ---------------------------------------------------------------------------

/** The `/health` answer, as far as the header reads it. */
export interface HealthInfo {
  llm: "configured" | "offline";
  provider?: string;
  model?: string;
  database?: "postgresql" | "sqlite";
  storage?: string;
  embeddings?: { provider: string; model: string; fallback: boolean };
}

const WORD: Record<string, string> = {
  gpt: "GPT",
  llama: "Llama",
  qwen: "Qwen",
  kimi: "Kimi",
  deepseek: "DeepSeek",
  mixtral: "Mixtral",
  mistral: "Mistral",
  gemma: "Gemma",
  glm: "GLM",
  instruct: "Instruct",
};

/**
 * Write a model id the way a person would say it.
 *
 * Args:
 *     id: The model id the API reports, e.g. "claude-haiku-5-5",
 *         "accounts/fireworks/models/llama-v3p1-70b-instruct" or "gpt-4o-mini".
 *
 * Returns:
 *     E.g. "Claude Haiku 5.5", "Llama v3.1 70B Instruct", "GPT-4o mini".
 *     Null for "auto" or an empty id, where the provider picks the model.
 */
export function modelDisplayName(id: string | null | undefined): string | null {
  const raw = (id ?? "").trim();
  if (!raw || raw.toLowerCase() === "auto") return null;
  // The last path segment, without a trailing date stamp ("-20250929") or "-latest".
  const name = raw
    .split("/")
    .pop()!
    .replace(/[-@](\d{8}|latest)$/i, "");

  const claude = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?$/i.exec(name);
  if (claude) return `Claude ${cap(claude[1])} ${claude[2]}${claude[3] ? `.${claude[3]}` : ""}`;

  const gpt = /^gpt-([^-]+)(?:-(.+))?$/i.exec(name);
  if (gpt) return `GPT-${gpt[1]}${gpt[2] ? ` ${gpt[2].replace(/-/g, " ")}` : ""}`;

  return name
    .split(/[-_]/)
    .filter(Boolean)
    .map((part) => {
      const lower = part.toLowerCase();
      if (WORD[lower]) return WORD[lower];
      if (/^\d+(\.\d+)?[bm]$/i.test(part)) return part.toUpperCase(); // 70b -> 70B
      if (/^v?\d+p\d+$/i.test(part)) return part.toLowerCase().replace("p", "."); // v3p1 -> v3.1
      if (/^v\d/i.test(part)) return part.toLowerCase();
      return cap(part);
    })
    .join(" ");
}

function cap(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1);
}

const PROVIDER: Record<string, string> = { anthropic: "Anthropic", openai: "an OpenAI-compatible endpoint", fireworks: "Fireworks" };

/** The model state written for people: the chip's words, its colour, and what the popover explains. */
export interface ModelStatus {
  /** The chip's text, e.g. "Claude Haiku 5.5" or "Offline mode". */
  label: string;
  /** Green when a model answers, amber in offline mode, red when the API cannot be reached. */
  tone: "ok" | "warn" | "danger";
  /** One or two sentences on what this means for a review. */
  meaning: string;
  /** Facts for the popover, in order: model, database, files, search. Empty when the API cannot be reached. */
  facts: { term: string; value: string }[];
}

/**
 * Describe the model state for the header's status chip.
 *
 * Args:
 *     health: The `/health` answer; undefined while loading.
 *     failed: True when the API could not be reached.
 *
 * Returns:
 *     The chip's label, tone, the meaning and the facts for its popover.
 *     Null while the first answer is still loading.
 */
export function describeModelStatus(health: HealthInfo | undefined, failed: boolean): ModelStatus | null {
  if (failed) {
    return {
      label: "API unreachable",
      tone: "danger",
      meaning: "The browser could not reach the review API, so nothing can be read or reviewed. Check that it is running, then reload.",
      facts: [],
    };
  }
  if (!health) return null;

  const facts: { term: string; value: string }[] = [];
  const offline = health.llm === "offline";
  const display = modelDisplayName(health.model);
  const provider = health.provider ? (PROVIDER[health.provider] ?? cap(health.provider)) : null;
  if (!offline) {
    facts.push({ term: "Model", value: display ? `${display}${health.model && display !== health.model ? ` (${health.model})` : ""}` : `Picked per request${provider ? ` by ${provider}` : ""}` });
  }
  if (health.database) facts.push({ term: "Database", value: health.database === "postgresql" ? "PostgreSQL with pgvector" : "SQLite, a file on the API server" });
  if (health.storage) facts.push({ term: "Drawing files", value: health.storage === "local" ? "On the API server's disk" : cap(health.storage) });
  if (health.embeddings) {
    const e = health.embeddings;
    facts.push({
      term: "Knowledge search",
      value: e.provider === "hash" || e.fallback ? "Word matching (no embedding model loaded)" : `${e.model} embeddings${e.provider === "local" ? ", run on the API server" : ` from ${cap(e.provider)}`}`,
    });
  }

  if (offline) {
    return {
      label: "Offline mode",
      tone: "warn",
      meaning: "No model key is set. Lookup checks still run; checks that need judgement are recorded as not completed, and the Coordinator answers a fixed set of requests.",
      facts,
    };
  }
  return {
    label: display ?? "Auto model",
    tone: "ok",
    meaning: `Judged checks and the Coordinator use ${display ?? "a model picked for each request"}${provider ? ` through ${provider}` : ""}. Lookup checks do not need it.`,
    facts,
  };
}

// ---------------------------------------------------------------------------
// Agents
// ---------------------------------------------------------------------------

/**
 * Write the tooltip on an agent's avatar in the header.
 *
 * Args:
 *     shortName: The agent's short name, e.g. "Architecture".
 *     status: Its one-line status, e.g. "Checking 14 of 40", "Ready" or "9 open issues".
 *     working: True while it works on the current review.
 *     sheet: The sheet it is looking at right now, e.g. "A-501"; null when unknown.
 *
 * Returns:
 *     E.g. "Architecture is checking A-501" while it works on a known sheet,
 *     otherwise "Architecture: checking 14 of 40" or "Architecture: ready".
 */
export function agentTooltip(shortName: string, status: string, working: boolean, sheet: string | null): string {
  if (working && sheet) return `${shortName} is checking ${sheet}`;
  const line = status ? status.charAt(0).toLowerCase() + status.slice(1) : working ? "working" : "ready";
  return `${shortName}: ${line}`;
}
