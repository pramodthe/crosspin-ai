"use client";
/**
 * The agent detail sheet (docs/contract-v2.md section 3): what an agent is
 * for, when it runs, what it reviews, its rule lists, its limits and every
 * tool it may use, with the tool's own description. It answers "how does
 * this agent know what it can use, and when?" from the same configuration
 * the server enforces.
 *
 * Mount it once per screen; any avatar opens it through `openAgentSheet`.
 */
import { useState, type ReactNode } from "react";
import { useAgentDetail } from "@/lib/api/hooks";
import type { AgentDetail } from "@/lib/api/types";
import { agentIdentity } from "@/lib/agents/identity";
import { ErrorPanel, Skeleton } from "@/components/dashboard/parts";
import { Icon } from "@/components/ui/icons";
import { Chip, cn } from "@/components/ui/primitives";
import { SideSheet } from "@/components/ui/side-sheet";
import { AgentAvatar } from "./AgentAvatar";
import { limitLines, scopeLine, toolGroups, toolTitle, TOOLS_REFUSED_LINE, triggerLines } from "./agent-detail";
import { useAgentSheet } from "./agent-sheet";

function Section({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="border-t border-rule px-6 py-5 first:border-t-0">
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="label-caps">{title}</h3>
        {aside ? <span className="shrink-0 text-[12px] text-faint tabular-nums">{aside}</span> : null}
      </div>
      <div className="mt-2">{children}</div>
    </section>
  );
}

function Lines({ lines, icon }: { lines: string[]; icon: ReactNode }) {
  return (
    <ul className="space-y-1.5">
      {lines.map((line) => (
        <li key={line} className="flex gap-2.5 text-[15px] leading-[22px] text-ink">
          <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center text-faint">{icon}</span>
          <span className="min-w-0">{line}</span>
        </li>
      ))}
    </ul>
  );
}

