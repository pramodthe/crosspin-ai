/**
 * Workspace layout state (docs/ui-redesign-v3.md section 2): whether the
 * right panel is open, which view it shows, its width, and (on narrow
 * screens) whether the drawing or the panel is in view. The open flag and the
 * width are remembered in this browser.
 *
 * There is no left panel any more: sheets are a menu in the top bar and the
 * layers a popover from the tool row.
 */
import { create } from "zustand";
import { readStorage, writeStorage } from "@/lib/agui/session-store";

export type RightView = "review" | "issues" | "checklist" | "inspectors" | "knowledge" | "changes";
/** Every right-panel view, for checking a view named in an address. */
export const RIGHT_VIEWS: RightView[] = ["review", "issues", "checklist", "inspectors", "knowledge", "changes"];
/** The one column shown on a narrow screen: the drawing or the panel. */
export type Column = "canvas" | "panel";

export const RIGHT_MIN = 360;
export const RIGHT_MAX = 640;
export const RIGHT_DEFAULT = 400;
export const RAIL_WIDTH = 56;

const KEY = "drc.layout.v3";

export interface LayoutState {
  rightOpen: boolean;
  rightView: RightView;
  rightWidth: number;
  column: Column;

  /** Read the remembered layout; call once in the browser. */
  load: () => void;
  setRightOpen: (open: boolean) => void;
  /** Show a right-panel view, opening the panel; on a narrow screen it also brings the panel into view. */
  showRight: (view: RightView) => void;
  /** Rail click: the active view's icon collapses the panel, any other icon switches to it. */
  toggleRight: (view: RightView) => void;
  setRightWidth: (width: number, persist?: boolean) => void;
  setColumn: (column: Column) => void;
}

function save(s: Pick<LayoutState, "rightOpen" | "rightWidth">) {
  writeStorage(KEY, JSON.stringify({ rightOpen: s.rightOpen, rightWidth: s.rightWidth }));
}

export const useLayout = create<LayoutState>((set, get) => ({
  rightOpen: true,
  rightView: "review",
  rightWidth: RIGHT_DEFAULT,
  column: "canvas",

  load: () => {
    try {
      const saved = JSON.parse(readStorage(KEY) ?? "null") as Partial<LayoutState> | null;
      if (!saved) return;
      set({
        rightOpen: saved.rightOpen !== false,
        rightWidth: typeof saved.rightWidth === "number" ? Math.min(RIGHT_MAX, Math.max(RIGHT_MIN, saved.rightWidth)) : RIGHT_DEFAULT,
      });
    } catch {
      /* a bad saved value: keep the defaults */
    }
  },
  setRightOpen: (rightOpen) => {
    set({ rightOpen });
    save(get());
  },
  showRight: (rightView) => {
    set({ rightView, rightOpen: true, column: "panel" });
    save(get());
  },
  toggleRight: (view) => {
    const s = get();
    if (s.rightOpen && s.rightView === view) set({ rightOpen: false });
    else set({ rightView: view, rightOpen: true, column: "panel" });
    save(get());
  },
  setRightWidth: (width, persist = false) => {
    set({ rightWidth: Math.min(RIGHT_MAX, Math.max(RIGHT_MIN, Math.round(width))) });
    if (persist) save(get());
  },
  setColumn: (column) => set({ column }),
}));

/** The width at which the drawing and the panel sit side by side (Tailwind's `lg`). */
export const WIDE_QUERY = "(min-width: 1024px)";
