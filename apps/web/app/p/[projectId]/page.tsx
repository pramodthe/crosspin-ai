import type { Metadata } from "next";
import { Workspace } from "./workspace";

export const metadata: Metadata = { title: "Workspace | Design Review Canvas" };

export default async function ProjectPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  return <Workspace projectId={projectId} />;
}
