"use client";
/**
 * The prompt box at the bottom of the Review tab (reference 1): large text
 * that grows with what is typed, an info mark that says how the agents read
 * the request, and a round blue send button that becomes a stop button while
 * the agents are working (R11.8). Enter sends; Shift+Enter adds a line.
 */
import { useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { Icon } from "@/components/ui/icons";
import { Tooltip } from "@/components/ui/overlays";
import { cn } from "@/components/ui/primitives";

export function Composer({ running, onSend, onStop }: { running: boolean; onSend: (text: string) => void; onStop: () => void }) {
  const [draft, setDraft] = useState("");
  const field = useRef<HTMLTextAreaElement>(null);

  // Grow with the text, up to a few lines.
  useLayoutEffect(() => {
    const el = field.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }, [draft]);

  const submit = () => {
    const text = draft.trim();
    if (!text || running) return;
    setDraft("");
    onSend(text);
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <form
      className="flex items-end gap-2 rounded-card border border-rule bg-surface py-3 pr-3 pl-4 shadow-[0_1px_2px_rgb(17_24_39/0.04)] transition-[border-color,box-shadow] focus-within:border-accent/50 focus-within:shadow-[0_0_0_4px_rgb(37_99_235/0.08)]"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <textarea
        ref={field}
        aria-label="Message the agents"
        rows={2}
        placeholder={running ? "The agents are working…" : "Ask the agents, e.g. Is D4 in the door schedule?"}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={onKey}
        className="scroll-thin min-h-[52px] min-w-0 flex-1 resize-none bg-transparent py-0.5 text-[17px] leading-[26px] text-ink outline-none placeholder:text-faint"
      />
      <Tooltip label="The Coordinator reads what you have selected on the sheet, so “this window” means the one you picked. Agents find and flag; a person decides." side="top">
        <span tabIndex={0} aria-label="How the agents read your request" className="mb-2 flex size-6 shrink-0 cursor-help items-center justify-center rounded-full text-faint transition-colors hover:text-muted">
          <Icon.Info size={20} />
        </span>
      </Tooltip>
      {running ? (
        <Tooltip label="Stop" side="top">
          <button type="button" aria-label="Stop the agents" onClick={onStop} className="flex size-10 shrink-0 items-center justify-center rounded-full bg-ink text-surface transition-colors hover:bg-ink/85">
            <Icon.Stop size={14} />
          </button>
        </Tooltip>
      ) : (
        <Tooltip label="Send" shortcut="Enter" side="top">
          <button
            type="submit"
            aria-label="Send"
            disabled={!draft.trim()}
            className={cn("flex size-10 shrink-0 items-center justify-center rounded-full transition-colors", draft.trim() ? "bg-accent text-white hover:bg-accent-hover" : "cursor-not-allowed bg-accent/35 text-white")}
          >
            <Icon.ArrowUp size={20} strokeWidth={2.25} />
          </button>
        </Tooltip>
      )}
    </form>
  );
}
