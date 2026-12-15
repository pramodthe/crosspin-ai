/**
 * The product's mark and wordmark (docs/ui-redesign-v3.md section 1).
 *
 * The mark is two drawing sheets laid over each other, white on the
 * violet-to-blue AI gradient: tracing paper over a plan, which is what a
 * review and an overlay both are. The front sheet carries a small tick in its
 * title block. It reads on white, on ink and on the gradient's own colours, so
 * it needs no background of its own.
 *
 * Use `<BrandMark size={24} />` in a header, `<Wordmark />` where the name is
 * written out. Both are decorative unless given a label.
 */
import { useId, type CSSProperties } from "react";
import { cn } from "@/components/ui/cn";

export interface BrandMarkProps {
  /** Width and height in CSS pixels, e.g. 28 in the marketing nav, 16 in a button. */
  size?: number;
  /** No longer used: the mark has its own background. Kept so older callers compile. */
  gap?: string;
  /** Read by screen readers. Leave out when the name is written next to the mark. */
  label?: string;
  className?: string;
  style?: CSSProperties;
}

/** The two-sheet mark on its gradient tile. */
export function BrandMark({ size = 24, label, className, style }: BrandMarkProps) {
  // Each mark on a page needs its own gradient id.
  const id = useId().replace(/:/g, "");
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      focusable="false"
      className={cn("shrink-0", className)}
      style={style}
    >
      <defs>
        <linearGradient id={`${id}-g`} x1="2" y1="0" x2="22" y2="24" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#A855F7" />
          <stop offset="1" stopColor="#3B82F6" />
        </linearGradient>
      </defs>
      <rect width="24" height="24" rx="7" fill={`url(#${id}-g)`} />
      {/* the sheet behind, as tracing paper */}
      <rect x="4.25" y="5.25" width="11.5" height="8.5" rx="1.4" fill="#fff" fillOpacity="0.5" />
      {/* the front sheet and its title block with a tick */}
      <rect x="8.25" y="10.25" width="11.5" height="8.5" rx="1.4" fill="#fff" />
      <path d="M13.6 15.1l1.35 1.35 2.6-2.75" fill="none" stroke="#5B6CF6" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** The mark with the product's name. */
export function Wordmark({ size = 24, className, textClassName }: { size?: number; className?: string; textClassName?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <BrandMark size={size} />
      <span className={cn("text-[17px] leading-none font-semibold tracking-[-0.01em] whitespace-nowrap text-ink", textClassName)}>Design Review Canvas</span>
    </span>
  );
}
