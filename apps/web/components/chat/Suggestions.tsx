"use client";
/**
 * Suggestion chips above the composer. On the demo project they are the
 * one-click steps of the demo scenario (R20.3), in order: most send a chat
 * message; "Upload practice QA checklist" and "Upload revision B" call the
 * demo endpoints, then hand over to the chat as a real upload would. Above
 * the composer the row is folded to the next step that has not been used
 * yet; unfolded, used steps carry a tick so the person sees where they are.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/lib/api/client";
import { qk, useLatestRun } from "@/lib/api/hooks";
import type { ProjectDetail } from "@/lib/api/types";
import { localId } from "@/lib/agui/chat-state";
import { useSession } from "@/lib/agui/session-store";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { CHECKLIST_REVIEW_MESSAGE, REVIEW_MESSAGE } from "@/components/agents/agent-utils";
import { errorMessage, runDocumentFlow } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { cn, Spinner } from "@/components/ui/primitives";

type Prompt = { label: string; send?: string; action?: "checklist" | "revisionB" };

const DEMO_PROMPTS: Prompt[] = [
  { label: REVIEW_MESSAGE, send: REVIEW_MESSAGE },
  { label: "Is W3 in the schedule?", send: "Is W3 in the schedule?" },
  { label: "Overlay A-101 on S-101", send: "Overlay A-101 on S-101" },
  { label: "Upload practice QA checklist", action: "checklist" },
  { label: "Upload revision B", action: "revisionB" },
  { label: "What does revision B affect?", send: "What does revision B affect?" },
];

const PROJECT_PROMPTS: Prompt[] = [
  { label: REVIEW_MESSAGE, send: REVIEW_MESSAGE },
  { label: "What changed in the latest revision?", send: "What changed in the latest revision?" },
];

export function Suggestions({ project, send, disabled, collapsible }: { project: ProjectDetail; send: (text: string) => void; disabled: boolean; collapsible: boolean }) {
  const queryClient = useQueryClient();
  const projectId = project.project.id;
  const [busy, setBusy] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const demo = project.project.is_demo;
  const prompts = demo ? DEMO_PROMPTS : PROJECT_PROMPTS;
  // A step counts as used from what it left behind, so both copies of the row (and a reload) agree.
  const sent = useSession((st) => st.chat.items);
  const reviewed = useLatestRun(projectId).data != null;
  const isUsed = (p: Prompt): boolean => {
    if (p.action === "checklist") return project.company_documents.length > 0;
    if (p.action === "revisionB") return project.sheets.some((sh) => sh.revisions.length > 1);
    return sent.some((x) => x.kind === "user" && x.text === p.send) || (p.send === REVIEW_MESSAGE && reviewed);
  };
  const used = prompts.filter(isUsed).map((p) => p.label);
  const note = (text: string, tone: "info" | "success" | "warning" = "info") => useSession.getState().chatDispatch({ type: "note", id: localId("note"), text, tone });

  const uploadChecklist = async () => {
    const r = await api.demoUploadChecklist(projectId);
    void queryClient.invalidateQueries({ queryKey: qk.ruleLists(projectId) });
    void queryClient.invalidateQueries({ queryKey: qk.agents(projectId) });
    void queryClient.invalidateQueries({ queryKey: qk.project(projectId) });
    useCanvasStore.getState().pushEvent({ kind: "company_document", detail: `Company document uploaded: ${r.company_document.file_name}` });
    const pending = r.rule_list.rules.filter((x) => !x.confirmed).length;
    if (pending === 0) {
      note(`Added ${r.company_document.file_name}: ${r.rule_list.rules.length} rules, already confirmed.`, "success");
      send(CHECKLIST_REVIEW_MESSAGE);
      return;
    }
    useSession.getState().chatDispatch({
      type: "item",
      item: { kind: "rules", id: `rules-${r.rule_list.id}-${Date.now()}`, ruleList: r.rule_list, discarded: r.discarded, fileName: r.company_document.file_name },
    });
  };

  const uploadRevisionB = async () => {
    const outcome = await runDocumentFlow({
      projectId,
      label: "Revision B (A-101, A-501)",
      queryClient,
      register: async (setStage) => {
        setStage("registering");
        return api.demoUploadRevisionB(projectId);
      },
    });
    // On success with a replaced revision, the flow has already posted "[event] Revision uploaded: ...".
    if (!outcome.ok) note(`Revision B upload: ${outcome.message}`, "warning");
    else if (!outcome.replaced.length) note(`Revision B uploaded: ${outcome.message}. No older revision was replaced.`, "warning");
  };

  const run = async (p: Prompt) => {
    if (p.send) {
      send(p.send);
      return;
    }
    setBusy(p.label);
    try {
      if (p.action === "checklist") await uploadChecklist();
      if (p.action === "revisionB") await uploadRevisionB();
    } catch (err) {
      note(`${p.label}: ${errorMessage(err)}`, "warning");
    } finally {
      setBusy(null);
    }
  };

  const chip = (p: Prompt) => {
    const done = used.includes(p.label) && busy !== p.label;
    return (
      <button
        key={p.label}
        type="button"
        disabled={(disabled && !!p.send) || busy !== null}
        onClick={() => void run(p)}
        className={cn(
          "inline-flex h-7 max-w-full min-w-0 items-center gap-1.5 rounded-full border px-2.5 text-meta whitespace-nowrap transition-colors duration-100 disabled:cursor-not-allowed disabled:opacity-50",
          done ? "border-rule bg-surface-2 text-muted hover:text-ink" : "border-rule bg-surface text-ink hover:border-accent/40 hover:bg-accent-soft active:bg-accent-soft",
        )}
      >
        {busy === p.label ? <Spinner className="size-3.5" /> : done ? <Icon.Check size={13} className="shrink-0 text-muted" strokeWidth={2.25} /> : p.action ? <Icon.Upload size={13} className="shrink-0 text-muted" /> : <Icon.Spark size={13} className="shrink-0 text-accent" />}
        <span className="truncate">{p.label}</span>
      </button>
    );
  };
  const chips = <div className="flex flex-wrap gap-1.5">{prompts.map(chip)}</div>;

  if (!collapsible) return chips;
  // Folded: one line with the next step of the demo. Unfolded: every step.
  const next = prompts.find((p) => !used.includes(p.label)) ?? null;
  return (
    <div className="mb-2">
      <div className="flex h-7 min-w-0 items-center gap-2">
        <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="-ml-1 inline-flex h-7 shrink-0 items-center gap-1 rounded-control px-1.5 text-meta font-medium text-muted transition-colors hover:bg-sunken hover:text-ink">
          <Icon.ChevronRight size={14} className={cn("transition-transform", open && "rotate-90")} />
          {demo ? "Demo steps" : "Suggestions"}
        </button>
        {!open && next ? chip(next) : null}
      </div>
      {open ? <div className="mt-2">{chips}</div> : null}
    </div>
  );
}
