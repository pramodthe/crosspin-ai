/**
 * Button looks for the pages outside the app (landing, pricing, log in, sign
 * up): a blue primary, a white outlined secondary, and a quiet text link.
 * Plain class strings, so links and buttons, server and client components can
 * all use them.
 */
import { cn } from "@/components/ui/cn";

export type MarketingButtonVariant = "primary" | "secondary" | "quiet";
export type MarketingButtonSize = "sm" | "md" | "lg";

const BASE =
  "inline-flex shrink-0 select-none items-center justify-center gap-2 whitespace-nowrap rounded-control font-semibold transition-colors duration-100 disabled:cursor-not-allowed disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50";

const VARIANT: Record<MarketingButtonVariant, string> = {
  primary: "bg-accent text-white hover:bg-accent-hover active:bg-accent-hover",
  secondary: "border border-rule-strong bg-surface text-ink hover:bg-surface-2 active:bg-sunken",
  quiet: "text-ink hover:bg-surface-2 active:bg-sunken",
};

const SIZE: Record<MarketingButtonSize, string> = {
  sm: "h-9 px-3.5 text-[14px]",
  md: "h-10 px-4 text-[15px]",
  lg: "h-12 px-6 text-[16px]",
};

/**
 * Return the class names for a marketing button or a link that looks like one.
 *
 * Args:
 *     variant: "primary" (blue), "secondary" (outlined) or "quiet" (text only).
 *     size: "sm" 36 px, "md" 40 px or "lg" 48 px tall.
 *     className: Extra classes, added last.
 *
 * Returns:
 *     The joined class string.
 */
export function marketingButton(variant: MarketingButtonVariant = "primary", size: MarketingButtonSize = "md", className?: string): string {
  return cn(BASE, VARIANT[variant], SIZE[size], className);
}
