"use client";
/**
 * A sheet's preview for the Sheets list.
 *
 * The real preview is the canvas workstream's `SheetThumbnail` (a cached
 * low-resolution render of the PDF page). It is loaded lazily in the browser;
 * if that code cannot be loaded or throws while drawing, a neutral paper
 * placeholder with the page's proportions is shown instead, so the list
 * works either way.
 */
import dynamic from "next/dynamic";
import { Component, type ComponentType, type ReactNode } from "react";
import type { SheetRevisionOut } from "@/lib/api/types";
import { cn } from "@/components/ui/primitives";

export interface SheetThumbProps {
  revision: SheetRevisionOut;
  /** Width in CSS pixels; the height follows the page's proportions. */
  width: number;
  className?: string;
}

/** The height a preview gets for a width, from the page's proportions (A-series landscape when unknown). */
export function thumbHeight(revision: SheetRevisionOut, width: number): number {
  const ratio = revision.width_pt > 0 && revision.height_pt > 0 ? revision.height_pt / revision.width_pt : Math.SQRT1_2;
  return Math.round(width * ratio);
}

/** Paper with the page's proportions and a faint title block: stands in for the preview. */
export function SheetPlaceholder({ revision, width, className }: SheetThumbProps) {
  return (
    <div aria-hidden className={cn("relative shrink-0 overflow-hidden rounded-control border border-rule bg-white", className)} style={{ width, height: thumbHeight(revision, width) }}>
      <div className="absolute inset-[5%] border border-[#e4e7ec]" />
      <div className="absolute right-[5%] bottom-[5%] h-[16%] w-[24%] border border-[#e4e7ec] bg-white" />
    </div>
  );
}

const CanvasThumbnail = dynamic<SheetThumbProps>(
  () =>
    import("@/components/canvas/SheetThumbnail")
      .then((m) => (m.default ?? m.SheetThumbnail) as ComponentType<SheetThumbProps>)
      // The preview code could not be loaded: keep the placeholder.
      .catch(() => SheetPlaceholder),
  { ssr: false, loading: () => null },
);

class ThumbBoundary extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

/** The preview of one sheet revision, or a paper placeholder while it loads or if it cannot be drawn. */
export function SheetThumb(props: SheetThumbProps) {
  const placeholder = <SheetPlaceholder {...props} />;
  if (props.revision.status === "waiting" || props.revision.status === "reading") return placeholder;
  return (
    <ThumbBoundary fallback={placeholder}>
      <div className="relative shrink-0" style={{ width: props.width, height: thumbHeight(props.revision, props.width) }}>
        {/* The placeholder holds the space until the preview code has loaded and drawn over it. */}
        <div className="absolute inset-0">{placeholder}</div>
        <div className="absolute inset-0">
          <CanvasThumbnail {...props} />
        </div>
      </div>
    </ThumbBoundary>
  );
}
