/**
 * Play back where each agent is working, one stop at a time.
 *
 * Presence events can arrive in a burst (an offline review finishes in under
 * a second), which would make a cursor jump straight to its last target. So
 * each agent's stops are queued and replayed: glide to a stop, rest on it,
 * then move to the next. When many stops are waiting the replay speeds up,
 * and a finished agent stays parked for a few seconds before it fades.
 *
 * This module only keeps time. It knows nothing about the screen: every call
 * takes the current time in milliseconds, so it is tested without a browser
 * in `tests/canvas/presence-playback.test.ts`.
 */
import type { AgentPresence, BBox } from "@/lib/api/types";

/** One place an agent pointed at. */
export interface PresenceStop {
  sheetRevisionId: string;
  /** The box it points at, in that sheet's page points; null for "the sheet as a whole". */
  bboxPt: BBox | null;
  /** What it was doing there, e.g. "Found: D4 has no schedule row". */
  status: string;
}

/** What to draw for one agent at one moment. */
export interface CursorFrame {
  agentId: string;
  agentName: string;
  colour: string;
  /** The status to show: the current stop's, or "Done" once the agent has finished and parked. */
  status: string;
  /** Where the glide started; null when the cursor has just appeared and should not glide. */
  from: PresenceStop | null;
  /** Where the cursor is going, or resting. */
  to: PresenceStop;
  /** Eased share of the glide covered, 0 to 1. Stays 1 while resting. */
  progress: number;
  /** 1 while working or parked, falling to 0 during the final fade. */
  opacity: number;
  /** True once the agent has finished and reached its last stop. */
  parked: boolean;
  /** Stops still waiting behind the current one. */
  queued: number;
}

/** A stop the cursor has not arrived at yet: still waiting in the queue, or being glided to. */
export interface UnreachedStop {
  agentId: string;
  stop: PresenceStop;
  /** How long ago the event arrived, in ms. */
  waitedMs: number;
}

/**
 * Name "this agent pointing at this box" as one string, to match a stop with the issue it announced.
 *
 * Args:
 *     agentId: The agent, e.g. "architecture".
 *     sheetRevisionId: The sheet the box is on.
 *     bboxPt: The box in that sheet's page points; null gives a key no issue matches.
 *
 * Returns:
 *     A key that is equal for equal inputs, e.g. "architecture|s1|100,100,120,110".
 */
export function presenceKey(agentId: string, sheetRevisionId: string, bboxPt: BBox | null): string {
  return `${agentId}|${sheetRevisionId}|${bboxPt ? bboxPt.join(",") : "-"}`;
}

export interface PlaybackOptions {
  /** Time to glide to a stop, in ms. */
  glideMs: number;
  /** Time to rest on a stop before leaving for the next, in ms. */
  dwellMs: number;
  /** More stops than this waiting makes the replay faster in proportion. */
  fastAfter: number;
  /** The fastest a glide gets when catching up, in ms. */
  minGlideMs: number;
  /** The shortest rest when catching up, in ms. */
  minDwellMs: number;
  /** How long a finished agent stays parked before it fades, in ms. */
  fadeAfterMs: number;
  /** How long the fade takes, in ms. */
  fadeMs: number;
}

export const DEFAULT_PLAYBACK: PlaybackOptions = {
  glideMs: 350,
  dwellMs: 250,
  fastAfter: 12,
  minGlideMs: 90,
  minDwellMs: 30,
  fadeAfterMs: 4000,
  fadeMs: 400,
};

interface Track {
  agentId: string;
  agentName: string;
  colour: string;
  queue: { stop: PresenceStop; at: number }[];
  from: PresenceStop | null;
  to: PresenceStop | null;
  /** When the event for `to` arrived. */
  toAt: number;
  startAt: number;
  glideMs: number;
  endAt: number;
  /** When "done" arrived; null while the agent is still working. */
  finishedAt: number | null;
}

/** Ease in and out: leave a stop gently and land on the next gently. Input and output are 0 to 1. */
export function easeInOutCubic(t: number): number {
  const c = Math.min(1, Math.max(0, t));
  return c < 0.5 ? 4 * c ** 3 : 1 - (-2 * c + 2) ** 3 / 2;
}

export class PresencePlayback {
  private readonly options: PlaybackOptions;
  private readonly tracks = new Map<string, Track>();

  /**
   * Create an empty playback.
   *
   * Args:
   *     options: Timings to change, e.g. `{ glideMs: 0 }` for people who asked for reduced motion.
   */
  constructor(options: Partial<PlaybackOptions> = {}) {
    this.options = { ...DEFAULT_PLAYBACK, ...options };
  }

  /** True while any agent is still shown (moving, resting, parked or fading). */
  get active(): boolean {
    return this.tracks.size > 0;
  }

