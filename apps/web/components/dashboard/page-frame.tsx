"use client";
/**
 * The frame shared by the full pages inside the app (workspace home,
 * knowledge, project dashboard; docs/ui-redesign-v3.md): one white scrolling
 * column with the same padding everywhere (40 px top, 24 px gutters, content
 * at most 1200 px wide), one 32 px title row per page, and 22 px section
 * headings below it.
 *
 *     <PageFrame>
 *       <PageTitle title="Dashboard" description="What the reviews found" actions={<TimeRange ... />} />
 *       <SectionHeading title="Projects" />
 *     </PageFrame>
 */
import type { ReactNode } from "react";
import { cn, DISPLAY } from "@/components/ui/primitives";

/** A page's scrolling body under the header. */
export function PageFrame({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className="scroll-thin min-h-0 flex-1 overflow-y-auto bg-paper">
      <div className={cn("mx-auto w-full max-w-[1200px] px-4 pt-8 pb-20 sm:px-6 sm:pt-10", className)}>{children}</div>
    </div>
  );
}

/**
 * The one title row of a page: a 32 px title, one muted line under it, and
 * the page's actions on the right (they drop under the title on a narrow
 * screen).
 */
export function PageTitle({ title, description, actions, className }: { title: ReactNode; description?: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <div className={cn("flex flex-wrap items-end justify-between gap-x-6 gap-y-4", className)}>
      <div className="min-w-0 flex-1 basis-[320px]">
        <h1 className="text-[28px] leading-[1.15] font-semibold tracking-[-0.02em] text-ink [overflow-wrap:anywhere] sm:text-[32px]">{title}</h1>
        {description ? <p className="mt-2 max-w-[68ch] text-[16px] leading-relaxed text-muted [overflow-wrap:anywhere]">{description}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

/** A heading for a section of a page: 22 px, an optional muted line, actions on the right. */
export function SectionHeading({ title, description, actions, id, className }: { title: ReactNode; description?: ReactNode; actions?: ReactNode; id?: string; className?: string }) {
  return (
    <div className={cn("flex flex-wrap items-end justify-between gap-x-4 gap-y-3", className)}>
      <div className="min-w-0 flex-1 basis-[260px]">
        <h2 id={id} className={cn(DISPLAY, "text-[22px] leading-7 text-ink")}>
          {title}
        </h2>
        {description ? <p className="mt-1 text-[16px] leading-snug text-muted">{description}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}
