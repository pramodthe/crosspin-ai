/**
 * Colours for things drawn on the sheet itself.
 *
 * The paper stays white in both themes (it is a drawing), so marks on it use
 * the light-theme token values from `app/globals.css` and do not change with
 * the theme. Chrome around the sheet uses the Tailwind token classes instead.
 */
export const PAPER = {
  /** Interface blue: selection, the measure and calibrate tools, snapping. */
  accent: "#2f6bff",
  ok: "#12855a",
  danger: "#d12d2d",
  warn: "#a15c00",
  /** Resolved issues and other things that have stepped back. */
  faint: "#8d95a3",
  ink: "#15171c",
  white: "#ffffff",
} as const;

/** Tints for the two sheets of an overlay: base, then the sheet laid over it. */
export const OVERLAY_TINTS: [string, string] = ["#2f6bff", "#d12d2d"];
