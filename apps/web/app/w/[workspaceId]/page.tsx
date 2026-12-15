import type { Metadata } from "next";
import { WorkspaceHome } from "./home";

export const metadata: Metadata = { title: "Home | Crosspin AI" };

export default async function WorkspacePage({ params }: { params: Promise<{ workspaceId: string }> }) {
  const { workspaceId } = await params;
  return <WorkspaceHome workspaceId={workspaceId} />;
}
