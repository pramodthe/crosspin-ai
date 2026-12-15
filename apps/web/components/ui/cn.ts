/**
 * Class-name helper and fixed interface copy, kept apart from the client
 * components so server components (the landing page) can use them too.
 */

/** Join class names, skipping empty ones. */
export function cn(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

/** The standing notice shown wherever issues are listed (R21.4). */
export const STANDING_NOTICE = "Findings need a person's review. This tool checks presence and consistency; it does not certify compliance.";