function Detail({ agent }: { agent: AgentDetail }) {
  const [showInstructions, setShowInstructions] = useState(false);
  const triggers = triggerLines(agent.triggers);
  const limits = limitLines(agent.limits);
  const groups = toolGroups(agent.tools);
  const ruleTotal = agent.rule_lists.reduce((n, l) => n + l.rule_count, 0);

  return (
    <div>
      <Section title="Role">
        <p className="text-[15px] leading-relaxed text-ink">{agent.role}</p>
      </Section>

      <Section title="When it runs">{triggers.length ? <Lines lines={triggers} icon={<Icon.Clock size={14} />} /> : <p className="text-[14px] text-muted">It has no trigger, so it never starts on its own.</p>}</Section>

      <Section title="What it reviews">
        <p className="text-[15px] leading-relaxed text-ink">{scopeLine(agent)}</p>
      </Section>

      <Section title="Rules" aside={agent.rule_lists.length ? `${ruleTotal} ${ruleTotal === 1 ? "rule" : "rules"}` : undefined}>
        {agent.rule_lists.length ? (
          <ul>
            {agent.rule_lists.map((l) => (
              <li key={l.key} className="flex min-h-8 items-center gap-2.5 border-b border-rule text-[14px] last:border-b-0">
                <Icon.Checklist size={14} className="shrink-0 text-faint" />
                <span className="min-w-0 flex-1 truncate text-ink" title={l.name}>
                  {l.name}
                </span>
                <span className="shrink-0 text-[13px] text-muted tabular-nums">
                  {l.rule_count} {l.rule_count === 1 ? "rule" : "rules"}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[15px] leading-relaxed text-muted">{agent.kind === "chat" ? "It checks no rules. The reviewers do." : "No rules yet. Add a checklist or a rule under Knowledge and it appears here."}</p>
        )}
      </Section>

      {limits.length ? (
        <Section title="Limits">
          <Lines lines={limits} icon={<Icon.Minus size={14} />} />
        </Section>
      ) : null}

      <Section title="Tools it may use" aside={agent.tools.length ? `${agent.tools.length} ${agent.tools.length === 1 ? "tool" : "tools"}` : undefined}>
        {groups.length ? (
          <div className="space-y-4">
            {groups.map((g) => (
              <div key={g.kind}>
                <p className="flex items-center gap-2 text-[14px] font-semibold text-ink">
                  <span className="flex size-5 items-center justify-center rounded-[6px] bg-sunken text-muted">{g.kind === "server" ? <Icon.Search size={12} /> : <Icon.Canvas size={12} />}</span>
                  {g.title}
                </p>
                <p className="mt-0.5 pl-7 text-[12px] leading-snug text-muted">{g.note}</p>
                <ul className="mt-1.5 pl-7">
                  {g.tools.map((t) => (
                    <li key={t.name} className="border-b border-rule py-2 last:border-b-0">
                      <p className="flex flex-wrap items-baseline gap-x-2 text-[14px] leading-5 font-medium text-ink">
                        {toolTitle(t.name)}
                        <span className="text-[12px] font-normal text-faint [overflow-wrap:anywhere]">{t.name}</span>
                      </p>
                      <p className="mt-0.5 text-[14px] leading-snug text-muted">{t.description || "No description was given for this tool."}</p>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-[15px] leading-relaxed text-muted">It has no tools. It works only from the rules above and the elements read from the sheets.</p>
        )}
        <p className="mt-3 flex gap-2 rounded-control bg-surface-2 px-3 py-2.5 text-[13px] leading-snug text-ink">
          <Icon.Info size={14} className="mt-px shrink-0 text-muted" />
          {TOOLS_REFUSED_LINE}
        </p>
      </Section>

      {agent.instructions ? (
        <Section title="Instructions">
          <button type="button" aria-expanded={showInstructions} onClick={() => setShowInstructions((v) => !v)} className="-ml-1 inline-flex h-7 items-center gap-1 rounded-control px-1 text-[13px] font-medium text-ink transition-colors hover:bg-surface-2">
            <Icon.ChevronRight size={12} className={cn("text-muted transition-transform", showInstructions && "rotate-90")} />
            {showInstructions ? "Hide what it is told" : "Read what it is told"}
          </button>
          {showInstructions ? <p className="mt-2 rounded-control bg-surface-2 px-3 py-2.5 text-[13px] leading-relaxed whitespace-pre-wrap text-muted">{agent.instructions.trim()}</p> : null}
        </Section>
      ) : null}
    </div>
  );
}

function DetailSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the agent's details" className="px-5 py-4">
      {[64, 48, 28, 72].map((h, i) => (
        <div key={i} className="mb-6">
          <Skeleton className="h-3 w-24" />
          <div aria-hidden style={{ height: h }} className="drc-pulse mt-2.5 rounded-[6px] bg-sunken" />
        </div>
      ))}
    </div>
  );
}

export function AgentDetailSheet() {
  const agentId = useAgentSheet((s) => s.agentId);
  const projectId = useAgentSheet((s) => s.projectId);
  const close = useAgentSheet((s) => s.close);
  const detail = useAgentDetail(agentId, projectId);
  const who = agentIdentity(agentId ?? "", detail.data);

  return (
    <SideSheet
      open={!!agentId}
      title={who.name}
      onClose={close}
      header={
        <div className="flex items-center gap-3">
          <AgentAvatar id={who.id} name={who.name} colour={who.colour} size={32} labelled={false} />
          <div className="min-w-0">
            <h2 className="truncate text-[18px] leading-6 font-semibold text-ink">{who.name}</h2>
            <p className="flex items-center gap-1.5 text-[12px] leading-4 text-muted">
              {detail.data ? <Chip className="h-5 px-1.5 text-[12px]">{detail.data.kind === "chat" ? "Chat agent" : "Reviewer"}</Chip> : null}
              What it does and what it may use
            </p>
          </div>
        </div>
      }
    >
      {detail.isPending ? (
        <DetailSkeleton />
      ) : detail.isError ? (
        <div className="p-5">
          <ErrorPanel what="This agent's details" error={detail.error} onRetry={() => detail.refetch()} />
        </div>
      ) : (
        <Detail agent={detail.data} />
      )}
    </SideSheet>
  );
}
