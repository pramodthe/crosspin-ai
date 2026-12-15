/**
 * Workspace pages need a session: without one they send the person to
 * `/login?next=<this page>` (docs/ui-redesign-v3.md section 4).
 */
import type { ReactNode } from "react";
import { RequireSession } from "@/components/marketing/RequireSession";

export default function WorkspaceLayout({ children }: { children: ReactNode }) {
  return <RequireSession>{children}</RequireSession>;
}
