"use client";
/**
 * Ask once per browser for the name shown on comments, pins and status
 * changes (R1.7). The same dialog changes it later from the top bar.
 */
import { useState } from "react";
import { useSession } from "@/lib/agui/session-store";
import { Dialog } from "@/components/ui/dialog";
import { Button, Input, Label } from "@/components/ui/primitives";

export function NameDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const current = useSession((s) => s.displayName);
  const setDisplayName = useSession((s) => s.setDisplayName);
  const [name, setName] = useState("");

  return (
    <Dialog
      open={open}
      title={current ? "Change your display name" : "What should we call you?"}
      description="Shown on your comments, pins and status changes. No account needed; it is kept in this browser."
      onClose={onClose}
      dismissable={!!current}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setDisplayName(name.trim() || current || "Guest");
          onClose();
        }}
      >
        <Label htmlFor="display-name">Display name</Label>
        <Input id="display-name" autoComplete="name" placeholder="e.g. Sam Drafter" defaultValue={current} onChange={(e) => setName(e.target.value)} maxLength={60} />
        <div className="mt-5 flex justify-end gap-2">
          {!current ? (
            <Button
              size="md"
              variant="ghost"
              onClick={() => {
                setDisplayName("Guest");
                onClose();
              }}
            >
              Continue as Guest
            </Button>
          ) : (
            <Button size="md" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
          )}
          <Button type="submit" size="md" variant="primary">
            Save name
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
