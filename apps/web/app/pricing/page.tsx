/**
 * The pricing page (docs/ui-redesign-v3.md section 4): three plans side by
 * side, the middle one framed with the AI gradient, a short FAQ, and the
 * small print saying the prices are drafts in Australian dollars.
 *
 * Every number comes from `lib/pricing.ts`. Light only, like the landing page.
 */
import { Check, ChevronDown } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import type { CSSProperties } from "react";
import { cn } from "@/components/ui/cn";
import { marketingButton } from "@/components/marketing/buttons";
import { DisabledAction } from "@/components/marketing/DisabledAction";
import { MarketingFooter } from "@/components/marketing/MarketingFooter";
import { MarketingNav } from "@/components/marketing/MarketingNav";
import { formatPrice, PLANS, PRICING_CURRENCY, PRICING_FAQ, PRICING_IS_DRAFT, type Plan } from "@/lib/pricing";

export const metadata: Metadata = { title: "Pricing | Design Review Canvas" };

const GLOW = { "--glow-x1": "58%", "--glow-y1": "42%", "--glow-r1": "30%", "--glow-x2": "40%", "--glow-y2": "70%", "--glow-r2": "30%" } as CSSProperties;

function PlanCard({ plan }: { plan: Plan }) {
  const { action } = plan;
  return (
    <section
      aria-labelledby={`plan-${plan.id}`}
      className={cn("flex flex-col p-7 sm:p-8", plan.featured ? "ai-border lg:-my-5 lg:py-[52px]" : "rounded-float border border-rule bg-white shadow-float")}
    >
      <div className="flex items-center justify-between gap-3">
        <h2 id={`plan-${plan.id}`} className="text-[20px] leading-7 font-semibold text-ink">
          {plan.name}
        </h2>
        {plan.featured ? (
          <span className="-my-1 inline-flex h-7 items-center rounded-full bg-ai-soft px-3 text-[13px] font-medium text-agent-coordinator-text">Recommended</span>
        ) : null}
      </div>
      <p className="mt-1.5 text-[15px] leading-[22px] text-muted lg:min-h-[44px]">{plan.audience}</p>

      <p className="mt-7 flex items-baseline gap-2">
        <span className="text-[48px] leading-none font-bold tracking-[-0.02em] text-ink tabular-nums">{formatPrice(plan.monthlyAud)}</span>
        <span className="text-[15px] text-muted">{plan.monthlyAud === 0 ? plan.per : `${PRICING_CURRENCY} ${plan.per}`}</span>
      </p>

      <div className="mt-7">
        {action.href ? (
          <Link href={action.href} className={marketingButton(plan.featured ? "primary" : "secondary", "lg", "w-full")}>
            {action.label}
          </Link>
        ) : (
          <DisabledAction reason={action.unavailableReason ?? "Not available yet"} wrapperClassName="w-full" className={marketingButton("secondary", "lg", "w-full opacity-60")}>
            {action.label}
          </DisabledAction>
        )}
      </div>

      <p className="label-caps mt-8">Included</p>
      <ul className="mt-3 space-y-3">
        {plan.includes.map((item) => (
          <li key={item} className="flex gap-3 text-[16px] leading-6 text-ink">
            <Check size={20} strokeWidth={1.75} className="mt-0.5 shrink-0 text-accent" aria-hidden="true" />
            <span>{item}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function PricingPage() {
  return (
    <div data-theme="light" className="min-h-dvh overflow-x-clip bg-white text-ink [color-scheme:light]">
      <MarketingNav />
      <main>
        <section aria-labelledby="pricing-title" className="px-4 pt-14 pb-12 text-center sm:px-8 sm:pt-20 sm:pb-16">
          <h1 id="pricing-title" className="mx-auto max-w-[18ch] text-[40px] leading-[1.08] font-bold tracking-[-0.02em] text-balance text-ink sm:text-[52px]">
            Plans for drafters and practices
          </h1>
          <p className="mx-auto mt-5 max-w-[36rem] text-[18px] leading-[1.6] text-pretty text-muted sm:text-[20px]">
            Start with a free trial on a real project. Every plan has all four review agents.
          </p>
        </section>

        <div className="relative mx-auto max-w-[1120px] px-4 sm:px-8">
          <div aria-hidden="true" className="ai-glow" style={GLOW} />
          <div className="relative z-[1] grid items-start gap-6 md:grid-cols-2 lg:grid-cols-3 lg:items-stretch lg:gap-7">
            {PLANS.map((plan) => (
              <PlanCard key={plan.id} plan={plan} />
            ))}
          </div>
        </div>

        <section aria-labelledby="faq-title" className="mx-auto max-w-[760px] px-4 pt-24 pb-16 sm:px-8 sm:pt-32">
          <h2 id="faq-title" className="text-[28px] leading-[1.15] font-semibold tracking-[-0.02em] text-ink sm:text-[32px]">
            Questions
          </h2>
          <div className="mt-6 divide-y divide-rule border-y border-rule">
            {PRICING_FAQ.map((q) => (
              <details key={q.question} className="group">
                <summary className="flex cursor-pointer list-none items-center gap-4 rounded-control py-5 text-[17px] leading-6 font-medium text-ink [&::-webkit-details-marker]:hidden">
                  <span className="flex-1">{q.question}</span>
                  <ChevronDown size={20} strokeWidth={1.75} className="shrink-0 text-muted transition-transform group-open:rotate-180" aria-hidden="true" />
                </summary>
                <p className="-mt-1 pb-5 text-[16px] leading-[1.6] text-muted">{q.answer}</p>
              </details>
            ))}
          </div>
          <p className="mt-8 text-[14px] leading-[22px] text-muted">
            {PRICING_IS_DRAFT ? "Draft pricing. " : null}
            Prices are in Australian dollars ({PRICING_CURRENCY}), excluding GST, and may change before launch. Nobody is charged in this version.
          </p>
        </section>
      </main>
      <MarketingFooter />
    </div>
  );
}
