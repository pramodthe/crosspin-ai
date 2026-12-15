"use client";
/**
 * Small floating cards used by the canvas tools: the pin form, the
 * calibration input, the measurement result with Keep, a kept measurement's
 * popover, and the hint and message cards shown at the top of the canvas.
 *
 * All are `rounded-card` surfaces with `shadow-float`; they sit over the
 * drawing and never dock.
 */
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { Point } from "@/lib/api/types";
import { CloseIcon } from "./CanvasIcons";
import { BTN_DANGER, BTN_GHOST, BTN_PRIMARY, FIELD, FLOAT_CARD, cx } from "./ui";

/** Place a card next to a screen point, kept inside the canvas and clear of the pills at its edges. */
function anchored(screen: Point, size: [number, number], card: [number, number]): CSSProperties {
  const x = Math.min(Math.max(12, screen[0] + 16), Math.max(12, size[0] - card[0] - 12));
  const y = Math.min(Math.max(64, screen[1] + 16), Math.max(64, size[1] - card[1] - 68));
  return { position: "absolute", left: x, top: y, width: card[0] };
}

function errorText(err: unknown): string {
  return err instanceof Error && err.message ? err.message : "Something went wrong. Try again.";
}

function CardTitle({ children }: { children: ReactNode }) {
  return <p className="text-[15px] font-semibold leading-tight text-ink">{children}</p>;
}

export function PinForm({
  screen,
  canvasSize,
  onSubmit,
  onCancel,
}: {
  screen: Point;
  canvasSize: [number, number];
  onSubmit: (title: string, note: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.focus(), []);

  const submit = async () => {
    if (!title.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await onSubmit(title.trim(), note.trim());
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };

  return (
    <form
      className={cx(FLOAT_CARD, "drc-pop-in z-20 select-text p-4")}
      style={anchored(screen, canvasSize, [288, 236])}
      aria-label="New pin"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onCancel();
        }
      }}
    >
      <CardTitle>New pin</CardTitle>
      <label className="mt-3 block text-[11.5px] text-muted" htmlFor="drc-pin-title">
        Title
      </label>
      <input id="drc-pin-title" ref={ref} className={cx(FIELD, "mt-1 h-9")} placeholder="Check the sill height" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} />
      <label className="mt-2.5 block text-[11.5px] text-muted" htmlFor="drc-pin-note">
        Note (optional)
      </label>
      <textarea id="drc-pin-note" className={cx(FIELD, "mt-1 h-[68px] resize-none py-2")} value={note} onChange={(e) => setNote(e.target.value)} maxLength={4000} />
      {error ? <p className="mt-2 text-[12.5px] text-danger">{error}</p> : null}
      <div className="mt-3 flex justify-end gap-1.5">
        <button type="button" className={BTN_GHOST} onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className={BTN_PRIMARY} disabled={!title.trim() || busy}>
          {busy ? "Placing…" : "Place pin"}
        </button>
      </div>
    </form>
  );
}

export function CalibrateForm({
  screen,
  canvasSize,
  parse,
  onSubmit,
  onCancel,
}: {
  screen: Point;
  canvasSize: [number, number];
  parse: (text: string) => number | null;
  onSubmit: (distanceMm: number) => Promise<void>;
  onCancel: () => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.focus(), []);
  const value = parse(text);

  const submit = async () => {
    if (value === null || busy) return;
    setBusy(true);
    setError(null);
    try {
      await onSubmit(value);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };

  return (
    <form
      className={cx(FLOAT_CARD, "drc-pop-in z-20 select-text p-4")}
      style={anchored(screen, canvasSize, [272, 176])}
      aria-label="Set the scale"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onCancel();
        }
      }}
    >
      <CardTitle>Set the scale</CardTitle>
      <label className="mt-1 block text-[12.5px] text-muted" htmlFor="drc-calibrate-distance">
        Real distance between the two points
      </label>
      <div className="relative mt-2.5">
        <input id="drc-calibrate-distance" ref={ref} className={cx(FIELD, "h-9 pr-11 tabular-nums")} inputMode="decimal" placeholder="4500" value={text} onChange={(e) => setText(e.target.value)} />
        <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-[12.5px] text-faint">mm</span>
      </div>
      {text && value === null ? <p className="mt-2 text-[12.5px] text-danger">Type a distance, such as 4500 or 4.5 m.</p> : null}
      {error ? <p className="mt-2 text-[12.5px] text-danger">{error}</p> : null}
      <div className="mt-3 flex justify-end gap-1.5">
        <button type="button" className={BTN_GHOST} onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className={BTN_PRIMARY} disabled={value === null || busy}>
          {busy ? "Setting…" : "Set scale"}
        </button>
      </div>
    </form>
  );
}

