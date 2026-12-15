"use client";
/**
 * Follow a CSS media query from React.
 */
import { useSyncExternalStore } from "react";

/**
 * Return whether a media query matches now, and re-render when that changes.
 *
 * Args:
 *     query: A CSS media query, e.g. "(min-width: 1024px)".
 *     serverValue: What to assume before the browser has loaded, e.g. true.
 */
export function useMediaQuery(query: string, serverValue = true): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const mq = window.matchMedia(query);
      mq.addEventListener("change", onChange);
      return () => mq.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
    () => serverValue,
  );
}
