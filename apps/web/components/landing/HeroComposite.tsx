/**
 * The landing hero's picture (reference 1): sheet A-101 with two red
 * markups, and the review panel floating over its right edge, framed in the
 * AI gradient, with the "Thinking..." timeline and the prompt box. A soft
 * violet and blue glow sits behind.
 *
 * On narrow screens the panel tucks under the sheet instead of beside it.
 */
import { ChevronDown, ClipboardCheck, Layers, MessageCircle, Ruler, ScanSearch } from "lucide-react";
import type { CSSProperties } from "react";
import { PlanSheet } from "./drawing";
import { PromptBox, SheetCard, Timeline, type TimelineStep } from "./parts";

const STEPS: TimelineStep[] = [
  { icon: ScanSearch, title: "Reading the set", detail: "14 sheets: title blocks, schedules and tags.", state: "done" },
  { icon: Ruler, title: "Checking dimensions", detail: "Strings on A-101 against the 9000 overall.", state: "done" },
  { icon: Layers, title: "Comparing revisions A and B", detail: "Window W3 went from 1200 to 1800 wide.", state: "done" },
  { icon: ClipboardCheck, title: "Applying your checklist", detail: "Office checklist v4, 13 items.", state: "done" },
  { icon: MessageCircle, title: "Writing up issues", detail: "Lintel L3 on S-501 is still sized for 1200.", state: "active" },
];

// Violet to the right of and below the panel, blue under the sheet, as in reference 1.
const GLOW = { "--glow-x1": "90%", "--glow-y1": "62%", "--glow-r1": "30%", "--glow-x2": "48%", "--glow-y2": "90%", "--glow-r2": "36%" } as CSSProperties;

export function HeroComposite() {
  return (
    <figure className="relative mx-auto w-full max-w-[1120px]">
      <div aria-hidden="true" className="ai-glow" style={GLOW} />
      <div aria-hidden="true" className="relative z-[1] lg:h-[640px]">
        <SheetCard className="lg:absolute lg:top-[64px] lg:left-0 lg:w-[62%]">
          <PlanSheet marks={["w3", "d4"]} numbered className="block h-auto w-full" />
        </SheetCard>

        <div className="ai-border relative mx-3 -mt-12 p-5 sm:mx-10 sm:-mt-20 sm:p-7 lg:absolute lg:top-0 lg:right-0 lg:m-0 lg:w-[46%] lg:max-w-[520px]">
          <div className="flex items-baseline justify-between gap-4">
            <p className="text-[20px] leading-7 font-semibold text-ink sm:text-[22px]">Pre-issue review</p>
            <p className="shrink-0 text-[15px] text-muted">4 agents</p>
          </div>
          <p className="mt-2 flex items-center gap-2 text-[16px] text-ink sm:text-[17px]">
            <ClipboardCheck size={20} strokeWidth={1.75} className="text-muted" />
            12 Example Street, revision B
          </p>
          <p className="mt-5 mb-4 flex items-center gap-1.5 text-[19px] text-muted sm:text-[20px]">
            Thinking…
            <ChevronDown size={18} strokeWidth={1.75} />
          </p>
          <Timeline steps={STEPS} />
          <div className="mt-6">
            <PromptBox text="Check the ground floor plan against the structural set before we issue." />
          </div>
        </div>
      </div>
      <figcaption className="sr-only">
        Sheet A-101 with two red markups. Beside it, the review panel: four agents are reading the set, checking dimensions, comparing revisions A and B, applying the office checklist,
        and writing up an issue: lintel L3 on S-501 is still sized for 1200.
      </figcaption>
    </figure>
  );
}