/** The result of the measurement just taken, with Keep. Sits in the message stack at the top of the canvas. */
export function MeasureCard({
  label,
  sublabel,
  canKeep,
  onKeep,
  onClear,
}: {
  label: string;
  sublabel: string | null;
  canKeep: boolean;
  onKeep: () => Promise<void>;
  onClear: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <div className={cx(FLOAT_CARD, "drc-pop-in flex items-center gap-3 py-2 pl-4 pr-2")} role="status">
      <div className="min-w-0">
        <p className="text-[15px] font-semibold leading-tight tabular-nums text-ink">{label}</p>
        {sublabel ? <p className="mt-0.5 text-[11.5px] tabular-nums text-muted">{sublabel}</p> : null}
        {error ? <p className="mt-0.5 text-[11.5px] text-danger">{error}</p> : null}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {canKeep ? (
          <button
            type="button"
            className={BTN_PRIMARY}
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setError(null);
              try {
                await onKeep();
              } catch (err) {
                setError(errorText(err));
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy ? "Keeping…" : "Keep"}
          </button>
        ) : null}
        <button type="button" className="flex size-8 items-center justify-center rounded-control text-muted transition-colors hover:bg-sunken hover:text-ink" onClick={onClear} aria-label="Clear the measurement">
          <CloseIcon />
        </button>
      </div>
    </div>
  );
}

export function MeasurementPopover({
  screen,
  canvasSize,
  label,
  detail,
  onDelete,
  onClose,
}: {
  screen: Point;
  canvasSize: [number, number];
  label: string;
  detail: string;
  onDelete: () => Promise<void>;
  onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <div
      className={cx(FLOAT_CARD, "drc-pop-in z-20 select-text p-4")}
      style={anchored(screen, canvasSize, [248, 128])}
      role="dialog"
      aria-label="Kept measurement"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onClose();
        }
      }}
    >
      <p className="text-[15px] font-semibold leading-tight tabular-nums text-ink">{label}</p>
      <p className="mt-1 text-[12.5px] text-muted">{detail}</p>
      {error ? <p className="mt-2 text-[12.5px] text-danger">{error}</p> : null}
      <div className="mt-3 flex justify-end gap-1.5">
        <button type="button" className={BTN_GHOST} onClick={onClose}>
          Close
        </button>
        <button
          type="button"
          className={BTN_DANGER}
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              await onDelete();
            } catch (err) {
              setError(errorText(err));
              setBusy(false);
            }
          }}
        >
          {busy ? "Deleting…" : "Delete"}
        </button>
      </div>
    </div>
  );
}

/** One line on how to use the active tool: its icon, its name and what to do. */
export function ToolHint({ icon, name, children }: { icon: ReactNode; name: string; children: ReactNode }) {
  return (
    <div className={cx(FLOAT_CARD, "flex max-w-full items-center gap-2.5 py-2 pl-3 pr-4 text-[12.5px] text-muted")} role="status">
      <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent">{icon}</span>
      <span className="min-w-0">
        <span className="font-semibold text-ink">{name}</span>
        <span className="mx-1.5 text-faint">·</span>
        {children}
      </span>
    </div>
  );
}

/** A message card for the top of the canvas: plain, a warning, or an error. */
export function Banner({ tone = "info", children, onClose }: { tone?: "info" | "warn" | "error"; children: ReactNode; onClose?: () => void }) {
  const colours = {
    info: "bg-surface text-ink",
    warn: "bg-warn-soft text-warn",
    error: "bg-danger-soft text-danger",
  }[tone];
  return (
    <div className={cx("pointer-events-auto flex max-w-full items-start gap-2 rounded-card py-2.5 pl-4 text-[12.5px] shadow-float", onClose ? "pr-2" : "pr-4", colours)} role={tone === "error" ? "alert" : "status"}>
      <div className="min-w-0 flex-1 leading-relaxed">{children}</div>
      {onClose ? (
        <button type="button" onClick={onClose} className="-my-0.5 flex size-7 shrink-0 items-center justify-center rounded-control opacity-70 transition-opacity hover:opacity-100" aria-label="Dismiss">
          <CloseIcon size={14} />
        </button>
      ) : null}
    </div>
  );
}
