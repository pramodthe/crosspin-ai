"use client";
/**
 * Who is on the job, in the header: the project's agents as overlapping
 * 28px avatars, with a soft live ring on whoever is working and a short
 * tooltip ("Architecture is checking A-501"). Selecting one opens its detail
 * sheet. Below 640px the avatars collapse to a count that opens a list.
 */
import { useMemo } from "react";
import { agentIdentity } from "@/lib/agents/identity";
import { useAgents, useFindings, useProject } from "@/lib/api/hooks";
import type { AgentOut } from "@/lib/api/types";
import { useSession } from "@/lib/agui/session-store";
import { useCanvasStore } from "@/lib/store/canvas-store";
import { AgentAvatar } from "@/components/agents/AgentAvatar";
import { openAgentSheet } from "@/components/agents/agent-sheet";
import { agentStatusLine, workingAgentIds } from "@/components/agents/agent-utils";
import { Popover, Tooltip } from "@/components/ui/overlays";
import { cn } from "@/components/ui/primitives";
import { agentTooltip } from "./header-model";

interface AgentLine {
  agent: AgentOut;
  working: boolean;
  included: boolean;
  tooltip: string;
  status: string;
}

/** Each agent with its live state and tooltip, in the API's order. */
function useAgentLines(projectId: string): AgentLine[] {
  const agents = useAgents(projectId);
  const findings = useFindings(projectId);
  const project = useProject(projectId);
  const chat = useSession((s) => s.chat);
  const excluded = useSession((s) => s.excludedAgentIds);
  const presence = useCanvasStore((s) => s.agentPresence);

  // Sheet revision id -> sheet number, to say which sheet an agent is looking at.
  const sheetOf = useMemo(() => {
    const map = new Map<string, string>();
    for (const sheet of project.data?.sheets ?? []) for (const rev of sheet.revisions) map.set(rev.id, sheet.sheet_number);
    return map;
  }, [project.data]);

  const working = workingAgentIds(chat);
  return (agents.data ?? []).map((agent) => {
    const included = !excluded.includes(agent.id);
    const isWorking = working.includes(agent.id);
    const status = agentStatusLine(agent, { included, chat, findings: findings.data });
    const here = presence.find((p) => p.agentId === agent.id && p.status !== "done");
    const sheet = isWorking && here ? (sheetOf.get(here.sheetRevisionId) ?? null) : null;
    const short = agentIdentity(agent.id, { name: agent.name }).shortName;
    return { agent, working: isWorking, included, status, tooltip: agentTooltip(short, status, isWorking, sheet) };
  });
}

export function HeaderAgents({ projectId }: { projectId: string }) {
  const lines = useAgentLines(projectId);
  if (!lines.length) return null;
  const anyWorking = lines.some((l) => l.working);

  return (
    <>
      {/* 640px and up: the overlapping avatars */}
      <ul aria-label="Agents" className="hidden items-center sm:flex">
        {lines.map((l, i) => (
          <li key={l.agent.id} className={cn("relative flex rounded-full ring-2 ring-surface", i > 0 && "-ml-1.5")} style={{ zIndex: lines.length - i }}>
            <Tooltip label={l.tooltip}>
              <button
                type="button"
                aria-label={`${l.agent.name}: ${l.status.toLowerCase()}. Open its details.`}
                onClick={() => openAgentSheet(l.agent.id, projectId)}
                className="flex rounded-full transition-transform duration-100 hover:-translate-y-px"
              >
                <AgentAvatar id={l.agent.id} name={l.agent.name} colour={l.agent.colour} size={28} live={l.working} muted={!l.included} labelled={false} />
              </button>
            </Tooltip>
          </li>
        ))}
      </ul>

      {/* Below 640px: a count that opens the list */}
      <Popover
        align="end"
        label="Agents"
        className="w-[280px] p-1"
        trigger={(props) => (
          <button
            {...props}
            type="button"
            aria-label={`${lines.length} agents${anyWorking ? ", working" : ""}. Show them.`}
            className="relative flex h-8 items-center gap-1.5 rounded-full border border-rule pr-2.5 pl-2 text-compact font-semibold tabular-nums transition-colors hover:bg-surface-2 sm:hidden"
          >
            <span aria-hidden className="flex">
              {lines.map((l, i) => (
                <span key={l.agent.id} className={cn("size-2.5 rounded-full ring-[1.5px] ring-surface", i > 0 && "-ml-1", l.working && "drc-pulse")} style={{ background: l.included ? l.agent.colour : "var(--rule-strong)" }} />
              ))}
            </span>
            {lines.length}
          </button>
        )}
      >
        {(close) => (
          <ul>
            {lines.map((l) => (
              <li key={l.agent.id}>
                <button
                  type="button"
                  onClick={() => {
                    close();
                    openAgentSheet(l.agent.id, projectId);
                  }}
                  className="flex min-h-11 w-full items-center gap-2.5 rounded-[6px] px-2 py-1.5 text-left transition-colors hover:bg-sunken"
                >
                  <AgentAvatar id={l.agent.id} name={l.agent.name} colour={l.agent.colour} size={28} live={l.working} muted={!l.included} labelled={false} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-secondary leading-5 font-medium text-ink">{l.agent.name}</span>
                    <span className="block truncate text-meta leading-4 text-muted">{l.status}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Popover>
    </>
  );
}
