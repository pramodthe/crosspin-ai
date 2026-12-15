/**
 * The landing page (docs/ui-redesign-v3.md section 4): white with the soft
 * glow, the marketing nav, the hero with its picture of the product at work,
 * five feature sections that mirror the owner's reference screens, a short
 * "What it does not do" note, and the footer.
 *
 * Light only, whatever theme the app is set to: the page carries
 * `data-theme="light"`.
 */
import { DoesNotDo, Features } from "@/components/landing/Features";
import { HeroComposite } from "@/components/landing/HeroComposite";
import { HeroActions } from "@/components/landing/LandingActions";
import { MarketingFooter } from "@/components/marketing/MarketingFooter";
import { MarketingNav } from "@/components/marketing/MarketingNav";

export default function Landing() {
  return (
    <div data-theme="light" className="min-h-dvh overflow-x-clip bg-white text-ink [color-scheme:light]">
      <MarketingNav />

      <main>
        <section aria-labelledby="hero-title" className="px-4 pt-14 pb-16 sm:px-8 sm:pt-20 lg:pt-24 lg:pb-24">
          <div className="mx-auto max-w-[880px] text-center">
            <h1 id="hero-title" className="text-hero mx-auto max-w-[14ch] text-balance text-ink">
              Review the set before you issue it
            </h1>
            <p className="mx-auto mt-6 max-w-[40rem] text-[18px] leading-[1.6] text-pretty text-muted sm:text-[20px]">
              Four AI agents check your PDF drawings the way a seasoned drafter would. They mark up what they find, track it as issues and follow changes across sheets and
              disciplines.
            </p>
            <div className="mt-9">
              <HeroActions />
            </div>
          </div>
          <div className="mt-16 sm:mt-20">
            <HeroComposite />
          </div>
        </section>

        <div className="mx-auto max-w-[1200px] px-4 sm:px-8">
          <Features />
          <DoesNotDo />
        </div>
      </main>

      <MarketingFooter />
    </div>
  );
}
