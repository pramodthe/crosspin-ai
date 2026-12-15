/** The tabs of the Company knowledge page, in order; the page keeps the open one in `?tab=`. */
export type KnowledgeTab = "requirements" | "past-reviews" | "search" | "lessons";
export const KNOWLEDGE_TABS: KnowledgeTab[] = ["requirements", "past-reviews", "search", "lessons"];

/** Each tab's name as the tab bar shows it. */
export const KNOWLEDGE_TAB_LABEL: Record<KnowledgeTab, string> = {
  requirements: "Requirements",
  "past-reviews": "Past reviews",
  search: "Search",
  lessons: "Lessons",
};

/**
 * Tabs of earlier versions of the page, and where their links land now.
 * Part 1's Library held what are now requirements; its Graph and To review
 * tabs are gone, so their links open Requirements too.
 */
const RETIRED_TABS: Record<string, KnowledgeTab> = {
  library: "requirements",
  graph: "requirements",
  review: "requirements",
  past_reviews: "past-reviews",
  "past-review": "past-reviews",
};

/**
 * Read `?tab=` into a tab.
 *
 * Args:
 *     value: The address's `tab`, e.g. "past-reviews"; an old link may say "graph".
 *
 * Returns:
 *     The tab; Requirements for a retired one (library, graph, review); null
 *     for a missing or unknown value.
 */
export function parseKnowledgeTab(value: string | null | undefined): KnowledgeTab | null {
  if (!value) return null;
  if ((KNOWLEDGE_TABS as string[]).includes(value)) return value as KnowledgeTab;
  return RETIRED_TABS[value] ?? null;
}

/**
 * The address of the page with a tab open, keeping everything else in it.
 *
 * Args:
 *     current: The page's address now, e.g. "/w/w1/knowledge?tab=graph&entity=e1&project=p1".
 *     tab: The tab to open.
 *
 * Returns:
 *     The path and query, e.g. "/w/w1/knowledge?tab=requirements&project=p1".
 *     Part 1's `entity` (an entity of the removed graph) is dropped.
 */
export function knowledgeAddress(current: string, tab: KnowledgeTab): string {
  const url = new URL(current, "http://local");
  url.searchParams.set("tab", tab);
  url.searchParams.delete("entity");
  return `${url.pathname}?${url.searchParams}`;
}
