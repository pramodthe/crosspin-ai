import { describe, expect, it } from "vitest";
import { formatPrice, PLANS, PRICING_CURRENCY, PRICING_FAQ, PRICING_IS_DRAFT } from "../../lib/pricing";

describe("pricing plans", () => {
  it("has Trial, Practice and Firm, in that order", () => {
    expect(PLANS.map((p) => p.id)).toEqual(["trial", "practice", "firm"]);
  });

  it("frames exactly one plan, the middle one", () => {
    expect(PLANS.filter((p) => p.featured).map((p) => p.id)).toEqual(["practice"]);
  });

  it("gives every plan a whole, non-negative price and something included", () => {
    for (const plan of PLANS) {
      expect(Number.isInteger(plan.monthlyAud)).toBe(true);
      expect(plan.monthlyAud).toBeGreaterThanOrEqual(0);
      expect(plan.includes.length).toBeGreaterThan(0);
      expect(plan.name.trim()).not.toBe("");
      expect(plan.per.trim()).not.toBe("");
    }
  });

  it("starts the trial free and prices the paid plans upwards", () => {
    const [trial, practice, firm] = PLANS;
    expect(trial.monthlyAud).toBe(0);
    expect(practice.monthlyAud).toBeGreaterThan(0);
    expect(firm.monthlyAud).toBeGreaterThan(practice.monthlyAud);
  });

  it("sends Start free to sign-up, and gives a reason for any action not available yet", () => {
    for (const plan of PLANS) {
      if (plan.action.href === null) expect(plan.action.unavailableReason).toBeTruthy();
      else expect(plan.action.href).toBe("/signup");
    }
    expect(PLANS.find((p) => p.id === "firm")?.action).toMatchObject({ label: "Contact us", href: null });
  });

  it("is marked as draft pricing in Australian dollars", () => {
    expect(PRICING_IS_DRAFT).toBe(true);
    expect(PRICING_CURRENCY).toBe("AUD");
  });

  it("has a short FAQ with an answer to each question", () => {
    expect(PRICING_FAQ.length).toBeGreaterThan(0);
    for (const q of PRICING_FAQ) {
      expect(q.question.endsWith("?")).toBe(true);
      expect(q.answer.trim()).not.toBe("");
    }
  });
});

describe("formatPrice", () => {
  it("says Free for 0", () => {
    expect(formatPrice(0)).toBe("Free");
  });

  it("writes dollars with thousands separators", () => {
    expect(formatPrice(89)).toBe("$89");
    expect(formatPrice(1250)).toBe("$1,250");
  });
});
