/**
 * Company knowledge inside one project: which company files its agents use,
 * grouped Requirements and Past reviews. Every company file applies to every
 * project unless the project switches it off (docs/company-knowledge.md,
 * the owner's decision). Pure functions for the switch, the
 * groups and the summary line.
 */
import type { CompanyDocumentGroup, ProjectCompanySource } from "../../lib/api/types";
import { splitByGroup } from "./library-model";

/** The address of the Company knowledge page at one tab, keeping the project's navigation. */
export function companyKnowledgeHref(workspaceId: string, projectId: string, tab: "requirements" | "past-reviews" = "requirements"): string {
  return `/w/${workspaceId}/knowledge?tab=${tab}&project=${projectId}`;
}

/**
 * Group a project's company-wide sources for the switches.
 *
 * Returns:
 *     `requirements` and `past_reviews`, each in the order given.
 */
export function groupSources<T extends ProjectCompanySource>(company: T[]): Record<CompanyDocumentGroup, T[]> {
  return splitByGroup(company);
}

/**
 * Split a project's sources into company-wide ones (with a switch) and its
 * own project-only uploads.
 *
 * Args:
 *     sources: `GET /projects/{id}/company-sources`.
 *     projectId: The project.
 *
 * Returns:
 *     `company`: documents with no project, newest first as given;
 *     `ownUploads`: documents uploaded to this project only.
 */
export function splitSources(sources: ProjectCompanySource[] | undefined | null, projectId: string): { company: ProjectCompanySource[]; ownUploads: ProjectCompanySource[] } {
  const company: ProjectCompanySource[] = [];
  const ownUploads: ProjectCompanySource[] = [];
  for (const s of sources ?? []) {
    if (!s.project_id) company.push(s);
    else if (s.project_id === projectId) ownUploads.push(s);
  }
  return { company, ownUploads };
}

/** How many company documents the project's agents use: those switched on and ready. */
export function sourcesInUse(company: Pick<ProjectCompanySource, "enabled" | "status">[]): number {
  return company.filter((s) => s.enabled && s.status === "ready").length;
}

/**
 * The summary line above the switches.
 *
 * Returns:
 *     E.g. "Company knowledge in use: 6 sources", with "(2 switched off)"
 *     when some are off, or a sentence saying the library is empty.
 */
export function sourcesSummary(company: Pick<ProjectCompanySource, "enabled" | "status">[]): string {
  if (!company.length) return "No company knowledge yet";
  const used = sourcesInUse(company);
  const off = company.filter((s) => !s.enabled).length;
  return `Company knowledge in use: ${used} ${used === 1 ? "source" : "sources"}${off ? ` (${off} switched off)` : ""}`;
}

/**
 * The sources after one switch, before the server answers (so the switch moves at once).
 *
 * Args:
 *     sources: The list as cached.
 *     documentId: The document switched.
 *     enabled: Its new state.
 *
 * Returns:
 *     A new list with that document's `enabled` changed; the same list when
 *     the document is not in it.
 */
export function withSourceEnabled<T extends Pick<ProjectCompanySource, "id" | "enabled">>(sources: T[], documentId: string, enabled: boolean): T[] {
  if (!sources.some((s) => s.id === documentId)) return sources;
  return sources.map((s) => (s.id === documentId ? { ...s, enabled } : s));
}