  /**
   * Add a presence event to its agent's queue.
   *
   * A status of "done" is treated as `finish`. An event for an agent that had
   * finished brings it back.
   *
   * Args:
   *     presence: The event as received.
   *     now: The current time in ms, e.g. `performance.now()`.
   */
  push(presence: AgentPresence, now: number): void {
    if (presence.status === "done") {
      this.finish(presence.agentId, now);
      return;
    }
    let t = this.tracks.get(presence.agentId);
    if (!t) {
      t = { agentId: presence.agentId, agentName: presence.agentName, colour: presence.colour, queue: [], from: null, to: null, toAt: now, startAt: now, glideMs: 0, endAt: now, finishedAt: null };
      this.tracks.set(presence.agentId, t);
    }
    t.agentName = presence.agentName;
    t.colour = presence.colour;
    t.finishedAt = null;
    t.queue.push({ stop: { sheetRevisionId: presence.sheetRevisionId, bboxPt: presence.bboxPt, status: presence.status }, at: now });
  }

  /**
   * Mark an agent as finished: it plays out its queue, parks, then fades.
   *
   * Args:
   *     agentId: The agent, e.g. "architecture". Unknown ids are ignored.
   *     now: The current time in ms.
   */
  finish(agentId: string, now: number): void {
    const t = this.tracks.get(agentId);
    if (t && t.finishedAt === null) t.finishedAt = now;
  }

  /** Forget every agent at once (a new project, or the canvas going away). */
  clear(): void {
    this.tracks.clear();
  }

  /**
   * List the stops no cursor has arrived at yet.
   *
   * The canvas uses this to let an issue's markup appear when its author's
   * cursor gets there, instead of all markups appearing at once before the
   * cursors have moved. It does not advance the replay: a stop pushed since
   * the last `frame` counts as unreached until `frame` is called again.
   *
   * Args:
   *     now: The current time in ms.
   *
   * Returns:
   *     Queued stops and stops still being glided to, oldest first per agent.
   *     Empty when every cursor is resting on its latest stop.
   */
  unreached(now: number): UnreachedStop[] {
    const out: UnreachedStop[] = [];
    for (const t of this.tracks.values()) {
      if (t.to && t.glideMs > 0 && now < t.startAt + t.glideMs) out.push({ agentId: t.agentId, stop: t.to, waitedMs: now - t.toAt });
      for (const q of t.queue) out.push({ agentId: t.agentId, stop: q.stop, waitedMs: now - q.at });
    }
    return out;
  }

  /**
   * Advance to a moment and say what to draw.
   *
   * Call it once per animation frame while `active` is true. Calling it late
   * (a background tab) skips the stops whose time has passed.
   *
   * Args:
   *     now: The current time in ms; must not go backwards between calls.
   *
   * Returns:
   *     One frame per agent still shown, in the order the agents first
   *     appeared. Empty when nothing is left to show.
   */
  frame(now: number): CursorFrame[] {
    const o = this.options;
    const out: CursorFrame[] = [];
    for (const t of [...this.tracks.values()]) {
      while (t.queue.length && (t.to === null || now >= t.endAt)) {
        const waiting = t.queue.length;
        const next = t.queue.shift()!;
        const speed = waiting > o.fastAfter ? o.fastAfter / waiting : 1;
        const start = t.to === null ? next.at : Math.max(t.endAt, next.at);
        t.from = t.to;
        t.to = next.stop;
        t.toAt = next.at;
        t.glideMs = t.from ? Math.max(Math.min(o.glideMs, o.minGlideMs), o.glideMs * speed) : 0;
        t.startAt = start;
        t.endAt = start + t.glideMs + Math.max(Math.min(o.dwellMs, o.minDwellMs), o.dwellMs * speed);
      }
      if (!t.to) {
        // Finished before it ever pointed at anything: nothing to park.
        if (t.finishedAt !== null) this.tracks.delete(t.agentId);
        continue;
      }
      let opacity = 1;
      let parked = false;
      if (t.finishedAt !== null && t.queue.length === 0 && now >= t.endAt) {
        parked = true;
        const age = now - Math.max(t.endAt, t.finishedAt);
        if (age >= o.fadeAfterMs + o.fadeMs) {
          this.tracks.delete(t.agentId);
          continue;
        }
        if (age > o.fadeAfterMs) opacity = 1 - (age - o.fadeAfterMs) / o.fadeMs;
      }
      out.push({
        agentId: t.agentId,
        agentName: t.agentName,
        colour: t.colour,
        status: parked ? "Done" : t.to.status,
        from: t.from,
        to: t.to,
        progress: t.glideMs > 0 ? easeInOutCubic((now - t.startAt) / t.glideMs) : 1,
        opacity,
        parked,
        queued: t.queue.length,
      });
    }
    return out;
  }
}
