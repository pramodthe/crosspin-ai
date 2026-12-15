/**
 * Line icons for the canvas chrome.
 *
 * One family: drawn on a 24 x 24 grid and shown at 20 px with a stroke that
 * lands on 1.5 px, round caps and joins, colour from `currentColor`. All are
 * decorative (`aria-hidden`); the button around an icon carries the name.
 */
import type { ReactNode } from "react";
import type { AgentGlyph } from "@/lib/agents/identity";

function Icon({ children, size = 20 }: { children: ReactNode; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      // 24-grid units that come out at 1.5 px whatever the icon's size.
      strokeWidth={(1.5 * 24) / size}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="shrink-0"
    >
      {children}
    </svg>
  );
}

/** An open hand: move around the sheet. */
export const MoveIcon = () => (
  <Icon>
    <path d="M18 11V6a2 2 0 0 0-4 0" />
    <path d="M14 10V4a2 2 0 0 0-4 0v2" />
    <path d="M10 10.5V6a2 2 0 0 0-4 0v8" />
    <path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15" />
  </Icon>
);

/** An arrow pointer: select elements. */
export const SelectIcon = () => (
  <Icon>
    <path d="M4.04 4.69a.5.5 0 0 1 .65-.65l16 6.5a.5.5 0 0 1-.06.95l-6.13 1.58a2 2 0 0 0-1.43 1.43l-1.58 6.13a.5.5 0 0 1-.95.06z" />
  </Icon>
);

/** A ruler: measure a distance. */
export const MeasureIcon = () => (
  <Icon>
    <path d="M21.3 15.3a2.4 2.4 0 0 1 0 3.4l-2.6 2.6a2.4 2.4 0 0 1-3.4 0L2.7 8.7a2.4 2.4 0 0 1 0-3.4l2.6-2.6a2.4 2.4 0 0 1 3.4 0z" />
    <path d="m14.5 12.5 2-2M11.5 9.5l2-2M8.5 6.5l2-2M17.5 15.5l2-2" />
  </Icon>
);

/** A polygon with corner points: measure an area. */
export const AreaIcon = () => (
  <Icon>
    <path d="M5.2 8.6 12.5 4l6.6 5.4-2.4 9.4H7.3z" />
    <g fill="currentColor" stroke="none">
      <circle cx="5.2" cy="8.6" r="1.9" />
      <circle cx="12.5" cy="4" r="1.9" />
      <circle cx="19.1" cy="9.4" r="1.9" />
      <circle cx="16.7" cy="18.8" r="1.9" />
      <circle cx="7.3" cy="18.8" r="1.9" />
    </g>
  </Icon>
);

/** A drop pin: place a note. */
export const PinIcon = () => (
  <Icon>
    <path d="M20 10c0 4.99-5.54 10.19-7.4 11.8a1 1 0 0 1-1.2 0C9.54 20.19 4 14.99 4 10a8 8 0 0 1 16 0" />
    <circle cx="12" cy="10" r="3" />
  </Icon>
);

/** A dimension between two ticks: set the scale from a known distance. */
export const CalibrateIcon = () => (
  <Icon>
    <path d="M3.5 6v12M20.5 6v12" />
    <path d="M7 12h10" />
    <path d="m9.5 9.5-2.5 2.5 2.5 2.5M14.5 9.5l2.5 2.5-2.5 2.5" />
  </Icon>
);

/** A magnet: snap to the drawing's lines. */
export const SnapIcon = () => (
  <Icon>
    <path d="m6 15-4-4 6.75-6.77a7.79 7.79 0 0 1 11 11L13 22l-4-4 6.39-6.36a2.14 2.14 0 0 0-3-3z" />
    <path d="m5 8 4 4M12 15l4 4" />
  </Icon>
);

/** Four corners: fit the sheet in view. */
export const FitIcon = () => (
  <Icon>
    <path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3" />
  </Icon>
);

export const PlusIcon = () => (
  <Icon>
    <path d="M5 12h14M12 5v14" />
  </Icon>
);

export const MinusIcon = () => (
  <Icon>
    <path d="M5 12h14" />
  </Icon>
);

export const CloseIcon = ({ size = 16 }: { size?: number }) => (
  <Icon size={size}>
    <path d="M18 6 6 18M6 6l12 12" />
  </Icon>
);

export const ChevronDownIcon = ({ size = 14 }: { size?: number }) => (
  <Icon size={size}>
    <path d="m6 9 6 6 6-6" />
  </Icon>
);

export const CheckIcon = ({ size = 14 }: { size?: number }) => (
  <Icon size={size}>
    <path d="M20 6 9 17l-5-5" />
  </Icon>
);

/** Two stacked sheets: an overlay of one sheet on another. */
export const OverlayIcon = ({ size = 16 }: { size?: number }) => (
  <Icon size={size}>
    <path d="M13 13.74a2 2 0 0 1-2 0L2.5 8.87a1 1 0 0 1 0-1.74L11 2.26a2 2 0 0 1 2 0l8.5 4.87a1 1 0 0 1 0 1.74z" />
    <path d="m20 14.29 1.5.84a1 1 0 0 1 0 1.74L13 21.74a2 2 0 0 1-2 0l-8.5-4.87a1 1 0 0 1 0-1.74l1.5-.84" />
  </Icon>
);

/** A page with a line through it: no preview. */
export const NoPreviewIcon = ({ size = 20 }: { size?: number }) => (
  <Icon size={size}>
    <path d="M6 3h8l4 4v14H6z" />
    <path d="m9 11 6 6M15 11l-6 6" />
  </Icon>
);

/**
 * Draw an agent's glyph (see `lib/agents/identity.ts`) at a size.
 *
 * Args:
 *     glyph: The path in a 16 x 16 box, filled or stroked.
 *     size: Width and height in px, e.g. 12.
 */
export function GlyphIcon({ glyph, size = 12 }: { glyph: AgentGlyph; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" aria-hidden="true" className="shrink-0">
      {glyph.filled ? (
        <path d={glyph.d} fill="currentColor" />
      ) : (
        <path d={glyph.d} fill="none" stroke="currentColor" strokeWidth={(1.5 * 16) / size} strokeLinecap="round" strokeLinejoin="round" />
      )}
    </svg>
  );
}
