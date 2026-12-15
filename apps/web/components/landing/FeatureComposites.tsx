/**
 * The pictures beside the landing page's five feature sections, one per
 * reference screen, built from static pieces that look like the product:
 *
 * 1. AgentsComposite: an agent's finished step timeline and the issues it raised.
 * 2. IssueComposite: the PDF viewer with markups, and the issue card over it.
 * 3. CrossSheetComposite: A-101 over S-501 with red boxes, and the Cross-discipline issue.
 * 4. ChecklistComposite: the viewer, and the right panel's Checklist tab.
 * 5. KnowledgeComposite: the top bar, the knowledge panel with lessons, and the icon rail.
 *
 * Each sits on the soft glow. All are decorative (`aria-hidden`); the section
 * text says what they show.
 */
import {
  BookOpen,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  CircleCheck,
  ClipboardCheck,
  List,
  MessageCircle,
  PanelRight,
  Ruler,
  ScanSearch,
  Tags,
  ThumbsDown,
  ThumbsUp,
  Zap,
} from "lucide-react";
import type { CSSProperties, ReactNode } from "react";
import { cn } from "@/components/ui/cn";
import { keepWhole, PlanSheet, ScheduleSheet } from "./drawing";
import { AgentAvatar, AGENTS, Cite, IssueCard, PersonAvatar, SheetCard, Timeline, ToolRow, ViewerHeader } from "./parts";

function Glow({ style }: { style?: CSSProperties }) {
  return <div aria-hidden="true" className="ai-glow" style={style} />;
}

function glowAt(x1: string, y1: string, x2: string, y2: string): CSSProperties {
  return { "--glow-x1": x1, "--glow-y1": y1, "--glow-x2": x2, "--glow-y2": y2 } as CSSProperties;
}

/** A small red number, as on the sheet's markups. */
function MarkupNo({ n }: { n: number }) {
  return <span className="inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-markup text-[12px] font-bold text-white tabular-nums">{n}</span>;
}

// ---------------------------------------------------------------------------
// 1. Agents that review like a drafter
// ---------------------------------------------------------------------------

