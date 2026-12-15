import type { Metadata } from "next";
import { KnowledgePage } from "./knowledge";
import { parseKnowledgeTab } from "./tabs";

export const metadata: Metadata = { title: "Company knowledge | Design Review Canvas" };

type Param = string | string[] | undefined;
const one = (v: Param) => (typeof v === "string" && v ? v : null);

export default async function WorkspaceKnowledgePage({
  params,
  searchParams,
}: {
  params: Promise<{ workspaceId: string }>;
  searchParams: Promise<{ project?: Param; tab?: Param; comment?: Param }>;
}) {
  const { workspaceId } = await params;
  const { project, tab, comment } = await searchParams;
  return <KnowledgePage workspaceId={workspaceId} projectId={one(project)} initialTab={parseKnowledgeTab(one(tab))} initialComment={one(comment)} />;
}
