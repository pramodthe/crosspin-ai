import { describe, expect, it } from "vitest";
import type { AgentPresence } from "../../lib/api/types";
import { DEFAULT_PLAYBACK, PresencePlayback, easeInOutCubic, presenceKey } from "../../components/canvas/presence-playback";

function at(n: number, agentId = "architecture"): AgentPresence {
  return { agentId, agentName: "Architecture agent", colour: "#0891b2", sheetRevisionId: "s1", bboxPt: [n * 100, 0, n * 100 + 20, 10], status: `Found: issue ${n}` };
}

const STEP = DEFAULT_PLAYBACK.glideMs + DEFAULT_PLAYBACK.dwellMs; // 600 ms per stop

describe("presence playback queue", () => {
  it("shows the first stop at once, without a glide", () => {
    const p = new PresencePlayback();
    p.push(at(1), 1000);
    const [f] = p.frame(1000);
    expect(f.from).toBeNull();
    expect(f.to.bboxPt).toEqual([100, 0, 120, 10]);
    expect(f.progress).toBe(1);
    expect(f.status).toBe("Found: issue 1");
    expect(f.opacity).toBe(1);
  });

  it("replays a burst one stop at a time: glide, then rest", () => {
    const p = new PresencePlayback();
    for (const n of [1, 2, 3]) p.push(at(n), 0); // all in the same instant
    expect(p.frame(0)[0].to.status).toBe("Found: issue 1");
    expect(p.frame(0)[0].queued).toBe(2);
    // the first stop rests for the dwell time before the cursor leaves
    expect(p.frame(DEFAULT_PLAYBACK.dwellMs - 1)[0].to.status).toBe("Found: issue 1");
    // halfway through the glide to stop 2
    const mid = p.frame(DEFAULT_PLAYBACK.dwellMs + DEFAULT_PLAYBACK.glideMs / 2)[0];
    expect(mid.from?.status).toBe("Found: issue 1");
    expect(mid.to.status).toBe("Found: issue 2");
    expect(mid.progress).toBeCloseTo(0.5);
    // arrived and resting on stop 2
    const rest = p.frame(DEFAULT_PLAYBACK.dwellMs + DEFAULT_PLAYBACK.glideMs + 10)[0];
    expect(rest.to.status).toBe("Found: issue 2");
    expect(rest.progress).toBe(1);
    // then stop 3
    expect(p.frame(DEFAULT_PLAYBACK.dwellMs + STEP + 10)[0].to.status).toBe("Found: issue 3");
    expect(p.frame(DEFAULT_PLAYBACK.dwellMs + STEP + 10)[0].queued).toBe(0);
  });

  it("keeps each agent's queue separate", () => {
    const p = new PresencePlayback();
    p.push(at(1, "architecture"), 0);
    p.push(at(1, "company-assistant"), 0);
    p.push(at(2, "architecture"), 0);
    const frames = p.frame(DEFAULT_PLAYBACK.dwellMs + STEP);
    expect(frames.map((f) => f.agentId)).toEqual(["architecture", "company-assistant"]);
    expect(frames[0].to.status).toBe("Found: issue 2");
    expect(frames[1].to.status).toBe("Found: issue 1");
  });

  it("starts a late stop when it arrives, not in the past", () => {
    const p = new PresencePlayback();
    p.push(at(1), 0);
    p.frame(0);
    p.push(at(2), 5000);
    const f = p.frame(5000 + DEFAULT_PLAYBACK.glideMs / 2)[0];
    expect(f.to.status).toBe("Found: issue 2");
    expect(f.progress).toBeCloseTo(0.5);
  });

  it("speeds up when more than 12 stops are waiting", () => {
    const slow = new PresencePlayback();
    const fast = new PresencePlayback();
    for (let n = 1; n <= 6; n++) slow.push(at(n), 0);
    for (let n = 1; n <= 48; n++) fast.push(at(n), 0);
    const reached = (p: PresencePlayback, t: number) => Number(p.frame(t)[0].to.status.split(" ").pop());
    // after 3 seconds the short queue is at stop 5 or 6; the long one is well past that
    expect(reached(slow, 3000)).toBeLessThanOrEqual(6);
    expect(reached(fast, 3000)).toBeGreaterThan(12);
    // and the long queue still plays every stop out in a sensible time
    expect(reached(fast, 20000)).toBe(48);
  });

  it("never glides faster than the minimum when catching up", () => {
    const p = new PresencePlayback();
    for (let n = 1; n <= 400; n++) p.push(at(n), 0);
    p.frame(0);
    const first = Number(p.frame(1)[0].to.status.split(" ").pop());
    const later = Number(p.frame(1 + 10 * (DEFAULT_PLAYBACK.minGlideMs + DEFAULT_PLAYBACK.minDwellMs))[0].to.status.split(" ").pop());
    expect(later - first).toBeLessThanOrEqual(11);
  });

  it("parks at the last stop when done, then fades after 4 seconds and goes", () => {
    const p = new PresencePlayback();
    p.push(at(1), 0);
    p.push(at(2), 0);
    p.finish("architecture", 0); // "done" arrives in the same burst
    // the queue still plays out first
    expect(p.frame(100)[0].parked).toBe(false);
    const parkedAt = DEFAULT_PLAYBACK.dwellMs + STEP;
    const parked = p.frame(parkedAt + 1)[0];
    expect(parked.parked).toBe(true);
    expect(parked.status).toBe("Done");
    expect(parked.to.bboxPt).toEqual([200, 0, 220, 10]);
    expect(parked.opacity).toBe(1);
    expect(p.frame(parkedAt + 3999)[0].opacity).toBe(1);
    const fading = p.frame(parkedAt + 4000 + DEFAULT_PLAYBACK.fadeMs / 2)[0];
    expect(fading.opacity).toBeCloseTo(0.5);
    expect(p.frame(parkedAt + 4000 + DEFAULT_PLAYBACK.fadeMs)).toHaveLength(0);
    expect(p.active).toBe(false);
  });

  it("treats a pushed status of done as finish", () => {
    const p = new PresencePlayback();
    p.push(at(1), 0);
    p.push({ ...at(1), bboxPt: null, status: "done" }, 0);
    expect(p.frame(DEFAULT_PLAYBACK.dwellMs + 1)[0].parked).toBe(true);
  });

  it("comes back when an agent that had finished starts working again", () => {
    const p = new PresencePlayback();
    p.push(at(1), 0);
    p.finish("architecture", 0);
    expect(p.frame(1000)[0].parked).toBe(true);
    p.push(at(2), 2000);
    const f = p.frame(2000 + STEP)[0];
    expect(f.parked).toBe(false);
    expect(f.opacity).toBe(1);
    expect(f.to.status).toBe("Found: issue 2");
    expect(p.frame(60000)).toHaveLength(1); // no fade while it is working
  });

  it("ignores done for an agent it never saw, and forgets everything on clear", () => {
    const p = new PresencePlayback();
    p.finish("nobody", 0);
    expect(p.active).toBe(false);
    p.push(at(1), 0);
    expect(p.active).toBe(true);
    p.clear();
    expect(p.frame(10)).toHaveLength(0);
  });

  it("jumps instead of gliding when motion is reduced", () => {
    const p = new PresencePlayback({ glideMs: 0 });
    p.push(at(1), 0);
    p.push(at(2), 0);
    const f = p.frame(DEFAULT_PLAYBACK.dwellMs + 1)[0];
    expect(f.to.status).toBe("Found: issue 2");
    expect(f.progress).toBe(1);
  });

  it("lists the stops no cursor has reached yet, so their markups can wait", () => {
    const p = new PresencePlayback();
    for (const n of [1, 2, 3]) p.push(at(n), 0);
    p.frame(0);
    // resting on stop 1: stops 2 and 3 are still to come
    expect(p.unreached(0).map((u) => u.stop.status)).toEqual(["Found: issue 2", "Found: issue 3"]);
    // gliding to stop 2: not there yet
    const gliding = DEFAULT_PLAYBACK.dwellMs + DEFAULT_PLAYBACK.glideMs / 2;
    p.frame(gliding);
    expect(p.unreached(gliding).map((u) => u.stop.status)).toEqual(["Found: issue 2", "Found: issue 3"]);
    expect(p.unreached(gliding)[0].waitedMs).toBe(gliding);
    // arrived at stop 2
    const arrived = DEFAULT_PLAYBACK.dwellMs + DEFAULT_PLAYBACK.glideMs;
    p.frame(arrived);
    expect(p.unreached(arrived).map((u) => u.stop.status)).toEqual(["Found: issue 3"]);
    // everything reached
    p.frame(10000);
    expect(p.unreached(10000)).toHaveLength(0);
  });

  it("counts the very first stop as reached at once", () => {
    const p = new PresencePlayback();
    p.push(at(1), 0);
    p.frame(0);
    expect(p.unreached(0)).toHaveLength(0);
  });

  it("names an agent pointing at a box with one key", () => {
    expect(presenceKey("architecture", "s1", [100, 100, 120, 110])).toBe("architecture|s1|100,100,120,110");
    expect(presenceKey("architecture", "s1", null)).toBe("architecture|s1|-");
    expect(presenceKey("architecture", "s1", [1, 2, 3, 4])).not.toBe(presenceKey("company-assistant", "s1", [1, 2, 3, 4]));
  });

  it("eases in and out", () => {
    expect(easeInOutCubic(0)).toBe(0);
    expect(easeInOutCubic(0.5)).toBeCloseTo(0.5);
    expect(easeInOutCubic(1)).toBe(1);
    expect(easeInOutCubic(0.25)).toBeLessThan(0.25);
    expect(easeInOutCubic(0.75)).toBeGreaterThan(0.75);
    expect(easeInOutCubic(7)).toBe(1);
  });
});