export function AgentsComposite() {
  const arch = AGENTS.architecture;
  return (
    <div className="relative py-6">
      <Glow style={glowAt("70%", "40%", "30%", "70%")} />
      <div aria-hidden="true" className="ai-border relative z-[1] mx-auto max-w-[540px] p-5 sm:p-7">
        <div className="flex items-center gap-3">
          <AgentAvatar agent={arch} size={40} />
          <div className="min-w-0 flex-1">
            <p className="text-[18px] leading-6 font-semibold text-ink">{arch.name}</p>
            <p className="text-[14px] text-muted">Finished in 48 seconds</p>
          </div>
          <ChevronUp size={20} strokeWidth={1.75} className="text-muted" />
        </div>
        <div className="mt-6">
          <Timeline
            ticks
            steps={[
              { icon: ScanSearch, title: "Read the title blocks", detail: "Nine architectural sheets, revision B.", state: "done" },
              { icon: Ruler, title: "Added up the dimension strings", detail: "Grid A comes to 8910 against a 9000 overall.", state: "done" },
              { icon: Tags, title: "Matched tags to schedules", detail: "Door D4 is not in the door schedule.", state: "done" },
            ]}
          />
        </div>
        <p className="label-caps mt-7">Issues raised</p>
        <ul className="mt-2 divide-y divide-rule rounded-card border border-rule">
          {[
            { n: 1, title: "Dimension string on grid A is 90 short", sheet: "A-101" },
            { n: 2, title: "Door D4 missing from the door schedule", sheet: "A-601" },
          ].map((r) => (
            <li key={r.n} className="flex items-center gap-3 px-3.5 py-3">
              <MarkupNo n={r.n} />
              <span className="min-w-0 flex-1 truncate text-[15px] text-ink sm:text-[16px]">{r.title}</span>
              <span className="shrink-0 text-[14px] text-muted tabular-nums">{keepWhole(r.sheet)}</span>
            </li>
          ))}
        </ul>
        <div className="mt-6 flex items-center gap-3 border-t border-rule pt-5">
          <span className="flex -space-x-2">
            {[AGENTS.coordinator, AGENTS.company, AGENTS.cross].map((a) => (
              <span key={a.id} className="rounded-full ring-2 ring-white">
                <AgentAvatar agent={a} size={28} />
              </span>
            ))}
          </span>
          <p className="text-[14px] leading-5 text-muted">Three more agents are reviewing the same set.</p>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 2. Markups tracked as issues
// ---------------------------------------------------------------------------

export function IssueComposite() {
  return (
    <div className="relative">
      <Glow style={glowAt("78%", "45%", "35%", "75%")} />
      <div aria-hidden="true" className="relative z-[1] lg:h-[600px]">
        <div className="overflow-hidden rounded-float border border-rule bg-white shadow-float lg:absolute lg:top-0 lg:left-0 lg:w-[72%]">
          <ViewerHeader fileName="A-101 Ground floor plan.pdf" revision="Rev B" />
          <ToolRow compact />
          <div className="bg-canvas p-3 sm:p-4">
            <SheetCard className="rounded-[4px] shadow-none">
              <PlanSheet viewBox="40 28 450 400" marks={["dims", "d4"]} numbered className="block aspect-[450/400] h-auto w-full" />
            </SheetCard>
          </div>
        </div>
        <IssueCard
          className="relative mx-3 -mt-16 sm:mx-10 sm:-mt-24 lg:absolute lg:top-[120px] lg:right-0 lg:m-0 lg:w-[60%] lg:max-w-[440px]"
          agent={AGENTS.architecture}
          date="12 Mar 2025"
          title="Dimension string on grid A is 90 short"
          summary="The parts of the string along grid A add up to 8910, but the overall dimension reads 9000."
          actions="Check the 4510 between grids 2 and 3 against the model, then correct the part or the overall."
        />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 3. Cross-sheet and cross-discipline changes
// ---------------------------------------------------------------------------

export function CrossSheetComposite() {
  return (
    <div className="relative">
      <Glow style={glowAt("62%", "40%", "38%", "78%")} />
      <div aria-hidden="true" className="relative z-[1] lg:h-[680px]">
        <SheetCard className="w-[86%] lg:absolute lg:top-0 lg:left-[4%] lg:w-[70%]">
          <PlanSheet marks={["w3"]} className="block h-auto w-full" />
        </SheetCard>
        <SheetCard className="relative -mt-[34%] ml-auto w-[86%] lg:absolute lg:top-[150px] lg:right-0 lg:m-0 lg:w-[70%]">
          <ScheduleSheet markL3 className="block h-auto w-full" />
        </SheetCard>
        <IssueCard
          className="relative mx-3 -mt-12 sm:mx-10 lg:absolute lg:top-[250px] lg:left-0 lg:m-0 lg:w-[62%] lg:max-w-[440px]"
          agent={AGENTS.cross}
          date="12 Mar 2025"
          title="W3 is now 1800 wide; lintel L3 on S-501 is for 1200"
          summary={keepWhole("W3 went from 1200 to 1800 wide in revision B of A-101. Lintel L3 on S-501 is still scheduled for 1200.")}
          actions="Ask the structural engineer to resize L3. A notice is drafted for you to check and send."
        />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 4. Apply your checklist
// ---------------------------------------------------------------------------

function ChecklistRow({ title, detail, children, count }: { title: string; detail: string; children?: ReactNode; count?: number }) {
  return (
    <li className="border-b border-rule px-5 py-4 last:border-b-0">
      <div className="flex items-start gap-3">
        <p className="min-w-0 flex-1 text-[16px] leading-6 font-medium text-ink">{title}</p>
        {count ? (
          <span className="inline-flex h-6 min-w-6 items-center justify-center rounded-[6px] bg-ai-soft px-1.5 text-[13px] font-semibold text-agent-coordinator-text">{count}</span>
        ) : (
          <CircleCheck size={22} strokeWidth={1.5} className="mt-px shrink-0 text-muted" />
        )}
      </div>
      <p className="mt-1 text-[14px] leading-[21px] text-muted sm:text-[15px] sm:leading-[22px]">{detail}</p>
      {children}
    </li>
  );
}

export function ChecklistComposite() {
  const company = AGENTS.company;
  return (
    <div className="relative">
      <Glow style={glowAt("66%", "62%", "28%", "35%")} />
      <div aria-hidden="true" className="relative z-[1] lg:h-[640px]">
        <div className="hidden overflow-hidden rounded-float border border-rule bg-white shadow-float sm:block lg:absolute lg:top-[64px] lg:left-0 lg:w-[66%]">
          <ViewerHeader fileName="A-101 Ground floor plan.pdf" revision="Rev B" />
          <ToolRow compact />
          <div className="bg-canvas p-3">
            <SheetCard className="rounded-[4px] shadow-none">
              <PlanSheet viewBox="20 130 420 350" marks={["notes"]} className="block aspect-[420/350] h-auto w-full" />
            </SheetCard>
          </div>
        </div>

        {/* the panel is cut at the bottom, as a scrolling panel is */}
        <div className="ai-border relative h-[600px] overflow-hidden sm:mx-10 sm:-mt-28 lg:absolute lg:top-0 lg:right-0 lg:m-0 lg:h-[620px] lg:w-[56%] lg:max-w-[420px]">
          <div className="pointer-events-none absolute inset-x-0 bottom-0 z-[2] h-14 bg-gradient-to-t from-white to-transparent" />
          <div className="flex items-center gap-2 border-b border-rule px-4 py-3 text-[14px] text-muted">
            <PanelRight size={18} strokeWidth={1.75} />
            <ChevronLeft size={16} strokeWidth={1.75} className="ml-1" />
            <span>Back to all</span>
            <span className="flex-1" />
            <ChevronLeft size={16} strokeWidth={1.75} className="text-faint" />
            <ChevronRight size={16} strokeWidth={1.75} />
            <span className="tabular-nums">1 of 2</span>
          </div>
          <div className="px-5 pt-4 pb-4">
            <div className="flex items-baseline justify-between gap-3">
              <p className="text-[18px] leading-6 font-semibold text-ink">Office checklist</p>
              <p className="shrink-0 text-[14px] text-muted">13 items</p>
            </div>
            <p className="mt-1.5 text-[14px] leading-[21px] text-muted">Checked by the Company assistant. Look over the results before you act on them.</p>
            <p className="mt-3 inline-flex h-7 items-center gap-1.5 rounded-full bg-ai-soft px-2.5 text-[13px] font-medium text-agent-coordinator-text">
              <Zap size={14} strokeWidth={1.75} />3 agent findings
            </p>
          </div>
          <div className="grid grid-cols-2 border-b border-rule text-[15px]">
            <span className="flex items-center justify-center gap-2 py-3 text-muted">
              <MessageCircle size={18} strokeWidth={1.75} />
              Feedback
            </span>
            <span className="relative flex items-center justify-center gap-2 py-3 font-medium text-ink">
              <ClipboardCheck size={18} strokeWidth={1.75} />
              Checklist
              <span className="absolute inset-x-0 -bottom-px h-0.5 bg-accent" />
            </span>
          </div>
          <ul className="relative">
            <ChecklistRow title="Title block complete" detail="Sheet number, title, revision, scale and date on every sheet." />
            <ChecklistRow title="Wet areas waterproofed" detail="Every wet area notes the waterproofing standard." count={1}>
              <div className="ai-border-thin mt-3 p-4">
                <div className="flex items-center gap-2.5">
                  <AgentAvatar agent={company} size={28} />
                  <div className="min-w-0">
                    <p className="text-[14px] leading-5 font-medium text-ink">{company.name}</p>
                    <p className="text-[12px] leading-4 text-muted">12 Mar 2025</p>
                  </div>
                </div>
                <p className="mt-3 text-[15px] leading-[22px] font-semibold text-ink">{keepWhole("No waterproofing note on A-101")}</p>
                <p className="label-caps mt-2.5">Summary</p>
                <p className="mt-1 text-[14px] leading-[21px] text-ink">The notes do not name a waterproofing standard for the bath. Item 7.3 of your checklist asks for one on every wet area.</p>
                <div className="mt-2 flex justify-end gap-2 text-muted">
                  <ThumbsUp size={18} strokeWidth={1.75} />
                  <ThumbsDown size={18} strokeWidth={1.75} />
                </div>
              </div>
            </ChecklistRow>
            <ChecklistRow title="Smoke alarms located" detail="Smoke alarms shown on every floor, next to bedrooms." />
          </ul>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 5. Cite your own standards
// ---------------------------------------------------------------------------

const PEOPLE: { initials: string; tint: string }[] = [
  { initials: "SD", tint: "#FDE68A" },
  { initials: "AK", tint: "#BFDBFE" },
  { initials: "MT", tint: "#DDD6FE" },
  { initials: "RL", tint: "#FBCFE8" },
];

function RailIcon({ children, active = false }: { children: ReactNode; active?: boolean }) {
  return <span className={cn("flex size-10 items-center justify-center rounded-control", active ? "bg-accent-soft text-accent" : "text-ink")}>{children}</span>;
}

export function KnowledgeComposite() {
  return (
    <div className="relative">
      <Glow style={glowAt("78%", "30%", "40%", "80%")} />
      <div aria-hidden="true" className="relative z-[1] overflow-hidden rounded-float border border-rule bg-white shadow-pop">
        {/* the top bar */}
        <div className="flex h-16 items-center gap-3 border-b border-rule px-4 sm:px-5">
          <p className="hidden min-w-0 flex-1 items-center gap-1.5 truncate text-[15px] text-muted sm:flex">
            Rev B, 12 Mar 2025, 9:12 am
            <ChevronDown size={16} strokeWidth={1.75} />
          </p>
          <span className="flex-1 sm:hidden" />
          <span className="flex -space-x-1.5">
            {PEOPLE.map((p) => (
              <PersonAvatar key={p.initials} initials={p.initials} tint={p.tint} size={32} />
            ))}
          </span>
          <span className="hidden h-9 items-center rounded-control border border-rule-strong px-3 text-[14px] text-ink sm:inline-flex">+3</span>
          <span className="inline-flex h-10 items-center rounded-control bg-ok px-4 text-[15px] font-semibold text-white">Run review</span>
        </div>

        <div className="flex h-[560px] sm:h-[600px]">
          {/* a sliver of the sheet */}
          <div className="relative hidden w-[30%] shrink-0 overflow-hidden border-r border-rule bg-canvas sm:block">
            <PlanSheet viewBox="100 36 230 400" marks={["w3"]} className="absolute inset-0 h-full w-full" />
          </div>

          {/* the knowledge panel */}
          <div className="relative min-w-0 flex-1 overflow-hidden">
            <div className="flex items-center gap-3 border-b border-rule px-5 py-4">
              <PanelRight size={20} strokeWidth={1.75} className="text-muted" />
              <p className="text-[20px] leading-7 font-semibold text-ink sm:text-[22px]">Knowledge</p>
            </div>
            <div className="px-4 pt-5 sm:px-5">
              <p className="label-caps">Lessons learned</p>
              <div className="relative mt-3 overflow-hidden rounded-card border border-rule p-4">
                <div className="flex items-start gap-3">
                  <p className="min-w-0 flex-1 text-[16px] leading-6 font-semibold text-ink">Note the waterproofing standard on wet areas</p>
                  <span className="inline-flex h-6 shrink-0 items-center rounded-full bg-accent-soft px-2.5 text-[13px] font-medium text-accent">New</span>
                  <ChevronDown size={20} strokeWidth={1.75} className="shrink-0 text-muted" />
                </div>
                <p className="mt-2 text-[15px] leading-[22px] text-faint [mask-image:linear-gradient(to_bottom,black,transparent)]">
                  Three reviews in a row found bathrooms without the note, on two different projects.
                </p>
              </div>

              <div className="ai-border mt-4 p-4 shadow-none sm:p-5">
                <div className="flex items-start gap-3">
                  <p className="min-w-0 flex-1 text-[16px] leading-6 font-semibold text-ink">Check the lintel when an opening changes</p>
                  <ChevronUp size={20} strokeWidth={1.75} className="shrink-0 text-muted" />
                </div>
                <p className="mt-2 text-[15px] leading-[24px] text-ink">
                  Issues <Cite>{keepWhole("A-12")}</Cite> and <Cite>{keepWhole("A-19")}</Cite> were both a window widened without its lintel. <Cite>Office standard 4.2</Cite> asks
                  for the structural sheets to be checked whenever an opening changes.
                </p>
                <div className="mt-4 rounded-card bg-surface-2 p-4">
                  <p className="text-[15px] font-medium text-ink">Key takeaways</p>
                  <ul className="mt-2 list-disc space-y-1.5 pl-5 text-[14px] leading-[21px] text-ink marker:text-muted">
                    <li>When an opening changes, check the lintel schedule on the S sheets.</li>
                    <li>Send the engineer a notice with the new size.</li>
                  </ul>
                </div>
              </div>
            </div>
            <div className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-white to-transparent" />
          </div>

          {/* the icon rail */}
          <div className="flex w-14 shrink-0 flex-col items-center gap-2 border-l border-rule py-4 sm:w-16">
            <RailIcon>
              <Zap size={22} strokeWidth={1.75} className="text-ai-from" />
            </RailIcon>
            <RailIcon active>
              <BookOpen size={22} strokeWidth={1.75} />
            </RailIcon>
            <span className="my-1 h-px w-8 bg-rule" />
            <RailIcon>
              <ClipboardCheck size={22} strokeWidth={1.75} />
            </RailIcon>
            <RailIcon>
              <MessageCircle size={22} strokeWidth={1.75} />
            </RailIcon>
            <RailIcon>
              <List size={22} strokeWidth={1.75} />
            </RailIcon>
          </div>
        </div>
      </div>
    </div>
  );
}
