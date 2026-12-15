"use client";
/**
 * The person's avatar at the right of every app bar, and the panel it opens
 * (docs/ui-redesign-v3.md section 2): who you are and how to change your
 * display name, the model the agents use right now (written for people, with
 * what it means for a review), and the colour theme. Everything that used to
 * crowd the bar lives here.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { API_BASE, api } from "@/lib/api/client";
import { qk, useWorkspace } from "@/lib/api/hooks";
import { useSession } from "@/lib/agui/session-store";
import { useSession as useAuthSession } from "@/lib/auth/session";
import { PersonAvatar } from "@/components/agents/AgentAvatar";
import { Icon } from "@/components/ui/icons";
import { useHealth, useTheme } from "@/components/ui/notices";
import { Popover } from "@/components/ui/overlays";
import { cn, SegmentedControl, Switch } from "@/components/ui/primitives";
import { describeModelStatus } from "./header-model";

const DOT = { ok: "bg-ok", warn: "bg-[#d97706]", danger: "bg-danger" } as const;

/** The model status as a dot and a few words, with what it means and the facts behind it. */
function ModelBlock() {
  const health = useHealth();
  const status = describeModelStatus(health.data, health.isError);
  if (!status) return <p className="px-4 py-3 text-[14px] text-muted">Checking the model…</p>;
  return (
    <div className="px-4 py-3.5">
      <p className="label-caps">Model</p>
      <p className="mt-1.5 flex items-center gap-2 text-[15px] font-semibold text-ink">
        <span aria-hidden className={cn("size-2 shrink-0 rounded-full", DOT[status.tone])} />
        {status.label}
      </p>
      <p className="mt-1 text-[14px] leading-snug text-muted">{status.meaning}</p>
      {status.facts.length ? (
        <details className="group mt-2">
          <summary className="inline-flex cursor-pointer list-none items-center gap-1 rounded-[6px] text-[13px] font-medium text-muted hover:text-ink [&::-webkit-details-marker]:hidden">
            <Icon.ChevronRight size={14} className="transition-transform group-open:rotate-90" />
            Database, files and search
          </summary>
          <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px] leading-snug">
            {status.facts.map((f) => (
              <div key={f.term} className="contents">
                <dt className="text-muted">{f.term}</dt>
                <dd className="text-ink [overflow-wrap:anywhere]">{f.value}</dd>
              </div>
            ))}
          </dl>
          <a href={`${API_BASE}/docs`} target="_blank" rel="noreferrer" className="mt-2 inline-flex items-center gap-1 text-[13px] font-medium text-accent hover:underline">
            API reference
            <Icon.External size={13} />
          </a>
        </details>
      ) : null}
    </div>
  );
}

/**
 * Whether scanned and flattened sheets may be read by the AI model, for the
 * workspace on screen. The owner gets a switch; a member sees the setting.
 * Nothing shows outside a workspace.
 */
function DrawingReadingBlock({ workspaceId }: { workspaceId: string }) {
  const workspace = useWorkspace(workspaceId);
  const { workspaces } = useAuthSession();
  const queryClient = useQueryClient();
  const change = useMutation({
    mutationFn: (on: boolean) => api.patchWorkspaceSettings(workspaceId, { vision_reading: on }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: qk.workspace(workspaceId) }),
  });
  const ws = workspace.data?.workspace;
  if (!ws) return null;
  const isOwner = workspaces.some((w) => w.id === workspaceId && w.role === "owner");
  const on = change.isPending ? (change.variables ?? ws.vision_reading) : ws.vision_reading;
  return (
    <div className="border-t border-rule px-4 py-3.5">
      <div className="flex items-center justify-between gap-3">
        <p className="text-[14px] font-medium text-ink">Read scanned sheets with AI</p>
        {isOwner ? (
          <Switch checked={on} onChange={(next) => change.mutate(next)} disabled={change.isPending} label="Read scanned sheets with AI" />
        ) : (
          <span className="text-[13px] text-muted">{on ? "On" : "Off"}</span>
        )}
      </div>
      <p className="mt-1 text-[13px] leading-snug text-muted">
        {on
          ? "When a sheet has no text layer, it is sent to the AI model in pieces to read its title block, gridlines, callouts and tables. What it reads is checked against the sheet; anything unconfirmed is marked."
          : "Sheets with no text layer are read on our server only. Check their title blocks by hand."}
        {isOwner ? null : " The workspace owner can change this."}
      </p>
      {change.isError ? <p className="mt-1 text-[13px] text-danger">Could not save. Try again.</p> : null}
    </div>
  );
}

/**
 * The avatar button and its panel.
 *
 * Args:
 *     onChangeName: Opens the display-name dialog the page owns.
 *     workspaceId: The workspace on screen, for its settings; null outside one.
 */
export function AccountMenu({ onChangeName, workspaceId = null }: { onChangeName: () => void; workspaceId?: string | null }) {
  const displayName = useSession((s) => s.displayName) || "Guest";
  const [theme, setTheme] = useTheme();
  const health = useHealth();
  const status = describeModelStatus(health.data, health.isError);

  return (
    <Popover
      align="end"
      label="Your settings"
      className="w-[min(340px,calc(100vw-16px))]"
      trigger={(props, open) => (
        <button
          {...props}
          type="button"
          aria-label={`You are ${displayName}. Settings and model status.`}
          className={cn("relative flex shrink-0 rounded-full ring-2 ring-transparent ring-offset-2 ring-offset-surface transition-shadow hover:ring-rule-strong", open && "ring-rule-strong")}
        >
          <PersonAvatar name={displayName} size={32} labelled={false} />
          {/* The model's state rides on the avatar as a small dot: green ready, amber offline, red unreachable. */}
          {status ? <span aria-hidden className={cn("absolute -right-0.5 -bottom-0.5 size-3 rounded-full ring-2 ring-surface", DOT[status.tone])} /> : null}
        </button>
      )}
    >
      {(close) => (
        <div>
          <div className="flex items-center gap-3 px-4 pt-4 pb-3">
            <PersonAvatar name={displayName} size={32} labelled={false} />
            <div className="min-w-0 flex-1">
              <p className="truncate text-[16px] font-semibold text-ink">{displayName}</p>
              <button
                type="button"
                data-autofocus
                onClick={() => {
                  close();
                  onChangeName();
                }}
                className="text-[14px] font-medium text-accent hover:underline"
              >
                Change display name
              </button>
            </div>
          </div>
          <div className="border-t border-rule">
            <ModelBlock />
          </div>
          {workspaceId ? <DrawingReadingBlock workspaceId={workspaceId} /> : null}
          <div className="flex items-center justify-between gap-3 border-t border-rule px-4 py-3">
            <span className="text-[14px] font-medium text-ink">Theme</span>
            <SegmentedControl
              label="Theme"
              size="sm"
              className="w-[168px]"
              value={theme ?? "light"}
              onChange={setTheme}
              options={[
                { value: "light", label: "Light" },
                { value: "dark", label: "Dark" },
              ]}
            />
          </div>
        </div>
      )}
    </Popover>
  );
}
