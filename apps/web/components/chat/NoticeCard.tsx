"use client";
/**
 * Notice review card (R18.3 to R18.6): the notice the Cross-discipline check
 * drafted for the affected consultant, editable. Approving saves the text
 * and the status; then the person copies it or opens it in their own email
 * program. The app never sends it (R18.5): there is no send action anywhere.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/lib/api/client";
import { qk } from "@/lib/api/hooks";
import type { NoticeOut } from "@/lib/api/types";
import { useSession } from "@/lib/agui/session-store";
import { AgentAvatar } from "@/components/agents/AgentAvatar";
import { errorMessage } from "@/components/panels/upload-flow";
import { Icon } from "@/components/ui/icons";
import { Button, buttonClass, Chip, ErrorText, Input, Label, Textarea } from "@/components/ui/primitives";

const DISCIPLINE_TO: Record<NoticeOut["to_discipline"], string> = { architectural: "the architect", structural: "the structural engineer" };
const NOTICE_AUTHOR = "cross-discipline";

/** Copy text to the clipboard; falls back to a hidden textarea where the API is blocked. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const el = document.createElement("textarea");
      el.value = text;
      el.setAttribute("readonly", "");
      el.style.position = "fixed";
      el.style.opacity = "0";
      document.body.appendChild(el);
      el.select();
      const ok = document.execCommand("copy");
      el.remove();
      return ok;
    } catch {
      return false;
    }
  }
}

/** Build a mailto: link with the subject and body filled in and no recipient. */
export function mailtoHref(subject: string, body: string): string {
  return `mailto:?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}

export function NoticeCard({ notice, projectId, authorName, authorColour }: { notice: NoticeOut; projectId: string; authorName?: string; authorColour?: string }) {
  const queryClient = useQueryClient();
  const [subject, setSubject] = useState(notice.subject);
  const [body, setBody] = useState(notice.body);
  const [copied, setCopied] = useState<"ok" | "failed" | null>(null);

  const patch = useMutation({
    mutationFn: (status: "approved" | "discarded") => api.patchNotice(notice.id, status === "approved" ? { subject, body, status } : { status }),
    onSuccess: (n) => {
      useSession.getState().chatDispatch({ type: "noticeUpdated", notice: n });
      void queryClient.invalidateQueries({ queryKey: qk.notices(projectId) });
      void queryClient.invalidateQueries({ queryKey: qk.findings(projectId) });
    },
  });

  const status = notice.status;
  const edited = subject !== notice.subject || body !== notice.body;
  const n = notice.finding_ids.length;

  return (
    <section aria-label={`Notice to ${DISCIPLINE_TO[notice.to_discipline]}`} className="ai-border overflow-hidden rounded-card shadow-none">
      <header className="flex items-center gap-3 px-5 pt-4 pb-3">
        <AgentAvatar id={NOTICE_AUTHOR} name={authorName} colour={authorColour} size={32} labelled={false} />
        <div className="min-w-0 flex-1">
          <p className="truncate text-[16px] leading-6 font-semibold text-ink">{authorName ?? "Cross-discipline check"}</p>
          <p className="text-[14px] leading-5 text-muted">Drafted a notice to {DISCIPLINE_TO[notice.to_discipline]}</p>
        </div>
        <Chip tone={status === "approved" ? "ok" : status === "discarded" ? "neutral" : "warn"}>{status === "approved" ? "Approved" : status === "discarded" ? "Discarded" : "Draft"}</Chip>
      </header>

      <div className="space-y-3 border-t border-rule px-5 py-4">
        {status === "draft" ? (
          <>
            <div>
              <Label htmlFor={`notice-subject-${notice.id}`}>Subject</Label>
              <Input id={`notice-subject-${notice.id}`} value={subject} onChange={(e) => setSubject(e.target.value)} />
            </div>
            <div>
              <Label htmlFor={`notice-body-${notice.id}`}>Message</Label>
              <Textarea id={`notice-body-${notice.id}`} rows={9} value={body} onChange={(e) => setBody(e.target.value)} className="scroll-thin text-[15px] leading-relaxed" />
            </div>
          </>
        ) : (
          <div className={status === "discarded" ? "opacity-60" : undefined}>
            <p className="text-[16px] font-semibold [overflow-wrap:anywhere]">{notice.subject}</p>
            <p className="scroll-thin mt-1.5 max-h-48 overflow-y-auto text-[15px] leading-relaxed whitespace-pre-wrap text-muted">{notice.body}</p>
          </div>
        )}
        <p className="text-[14px] leading-snug text-muted">
          Covers {n} {n === 1 ? "issue" : "issues"}. This app never sends messages; you send it yourself.
        </p>
        <ErrorText>{patch.error ? errorMessage(patch.error) : null}</ErrorText>
      </div>

      <footer className="flex min-h-14 flex-wrap items-center gap-2 border-t border-rule px-5 py-3">
        {status === "draft" ? (
          <>
            <Button size="sm" variant="primary" busy={patch.isPending && patch.variables === "approved"} onClick={() => patch.mutate("approved")}>
              {edited ? "Save and approve" : "Approve"}
            </Button>
            <Button size="sm" variant="ghost" busy={patch.isPending && patch.variables === "discarded"} onClick={() => patch.mutate("discarded")}>
              Discard
            </Button>
          </>
        ) : status === "approved" ? (
          <>
            <Button
              size="sm"
              variant="primary"
              onClick={async () => {
                const ok = await copyText(`Subject: ${notice.subject}\n\n${notice.body}`);
                setCopied(ok ? "ok" : "failed");
              }}
            >
              <Icon.Copy size={16} />
              Copy notice
            </Button>
            <a href={mailtoHref(notice.subject, notice.body)} className={buttonClass("secondary", "sm")}>
              <Icon.Mail size={16} />
              Open in email
            </a>
            {copied === "ok" ? <span className="text-[14px] text-ok">Copied</span> : null}
            {copied === "failed" ? <span className="text-[14px] text-danger">Copy failed. Select the text and copy it.</span> : null}
          </>
        ) : (
          <span className="text-[14px] text-muted">Discarded. The related issues record this.</span>
        )}
      </footer>
    </section>
  );
}
