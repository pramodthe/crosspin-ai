import { describe, expect, it } from "vitest";
import { KNOWLEDGE_TAB_LABEL, KNOWLEDGE_TABS, knowledgeAddress, parseKnowledgeTab } from "../../app/w/[workspaceId]/knowledge/tabs";
import { companyKnowledgeHref } from "../../components/company/sources-model";

describe("Company knowledge tabs", () => {
  it("has four tabs in order: Requirements, Past reviews, Search, Lessons", () => {
    expect(KNOWLEDGE_TABS).toEqual(["requirements", "past-reviews", "search", "lessons"]);
    expect(KNOWLEDGE_TABS.map((t) => KNOWLEDGE_TAB_LABEL[t])).toEqual(["Requirements", "Past reviews", "Search", "Lessons"]);
  });

  it("reads ?tab= into a tab", () => {
    for (const t of KNOWLEDGE_TABS) expect(parseKnowledgeTab(t)).toBe(t);
    expect(parseKnowledgeTab(null)).toBeNull();
    expect(parseKnowledgeTab("")).toBeNull();
    expect(parseKnowledgeTab("nonsense")).toBeNull();
  });

  it("sends part 1's links (graph, review, library) to Requirements", () => {
    expect(parseKnowledgeTab("graph")).toBe("requirements");
    expect(parseKnowledgeTab("review")).toBe("requirements");
    expect(parseKnowledgeTab("library")).toBe("requirements");
    expect(parseKnowledgeTab("past_reviews")).toBe("past-reviews");
  });

  it("writes the tab into the address, dropping the old entity and keeping the rest", () => {
    expect(knowledgeAddress("http://localhost:3000/w/w1/knowledge?tab=graph&entity=e1&project=p1", "requirements")).toBe("/w/w1/knowledge?tab=requirements&project=p1");
    expect(knowledgeAddress("/w/w1/knowledge", "past-reviews")).toBe("/w/w1/knowledge?tab=past-reviews");
    expect(knowledgeAddress("/w/w1/knowledge?tab=search&comment=c1", "lessons")).toBe("/w/w1/knowledge?tab=lessons&comment=c1");
  });

  it("links a project's Knowledge panel to a tab, keeping the project", () => {
    expect(companyKnowledgeHref("w1", "p1")).toBe("/w/w1/knowledge?tab=requirements&project=p1");
    expect(companyKnowledgeHref("w1", "p1", "past-reviews")).toBe("/w/w1/knowledge?tab=past-reviews&project=p1");
  });
});
