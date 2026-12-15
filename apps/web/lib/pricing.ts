/**
 * The plans shown on /pricing, in one place so they are easy to change.
 *
 * DRAFT PRICES. None of these numbers or limits are final: they are the
 * owner's working guesses for the buildathon, in Australian dollars,
 * excluding GST. Nothing in the app enforces them (there is no billing yet).
 * Change them here and the pricing page follows.
 */

export type PlanId = "trial" | "practice" | "firm";

export interface PlanAction {
  /** The button's words, e.g. "Start free". */
  label: string;
  /** Where it goes; null when the action is not available yet. */
  href: string | null;
  /** Why it is not available yet, shown as the button's tooltip. */
  unavailableReason?: string;
}

export interface Plan {
  id: PlanId;
  name: string;
  /** Who it is for, one line. */
  audience: string;
  /** Monthly price in whole AUD, excluding GST. 0 for the trial. */
  monthlyAud: number;
  /** What the price is per, e.g. "per month" or "for 14 days". */
  per: string;
  /** What is included, most important first. */
  includes: string[];
  action: PlanAction;
  /** The plan framed with the AI gradient: the one most people should pick. */
  featured: boolean;
}

/** The currency every price is in. */
export const PRICING_CURRENCY = "AUD";

/** Shown in the page's small print while the prices are drafts. */
export const PRICING_IS_DRAFT = true;

/** Placeholder address for the Firm plan; the button stays disabled until it is real. */
export const SALES_EMAIL = "mailto:sales@example.com";

export const PLANS: Plan[] = [
  {
    id: "trial",
    name: "Trial",
    audience: "Try it on one real project.",
    monthlyAud: 0,
    per: "for 14 days",
    includes: ["One project, up to 40 sheets", "All four review agents", "Markups tracked as issues", "Revision and cross-discipline checks"],
    action: { label: "Start free", href: "/signup" },
    featured: false,
  },
  {
    id: "practice",
    name: "Practice",
    audience: "Freelance drafters and small practices.",
    monthlyAud: 89,
    per: "per month",
    includes: [
      "Unlimited projects, 600 sheets a month",
      "Up to 3 people in one workspace",
      "Your own checklists and standards",
      "Lessons learned from every review",
      "Drafted notices to consultants",
    ],
    action: { label: "Start free", href: "/signup" },
    featured: true,
  },
  {
    id: "firm",
    name: "Firm",
    audience: "Offices that issue sets every week.",
    monthlyAud: 349,
    per: "per month",
    includes: ["Everything in Practice", "Up to 15 people, several workspaces", "3,000 sheets a month", "Help setting up your office standards", "Priority support"],
    action: { label: "Contact us", href: null, unavailableReason: "Not available yet" },
    featured: false,
  },
];

/**
 * Format a plan's price for display.
 *
 * Args:
 *     monthlyAud: Whole Australian dollars, e.g. 89.
 *
 * Returns:
 *     "Free" for 0, otherwise the amount with a dollar sign, e.g. "$89".
 */
export function formatPrice(monthlyAud: number): string {
  if (monthlyAud === 0) return "Free";
  return `$${monthlyAud.toLocaleString("en-AU")}`;
}

export interface PricingQuestion {
  question: string;
  answer: string;
}

export const PRICING_FAQ: PricingQuestion[] = [
  {
    question: "Are these prices final?",
    answer: "No. They are drafts while the product is in early access, in Australian dollars and excluding GST. Nobody is charged yet.",
  },
  {
    question: "What counts as a sheet?",
    answer: "One page of a PDF drawing set. A new revision of a sheet counts again when the agents review it.",
  },
  {
    question: "Do the agents certify compliance?",
    answer: "No. They check that information is present and consistent across the set, and against your own checklist. Every issue needs a person's review.",
  },
  {
    question: "Can I bring my own checklist?",
    answer: "Yes, on every plan. Upload your office checklist or standard as a PDF and the agents turn it into rules you can switch on and off.",
  },
];
