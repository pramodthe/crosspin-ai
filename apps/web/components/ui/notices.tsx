"use client";
/**
 * Shared notices and small pieces of app state shown in the chrome: the
 * standing review notice (R21.4), the model status chip from `/health`, and
 * the colour theme.
 */
import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import { STANDING_NOTICE } from "./cn";
import { cn } from "./primitives";

export { STANDING_NOTICE };

/** The standing notice that findings need a person's review (R21.4): one quiet line. */
export function StandingNotice({ className }: { className?: string }) {
  return <p className={cn("text-[12px] leading-snug text-faint", className)}>{STANDING_NOTICE}</p>;
}

/** Poll the API health: whether it is reachable and which model serves requests. */
export function useHealth() {
  return useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 30_000, retry: 0 });
}

/**
 * Describe the model state for people.
 *
 * Args:
 *     health: The `/health` answer; undefined while loading.
 *     failed: True when the API could not be reached.
 *
 * Returns:
 *     A short label (e.g. "Offline mode"), a tone, and a sentence for the tooltip.
 *     Null while the first answer is still loading.
 */
export function modelStatus(
  health: { llm: "configured" | "offline"; provider?: string; model?: string } | undefined,
  failed: boolean,
): { label: string; tone: "neutral" | "warn" | "danger"; detail: string } | null {
  if (failed) return { label: "API unreachable", tone: "danger", detail: "The browser could not reach the API. Check that it is running." };
  if (!health) return null;
  if (health.llm === "offline") {
    return { label: "Offline mode", tone: "warn", detail: "No model key is set. Lookup checks run; judged checks are recorded as not completed." };
  }
  const model = health.model && health.model !== "auto" ? health.model : null;
  const provider = health.provider ? health.provider.charAt(0).toUpperCase() + health.provider.slice(1) : null;
  return {
    label: model ?? (provider ? `${provider}, auto model` : "Model ready"),
    tone: "neutral",
    detail: `Judged checks and the Coordinator use ${model ?? "the model the provider picks"}${provider ? ` from ${provider}` : ""}.`,
  };
}

export type Theme = "light" | "dark";

/**
 * Read and set the colour theme. The choice is kept in localStorage
 * ("drc.theme") and applied as `data-theme` on the page root.
 *
 * Returns:
 *     The current theme (null until the page has loaded) and a setter.
 */
export function useTheme(): [Theme | null, (theme: Theme) => void] {
  const [theme, setThemeState] = useState<Theme | null>(null);
  useEffect(() => {
    setThemeState(document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light");
  }, []);
  const setTheme = useCallback((next: Theme) => {
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem("drc.theme", next);
    } catch {
      /* storage blocked: the choice lasts for this page */
    }
    setThemeState(next);
  }, []);
  return [theme, setTheme];
}
