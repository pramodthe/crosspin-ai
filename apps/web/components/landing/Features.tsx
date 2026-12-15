/**
 * The landing page's five feature sections (docs/ui-redesign-v3.md section
 * 4), one per reference screen: the words on the left, a picture of the
 * product on the right. Then the short "What it does not do" note.
 */
import { Minus } from "lucide-react";
import type { ReactNode } from "react";
import { keepWhole } from "./drawing";
import { AgentsComposite, ChecklistComposite, CrossSheetComposite, IssueComposite, KnowledgeComposite } from "./FeatureComposites";

interface Feature {
  id: string;
  title: string;
  body: string;
  picture: ReactNode;
}

const FEATURES: Feature[] = [
  {
    id: "agents",
    title: "Agents that review drawings like a seasoned drafter",
    body: "Four agents read the whole set the way you would: title blocks, dimension strings, tags against schedules, notes against details. You watch each step as it happens, and every finding comes back under the agent’s name.",
    picture: <AgentsComposite />,
  },
  {
    id: "issues",
    title: "Markups tracked as issues",
    body: "Every finding is a clean red markup on the sheet and an issue in the list, with a summary and a recommended action. Triage it, assign it or resolve it, and nothing gets lost between review rounds.",
    picture: <IssueComposite />,
  },
  {
    id: "changes",
    title: "Catch cross-sheet and cross-discipline changes",
    body: "When revision B widens window W3 to 1800, the Cross-discipline check follows the change to S-501, where lintel L3 is still sized for 1200. It drafts the notice to your engineer; you check it and send it.",
    picture: <CrossSheetComposite />,
  },
  {
    id: "checklist",
    title: "Apply your checklist",
    body: "Upload your office checklist as a PDF. The Company assistant turns it into rules, checks every sheet against them and ticks off what passes, so you only read what needs you.",
    picture: <ChecklistComposite />,
  },
  {
    id: "standards",
    title: "Cite your own standards",
    body: "Findings cite your own standards and past issues, not generic advice. After each review the agents write up lessons learned, which you can turn into rules for the next project.",
    picture: <KnowledgeComposite />,
  },
];

export function Features() {
  return (
    <div id="features" className="scroll-mt-20">
      {FEATURES.map((f) => (
        <section key={f.id} aria-labelledby={`${f.id}-title`} className="py-14 sm:py-20 lg:py-24">
          <div className="grid items-center gap-x-14 gap-y-12 lg:grid-cols-[minmax(0,4fr)_minmax(0,7fr)]">
            <div className="max-w-[460px]">
              <h2 id={`${f.id}-title`} className="text-[28px] leading-[1.15] font-semibold tracking-[-0.02em] text-balance text-ink sm:text-[32px]">
                {f.title}
              </h2>
              <p className="mt-4 text-[17px] leading-[1.6] text-muted sm:text-[18px]">{keepWhole(f.body)}</p>
            </div>
            <div className="min-w-0">{f.picture}</div>
          </div>
        </section>
      ))}
    </div>
  );
}

const DOES_NOT = [
  "Draft or edit drawings.",
  "Certify compliance with a code or standard. Every issue needs a person’s review.",
  "Send emails or messages. You copy the drafted notice into your own email.",
  "Read scanned or hand-drawn sheets. It needs PDFs exported from CAD.",
];

export function DoesNotDo() {
  return (
    <section aria-labelledby="not-title" className="py-16 sm:py-24">
      <div className="grid gap-8 rounded-[20px] border border-rule px-6 py-8 sm:px-10 sm:py-10 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:gap-16">
        <div>
          <h2 id="not-title" className="text-[24px] leading-[1.2] font-semibold tracking-[-0.01em] text-ink">
            What it does not do
          </h2>
          <p className="mt-2 max-w-[36ch] text-[16px] leading-[1.6] text-muted">It is a second pair of eyes before you issue, not a replacement for yours.</p>
        </div>
        <ul className="grid gap-x-10 gap-y-4 sm:grid-cols-2">
          {DOES_NOT.map((t) => (
            <li key={t} className="flex gap-3 text-[16px] leading-[1.55] text-ink">
              <Minus size={18} strokeWidth={1.75} className="mt-[3px] shrink-0 text-faint" aria-hidden="true" />
              <span>{t}</span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
