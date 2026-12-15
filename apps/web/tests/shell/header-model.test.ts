import { describe, expect, it } from "vitest";
import { agentTooltip, describeModelStatus, headerTabs, knowledgeHref, modelDisplayName } from "../../components/shell/header-model";

describe("headerTabs", () => {
  const project = { id: "p1", name: "12 Example Street", isDemo: true };

  it("offers Canvas, Dashboard and Company knowledge inside a project", () => {
    expect(headerTabs("w1", project)).toEqual([
      { key: "canvas", label: "Canvas", href: "/p/p1" },
      { key: "dashboard", label: "Dashboard", href: "/p/p1/dashboard" },
      { key: "knowledge", label: "Company knowledge", href: "/w/w1/knowledge?project=p1" },
    ]);
  });

  it("sends Knowledge to the canvas panel for a project with no workspace", () => {
    expect(headerTabs(null, project).map((t) => t.href)).toEqual(["/p/p1", "/p/p1/dashboard", "/p/p1?panel=knowledge"]);
  });

  it("offers Home and Company knowledge on a workspace page", () => {
    expect(headerTabs("w1", null)).toEqual([
      { key: "home", label: "Home", href: "/w/w1" },
      { key: "knowledge", label: "Company knowledge", href: "/w/w1/knowledge" },
    ]);
  });

  it("has no tabs with neither a workspace nor a project", () => {
    expect(headerTabs(null, null)).toEqual([]);
  });

  it("builds the knowledge address the panels use", () => {
    expect(knowledgeHref("p1", undefined)).toBe("/p/p1?panel=knowledge");
  });
});

describe("modelDisplayName", () => {
  it.each([
    ["claude-haiku-5-5", "Claude Haiku 5.5"],
    ["claude-sonnet-4-5-20250929", "Claude Sonnet 4.5"],
    ["claude-opus-4", "Claude Opus 4"],
    ["accounts/fireworks/models/llama-v3p1-70b-instruct", "Llama v3.1 70B Instruct"],
    ["accounts/fireworks/models/kimi-k2-instruct", "Kimi K2 Instruct"],
    ["gpt-4o-mini", "GPT-4o mini"],
    ["deepseek-v3", "DeepSeek v3"],
  ])("writes %s as %s", (id, name) => {
    expect(modelDisplayName(id)).toBe(name);
  });

  it("returns null when the provider picks the model", () => {
    expect(modelDisplayName("auto")).toBeNull();
    expect(modelDisplayName("")).toBeNull();
    expect(modelDisplayName(undefined)).toBeNull();
  });
});

describe("describeModelStatus", () => {
  const base = {
    database: "postgresql" as const,
    storage: "local",
    embeddings: { provider: "local", model: "BAAI/bge-small-en-v1.5", fallback: false },
  };

  it("is null while the first answer loads", () => {
    expect(describeModelStatus(undefined, false)).toBeNull();
  });

  it("names the model for people, green, with the facts in order", () => {
    const s = describeModelStatus({ ...base, llm: "configured", provider: "anthropic", model: "claude-haiku-5-5" }, false)!;
    expect(s.label).toBe("Claude Haiku 5.5");
    expect(s.tone).toBe("ok");
    expect(s.meaning).toContain("Claude Haiku 5.5 through Anthropic");
    expect(s.facts.map((f) => f.term)).toEqual(["Model", "Database", "Drawing files", "Knowledge search"]);
    expect(s.facts[0].value).toBe("Claude Haiku 5.5 (claude-haiku-5-5)");
    expect(s.facts[1].value).toBe("PostgreSQL with pgvector");
    expect(s.facts[3].value).toBe("BAAI/bge-small-en-v1.5 embeddings, run on the API server");
  });

  it("says Offline mode in amber when no key is set, and leaves the model out", () => {
    const s = describeModelStatus({ ...base, llm: "offline", provider: "openai", model: "auto", database: "sqlite" }, false)!;
    expect(s.label).toBe("Offline mode");
    expect(s.tone).toBe("warn");
    expect(s.meaning).toMatch(/not completed/);
    expect(s.facts.map((f) => f.term)).toEqual(["Database", "Drawing files", "Knowledge search"]);
  });

  it("says when the provider picks the model", () => {
    const s = describeModelStatus({ llm: "configured", provider: "openai", model: "auto" }, false)!;
    expect(s.label).toBe("Auto model");
    expect(s.facts[0]).toEqual({ term: "Model", value: "Picked per request by an OpenAI-compatible endpoint" });
  });

  it("calls keyless word-hash vectors word matching", () => {
    const s = describeModelStatus({ llm: "offline", embeddings: { provider: "hash", model: "hash-384-v2", fallback: false } }, false)!;
    expect(s.facts).toEqual([{ term: "Knowledge search", value: "Word matching (no embedding model loaded)" }]);
  });

  it("is red when the API cannot be reached, whatever it said before", () => {
    const s = describeModelStatus({ ...base, llm: "configured", model: "claude-haiku-5-5" }, true)!;
    expect(s.label).toBe("API unreachable");
    expect(s.tone).toBe("danger");
    expect(s.facts).toEqual([]);
  });
});

describe("agentTooltip", () => {
  it("names the sheet while the agent works on it", () => {
    expect(agentTooltip("Architecture", "Checking 14 of 40", true, "A-501")).toBe("Architecture is checking A-501");
  });

  it("falls back to the status line", () => {
    expect(agentTooltip("Architecture", "Checking 14 of 40", true, null)).toBe("Architecture: checking 14 of 40");
    expect(agentTooltip("Company", "9 open issues", false, "A-101")).toBe("Company: 9 open issues");
    expect(agentTooltip("Coordinator", "", false, null)).toBe("Coordinator: ready");
  });
});
