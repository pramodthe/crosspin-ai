/**
 * Start a review from anywhere in the workspace (the top bar's Run review
 * button, the checklist's Run checklist button, empty states).
 */
import { REVIEW_MESSAGE } from "@/components/agents/agent-utils";
import { useLayout } from "@/components/panels/layout-store";
import { useSession } from "@/lib/agui/session-store";

/**
 * Open the Review panel and ask the Coordinator to check the set.
 *
 * The reviewers included are the ones not left out in the session store.
 * Does nothing useful while a reply is still streaming: the chat queues it.
 */
export function startReview(): void {
  useLayout.getState().showRight("review");
  useSession.getState().sendChat?.(REVIEW_MESSAGE);
}
