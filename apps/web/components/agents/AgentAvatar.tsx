/**
 * Avatars: how an agent or a person shows wherever they act (top bar, chat,
 * issue cards, lists). An agent is a circle in its identity colour with its
 * white glyph; a person is a circle in the people colour with initials.
 * The canvas draws the same glyphs in Konva from `agentIdentity(id).glyph`.
 */
import type { CSSProperties, ReactNode } from "react";
import { agentIdentity, initials, PEOPLE_COLOUR } from "@/lib/agents/identity";
import type { FindingOut } from "@/lib/api/types";
import { cn } from "@/components/ui/cn";

export type AvatarSize = 16 | 20 | 24 | 28 | 32;

const BOX: Record<AvatarSize, string> = { 16: "size-4", 20: "size-5", 24: "size-6", 28: "size-7", 32: "size-8" };
const INITIALS: Record<AvatarSize, string> = { 16: "text-[8px]", 20: "text-[9px]", 24: "text-[10px]", 28: "text-[11px]", 32: "text-compact" };

function Ring({ colour }: { colour: string }) {
  // The live ring: a thin band in the agent's colour, a hair outside the avatar, pulsing while it works.
  return <span aria-hidden className="drc-pulse pointer-events-none absolute -inset-[3px] rounded-full border-[1.5px]" style={{ borderColor: colour }} />;
}

export interface AgentAvatarProps {
  /** The agent id, e.g. "architecture". */
  id: string;
  /** Name and colour from the API when known; they win over the built-in fallbacks. */
  name?: string | null;
  colour?: string | null;
  size?: AvatarSize;
  /** Show the live ring: the agent is working right now. */
  live?: boolean;
  /** Draw it greyed out: the agent is not included. */
  muted?: boolean;
  className?: string;
  /** Set false when the name is written next to the avatar, so screen readers do not hear it twice. */
  labelled?: boolean;
}

/** An agent's avatar: its colour and glyph in a circle. */
export function AgentAvatar({ id, name, colour, size = 24, live = false, muted = false, className, labelled = true }: AgentAvatarProps) {
  const who = agentIdentity(id, { name, colour });
  const glyph = Math.round(size * 0.58);
  const style: CSSProperties = { background: muted ? "var(--rule-strong)" : who.colour };
  return (
    <span
      role={labelled ? "img" : undefined}
      aria-label={labelled ? `${who.name}${live ? ", working" : ""}` : undefined}
      aria-hidden={labelled ? undefined : true}
      className={cn("relative inline-flex shrink-0 items-center justify-center rounded-full text-white", BOX[size], className)}
      style={style}
    >
      <svg width={glyph} height={glyph} viewBox="0 0 16 16" aria-hidden="true" focusable="false" fill={who.glyph.filled ? "currentColor" : "none"} stroke={who.glyph.filled ? "none" : "currentColor"} strokeWidth={size <= 20 ? 1.9 : 1.6} strokeLinejoin="round" strokeLinecap="round">
        <path d={who.glyph.d} />
      </svg>
      {live ? <Ring colour={who.colour} /> : null}
    </span>
  );
}

/** A person's avatar: initials on the people colour. */
export function PersonAvatar({ name, size = 24, className, labelled = true }: { name: string; size?: AvatarSize; className?: string; labelled?: boolean }) {
  return (
    <span
      role={labelled ? "img" : undefined}
      aria-label={labelled ? name : undefined}
      aria-hidden={labelled ? undefined : true}
      className={cn("inline-flex shrink-0 items-center justify-center rounded-full font-semibold tracking-tight text-[#3d2600]", BOX[size], INITIALS[size], className)}
      style={{ background: PEOPLE_COLOUR }}
    >
      {initials(name)}
    </span>
  );
}

/** The avatar of whoever raised an issue: an agent or a person. */
export function AuthorAvatar({ finding, size = 24, className, labelled = false }: { finding: Pick<FindingOut, "author_kind" | "author_id" | "author_name" | "colour">; size?: AvatarSize; className?: string; labelled?: boolean }) {
  return finding.author_kind === "agent" ? (
    <AgentAvatar id={finding.author_id} name={finding.author_name} colour={finding.colour} size={size} className={className} labelled={labelled} />
  ) : (
    <PersonAvatar name={finding.author_name} size={size} className={className} labelled={labelled} />
  );
}

/** Avatars overlapped in a row, as in a shared file's header. Each child should be an avatar. */
export function AvatarStack({ children, className }: { children: ReactNode[]; className?: string }) {
  return (
    <span className={cn("flex items-center", className)}>
      {children.map((child, i) => (
        <span key={i} className={cn("relative rounded-full ring-2 ring-surface", i > 0 && "-ml-1.5")} style={{ zIndex: children.length - i }}>
          {child}
        </span>
      ))}
    </span>
  );
}
