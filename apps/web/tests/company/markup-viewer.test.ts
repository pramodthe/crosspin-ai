import { describe, expect, it } from "vitest";
import { centreOn, closeScale, commentWhere, fitScale, hasPage, MIN_BOX_PX, rectToBox, reviewerLine, roleLabel, siblingPosition } from "../../components/company/review-comments";

// A3 landscape in PDF points.
const A3: [number, number] = [1190.55, 841.89];

describe("placing a markup on the rendered page", () => {
  it("scales a top-left box (the API's convention) straight onto the page", () => {
    expect(rectToBox([100, 200, 300, 260], A3, 0.5)).toEqual({ left: 50, top: 100, width: 100, height: 30 });
  });

  it("flips the y-axis for a raw PDF box counted from the bottom-left", () => {
    // 200..260 up from the bottom of an 841.89 pt page is 581.89..641.89 down from the top.
    const box = rectToBox([100, 200, 300, 260], A3, 1, "bottom-left");
    expect(box.left).toBe(100);
    expect(box.top).toBeCloseTo(581.89, 2);
    expect(box.height).toBeCloseTo(60, 6);
    // The same markup read both ways lands in the same place.
    const fromTop = rectToBox([100, A3[1] - 260, 300, A3[1] - 200], A3, 1, "top-left");
    expect(fromTop.top).toBeCloseTo(box.top, 6);
  });

  it("accepts the corners in either order", () => {
    expect(rectToBox([300, 260, 100, 200], A3, 0.5)).toEqual(rectToBox([100, 200, 300, 260], A3, 0.5));
  });

  it("pads the box but keeps it on the page", () => {
    expect(rectToBox([100, 200, 300, 260], A3, 1, "top-left", 6)).toEqual({ left: 94, top: 194, width: 212, height: 72 });
    const corner = rectToBox([0, 0, 40, 40], A3, 1, "top-left", 6);
    expect(corner.left).toBe(0);
    expect(corner.top).toBe(0);
    const far = rectToBox([1100, 800, 1300, 900], A3, 1);
    expect(far.left + far.width).toBeCloseTo(A3[0], 6);
    expect(far.top + far.height).toBeCloseTo(A3[1], 6);
  });

  it("grows a point-sized note so it can be seen, around its centre", () => {
    const box = rectToBox([500, 400, 502, 401], A3, 0.5);
    expect(box.width).toBe(MIN_BOX_PX);
    expect(box.height).toBe(MIN_BOX_PX);
    expect(box.left + box.width / 2).toBeCloseTo(250.5, 6);
    expect(box.top + box.height / 2).toBeCloseTo(200.25, 6);
  });

  it("fits the whole page in the frame, with a margin", () => {
    // Wide frame: the height decides. (600 - 48) / 841.89
    expect(fitScale({ width: 1200, height: 600 }, A3, 24)).toBeCloseTo(552 / 841.89, 6);
    // Narrow frame (a phone): the width decides. (390 - 32) / 1190.55
    expect(fitScale({ width: 390, height: 360 }, A3, 16)).toBeCloseTo(358 / 1190.55, 6);
    expect(fitScale({ width: 0, height: 0 }, A3)).toBeGreaterThan(0);
  });

  it("zooms close so the markup fills about half the frame, within limits", () => {
    const fit = 0.5;
    expect(closeScale({ width: 800, height: 600 }, [100, 100, 300, 250], fit)).toBe(2); // min(400/200, 300/150)
    expect(closeScale({ width: 800, height: 600 }, [100, 100, 101, 101], fit)).toBe(4); // tiny markup: capped at 8x fit
    expect(closeScale({ width: 800, height: 600 }, [0, 0, 1190, 841], fit)).toBe(1); // huge markup: at least 2x fit
  });

  it("scrolls so the markup sits in the middle", () => {
    expect(centreOn({ left: 1000, top: 800, width: 100, height: 50 }, { width: 600, height: 400 }, { left: 24, top: 24 })).toEqual({ left: 774, top: 649 });
    expect(centreOn({ left: 10, top: 10, width: 20, height: 20 }, { width: 600, height: 400 })).toEqual({ left: 0, top: 0 });
  });
});

describe("stepping through a file's comments", () => {
  it("knows where a comment is and which come before and after", () => {
    expect(siblingPosition("c2", ["c1", "c2", "c3"])).toEqual({ index: 1, total: 3, prev: "c1", next: "c3" });
    expect(siblingPosition("c1", ["c1", "c2"])).toEqual({ index: 0, total: 2, prev: null, next: "c2" });
    expect(siblingPosition("c2", ["c1", "c2"])).toEqual({ index: 1, total: 2, prev: "c1", next: null });
    expect(siblingPosition("lost", ["c1"])).toEqual({ index: 0, total: 1, prev: null, next: null });
    expect(siblingPosition("c1", undefined)).toEqual({ index: 0, total: 1, prev: null, next: null });
  });

  it("shows a page for PDF markups and letters, not for register rows", () => {
    expect(hasPage({ file_name: "certifier-review.pdf", markup_kind: "cloud" })).toBe(true);
    expect(hasPage({ file_name: "rfi-letter.PDF", markup_kind: "letter_item" })).toBe(true);
    expect(hasPage({ file_name: "rfi-register.xlsx", markup_kind: "register_row" })).toBe(false);
    expect(hasPage({ file_name: "letter.docx", markup_kind: "letter_item" })).toBe(false);
  });
});

describe("naming a reviewer and a place", () => {
  it("writes the role and the name", () => {
    expect(reviewerLine({ reviewer: "Sample Building Surveying (made-up)", reviewer_role: "certifier" })).toBe("Certifier, Sample Building Surveying (made-up)");
    expect(reviewerLine({ reviewer: "J. Smith", reviewer_role: "other" })).toBe("J. Smith");
    expect(reviewerLine({ reviewer: "", reviewer_role: "builder" })).toBe("Builder");
    expect(reviewerLine({ reviewer: "Engineer", reviewer_role: "engineer" })).toBe("Engineer");
    expect(roleLabel("surveyor")).toBe("Reviewer");
  });

  it("writes the past job and the sheet", () => {
    expect(commentWhere({ project_name: "3 Ridge Lane", sheet_number: "A-501" })).toBe("Review of 3 Ridge Lane, A-501");
    expect(commentWhere({ project_name: null, sheet_number: "A-501" })).toBe("A-501");
    expect(commentWhere({})).toBe("");
  });
});
