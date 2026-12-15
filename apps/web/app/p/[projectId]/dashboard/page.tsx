import type { Metadata } from "next";
import { ProjectDashboard } from "./dashboard";

export const metadata: Metadata = { title: "Dashboard | Design Review Canvas" };

export default async function ProjectDashboardPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  return <ProjectDashboard projectId={projectId} />;
}
