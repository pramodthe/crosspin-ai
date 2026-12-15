import { describe, expect, it } from "vitest";
import type { BBox } from "../../lib/api/types";
import { placeCard } from "../../components/canvas/card-placement";

const CARD: [number, number] = [360, 300];
const CANVAS: [number, number] = [1000, 700];

function inside(p: { left: number; top: number }, card = CARD, canvas = CANVAS, inset = 12): boolean {
  return p.left >= inset && p.top >= inset && p.left + card[0] <= canvas[0] - inset && p.top + card[1] <= canvas[1] - inset;
}

describe("issue card placement", () => {
  it("prefers the right side, 12 px from the markup, top-aligned", () => {
    const anchor: BBox = [300, 200, 360, 240];
    const p = placeCard(anchor, CARD, CANVAS);
    expect(p.side).toBe("right");
    expect(p.left).toBe(372);
    expect(p.top).toBe(200);
    expect(inside(p)).toBe(true);
  });

  it("goes left when the right has no room", () => {
    const anchor: BBox = [800, 200, 860, 240];
    const p = placeCard(anchor, CARD, CANVAS);
    expect(p.side).toBe("left");
    expect(p.left + CARD[0]).toBe(788);
    expect(inside(p)).toBe(true);
  });

  it("goes below when neither side has room", () => {
    const anchor: BBox = [300, 100, 700, 160];
    const p = placeCard(anchor, CARD, CANVAS);
    expect(p.side).toBe("below");
    expect(p.top).toBe(172);
    expect(p.left).toBe(320); // centred under the markup
    expect(inside(p)).toBe(true);
  });

  it("goes above when below has no room either", () => {
    const anchor: BBox = [300, 500, 700, 600];
    const p = placeCard(anchor, CARD, CANVAS);
    expect(p.side).toBe("above");
    expect(p.top + CARD[1]).toBe(488);
    expect(inside(p)).toBe(true);
  });

  it("covers the markup, still inside the canvas, when no side fits", () => {
    const anchor: BBox = [100, 100, 900, 600];
    const p = placeCard(anchor, CARD, CANVAS);
    expect(p.side).toBe("over");
    expect(p.leader).toBeNull();
    expect(inside(p)).toBe(true);
  });

  it("clamps the card inside the canvas when the markup is near an edge", () => {
    const low = placeCard([300, 650, 360, 690], CARD, CANVAS);
    expect(low.side).toBe("right");
    expect(low.top).toBe(700 - 12 - 300);
    const high = placeCard([300, -40, 360, 0], CARD, CANVAS);
    expect(high.top).toBe(12);
    expect(inside(low) && inside(high)).toBe(true);
  });

  it("stays on screen when the markup is panned out of view", () => {
    for (const anchor of [[-500, -400, -440, -360], [1500, 300, 1560, 340], [300, 1200, 360, 1240], [-300, 900, -200, 950]] as BBox[]) {
      expect(inside(placeCard(anchor, CARD, CANVAS))).toBe(true);
    }
  });

  it("keeps out of the edge insets", () => {
    const insets = { top: 60, right: 12, bottom: 72, left: 12 };
    const p = placeCard([300, 640, 360, 690], CARD, CANVAS, { insets });
    expect(p.top + CARD[1]).toBeLessThanOrEqual(700 - 72);
    const q = placeCard([300, 10, 360, 40], CARD, CANVAS, { insets });
    expect(q.top).toBeGreaterThanOrEqual(60);
  });

  it("uses a custom gap", () => {
    expect(placeCard([300, 200, 360, 240], CARD, CANVAS, { gap: 20 }).left).toBe(380);
  });

  it("joins the markup's edge to the card's edge with the leader", () => {
    const outline: BBox = [300, 210, 350, 240];
    const withBadge: BBox = [300, 200, 372, 240];
    const p = placeCard(withBadge, CARD, CANVAS, { leaderBox: outline });
    expect(p.side).toBe("right");
    expect(p.left).toBe(384); // clear of the badge
    expect(p.leader?.from[0]).toBe(350); // starts on the outline, not the badge
    expect(p.leader?.to[0]).toBe(p.left);
    // level where it can be, and never at the card's rounded corner
    expect(p.leader?.to[1]).toBeGreaterThanOrEqual(p.top + 18);
    expect(p.leader?.from[1]).toBeGreaterThanOrEqual(outline[1]);
    expect(p.leader?.from[1]).toBeLessThanOrEqual(outline[3]);

    const left = placeCard([800, 200, 860, 240], CARD, CANVAS);
    expect(left.leader?.from[0]).toBe(800);
    expect(left.leader?.to[0]).toBe(left.left + CARD[0]);

    const below = placeCard([300, 100, 700, 160], CARD, CANVAS);
    expect(below.leader?.from).toEqual([500, 160]);
    expect(below.leader?.to).toEqual([500, below.top]);
  });

  it("pins a card that is larger than the canvas to the top-left inset", () => {
    const p = placeCard([100, 100, 160, 140], [360, 900], [300, 500]);
    expect(p.left).toBe(12);
    expect(p.top).toBe(12);
  });
});
