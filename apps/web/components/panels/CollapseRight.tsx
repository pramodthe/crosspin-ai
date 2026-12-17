"use client";
/**
 * The panel icon at the top left of a right-panel view, as in references 4
 * and 5: it folds the panel away to its icon rail. On a narrow screen there is
 * nothing to fold to, so it hides.
 */
import { Icon } from "@/components/ui/icons";
import { IconButton } from "@/components/ui/overlays";
import { useLayout } from "./layout-store";

export function CollapseRight() {
  const setRightOpen = useLayout((s) => s.setRightOpen);
  return (
    <span className="-ml-1.5 hidden lg:inline-flex">
      <IconButton label="Fold the panel away" size={28} onClick={() => setRightOpen(false)}>
        <Icon.PanelRight size={16} />
      </IconButton>
    </span>
  );
}
