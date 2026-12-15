/**
 * Who an agent is on screen: its name, colour and glyph. Used by the avatar
 * component, the chat, the issue cards and the canvas (cursors and markup
 * badges), so an agent looks the same everywhere it acts.
 *
 * Colours come from the API (`AgentOut.colour`, `FindingOut.colour`, event
 * payloads); the values here are fallbacks for before the agent list loads.
 */

export interface AgentGlyph {
  /** SVG path data in a 16 x 16 box. */
  d: string;
  /** True to fill the path; false to stroke it (1.5 px, round joins). */
  filled: boolean;
}

export interface AgentIdentity {
  id: string;
  name: string;
  /** One or two words for tight places, e.g. "Architecture". */
  shortName: string;
  colour: string;
  glyph: AgentGlyph;
}

export const PEOPLE_COLOUR = "#f59e0b";

const KNOWN: Record<string, AgentIdentity> = {
  coordinator: {
    id: "coordinator",
    name: "Coordinator",
    shortName: "Coordinator",
    colour: "#7c3aed",
    // A four-point spark: the one you talk to.
    glyph: { d: "M8 1.5l1.7 4.8 4.8 1.7-4.8 1.7L8 14.5l-1.7-4.8L1.5 8l4.8-1.7z", filled: true },
  },
  architecture: {
    id: "architecture",
    name: "Architecture agent",
    shortName: "Architecture",
    colour: "#0891b2",
    // An L-shaped room outline, as on a floor plan.
    glyph: { d: "M3 13V3h10v4.5H8.5V13z", filled: false },
  },
  "company-assistant": {
    id: "company-assistant",
    name: "Company assistant",
    shortName: "Company",
    colour: "#16a34a",
    // A checklist page with a tick.
    glyph: { d: "M4 2.5h8v11H4z M6 8.2l1.5 1.5L10.2 6.6", filled: false },
  },
  "cross-discipline": {
    id: "cross-discipline",
    name: "Cross-discipline check",
    shortName: "Cross-discipline",
    colour: "#db2777",
    // Two sheets overlaid.
    glyph: { d: "M2.5 2.5h7.5v7.5H2.5z M6 6h7.5v7.5H6z", filled: false },
  },
};

const FALLBACK_GLYPH: AgentGlyph = { d: "M8 3a5 5 0 1 0 0 10A5 5 0 0 0 8 3z", filled: false };

/**
 * Return how an agent is shown.
 *
 * Args:
 *     id: The agent id, e.g. "architecture".
 *     known: Name and colour from the API when you have them; they win over the fallbacks.
 *
 * Returns:
 *     The identity. An unknown id gets its own name (or the id) and a neutral ring glyph.
 */
export function agentIdentity(id: string, known?: { name?: string | null; colour?: string | null }): AgentIdentity {
  const base = KNOWN[id];
  const name = known?.name || base?.name || id;
  return {
    id,
    name,
    shortName: base?.shortName ?? name,
    colour: known?.colour || base?.colour || "#64748b",
    glyph: base?.glyph ?? FALLBACK_GLYPH,
  };
}

/** Return up to two initials for a person's display name, e.g. "Sam Drafter" -> "SD". */
export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}
