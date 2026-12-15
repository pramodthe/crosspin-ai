/**
 * Wording for revision changes, kept free of React so it can be tested on
 * its own.
 */
import type { ElementChange } from "@/lib/api/types";

function formatValue(v: unknown): string {
  if (v == null || v === "") return "none";
  return typeof v === "number" ? String(Math.round(v * 10) / 10) : String(v);
}

function attributeName(key: string): string {
  return key.replace(/_mm$/, "").replace(/_/g, " ");
}

/**
 * Describe one element change for the list.
 *
 * Returns:
 *     `what`: the thing that changed, e.g. "Dimension of W3" or "W3 width";
 *     `values`: each changed attribute's old and new value as text, e.g.
 *     [["1200", "1800"]]. `values` is empty for an added or removed element.
 */
export function describeChange(e: ElementChange): { what: string; values: [string, string][] } {
  const attrs = Object.entries(e.changed_attributes ?? {});
  const values = attrs.map(([, [a, b]]) => [formatValue(a), formatValue(b)] as [string, string]);
  // The server's description ends with "old -> new"; the values are shown separately.
  const fromDescription = (e.description ?? "").replace(/[:\s]*\S+\s*->\s*\S+\s*$/, "").trim();
  let what = fromDescription.replace(/_mm\b/g, "").replace(/_/g, " ");
  if (!what) {
    const subject = e.tag ?? e.element_type.replace(/_/g, " ");
    const named = attrs.map(([k]) => attributeName(k)).filter((k) => k !== "value");
    what = `${subject}${named.length ? ` ${named.join(", ")}` : ""}`;
    what = what.charAt(0).toUpperCase() + what.slice(1);
  }
  return { what, values };
}
