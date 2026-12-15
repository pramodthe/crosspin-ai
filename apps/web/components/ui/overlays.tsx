"use client";
/**
 * Things that float above the page: tooltips, popovers and menus, plus the
 * icon button (which always carries a tooltip).
 *
 * All of them render into `document.body`, so a panel's scroll area or the
 * canvas cannot clip them. They are placed next to their anchor and kept
 * inside the window. A popover or menu closes on Escape, on a click outside,
 * and returns focus to its trigger.
 */
import {
  cloneElement,
  createContext,
  forwardRef,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactElement,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { Icon } from "./icons";
import { cn } from "./primitives";

export type Side = "top" | "bottom" | "left" | "right";
export type Align = "start" | "center" | "end";

const MARGIN = 8; // keep floating things this far from the window edge

/**
 * Work out where a floating box goes next to its anchor.
 *
 * Args:
 *     anchor: The anchor's box in window coordinates.
 *     size: The floating box's width and height.
 *     side: The preferred side, e.g. "bottom". Flips when there is no room.
 *     align: How to line it up along that side, e.g. "start".
 *     gap: Space between the anchor and the box, e.g. 6.
 *     viewport: The window's width and height.
 *
 * Returns:
 *     The box's left and top in window coordinates, clamped to stay on screen.
 */
export function placeFloating(
  anchor: { left: number; top: number; right: number; bottom: number },
  size: { width: number; height: number },
  side: Side,
  align: Align,
  gap: number,
  viewport: { width: number; height: number },
): { left: number; top: number; side: Side } {
  const room: Record<Side, number> = {
    top: anchor.top - MARGIN,
    bottom: viewport.height - anchor.bottom - MARGIN,
    left: anchor.left - MARGIN,
    right: viewport.width - anchor.right - MARGIN,
  };
  const opposite: Record<Side, Side> = { top: "bottom", bottom: "top", left: "right", right: "left" };
  const vertical = side === "top" || side === "bottom";
  const need = (vertical ? size.height : size.width) + gap;
  let s = side;
  if (room[s] < need && room[opposite[s]] > room[s]) s = opposite[s];

  const anchorW = anchor.right - anchor.left;
  const anchorH = anchor.bottom - anchor.top;
  let left: number;
  let top: number;
  if (s === "top" || s === "bottom") {
    top = s === "bottom" ? anchor.bottom + gap : anchor.top - gap - size.height;
    left = align === "start" ? anchor.left : align === "end" ? anchor.right - size.width : anchor.left + anchorW / 2 - size.width / 2;
  } else {
    left = s === "right" ? anchor.right + gap : anchor.left - gap - size.width;
    top = align === "start" ? anchor.top : align === "end" ? anchor.bottom - size.height : anchor.top + anchorH / 2 - size.height / 2;
  }
  left = Math.max(MARGIN, Math.min(left, viewport.width - size.width - MARGIN));
  top = Math.max(MARGIN, Math.min(top, viewport.height - size.height - MARGIN));
  return { left, top, side: s };
}

function useFloatingPosition(anchorRef: RefObject<HTMLElement | null>, floatingRef: RefObject<HTMLElement | null>, open: boolean, side: Side, align: Align, gap: number) {
  const [style, setStyle] = useState<CSSProperties>({ position: "fixed", left: 0, top: 0, visibility: "hidden" });
  const update = useCallback(() => {
    const a = anchorRef.current;
    const f = floatingRef.current;
    if (!a || !f) return;
    const pos = placeFloating(a.getBoundingClientRect(), { width: f.offsetWidth, height: f.offsetHeight }, side, align, gap, { width: window.innerWidth, height: window.innerHeight });
    setStyle({ position: "fixed", left: Math.round(pos.left), top: Math.round(pos.top), visibility: "visible" });
  }, [anchorRef, floatingRef, side, align, gap]);

  useLayoutEffect(() => {
    if (!open) return;
    update();
    const f = floatingRef.current;
    const ro = typeof ResizeObserver !== "undefined" && f ? new ResizeObserver(update) : null;
    if (ro && f) ro.observe(f);
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [open, update, floatingRef]);
  return style;
}

// ---------------------------------------------------------------------------
// Tooltip
// ---------------------------------------------------------------------------

/**
 * Show a short label next to its child on hover or keyboard focus.
 *
 * Args:
 *     label: The text, e.g. "Issues". Nothing is shown when it is empty.
 *     shortcut: A key hint shown after the label, e.g. "V".
 *     side: Where it appears, e.g. "left" for the right-hand rail.
 *     children: One element that can take mouse and focus handlers.
 */
export function Tooltip({ label, shortcut, side = "bottom", children }: { label: ReactNode; shortcut?: string; side?: Side; children: ReactElement<Record<string, unknown>> }) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLElement | null>(null);
  const tipRef = useRef<HTMLDivElement | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const id = useId();
  const style = useFloatingPosition(anchorRef, tipRef, open, side, "center", 6);

  const show = (delay: number) => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setOpen(true), delay);
  };
  const hide = () => {
    if (timer.current) clearTimeout(timer.current);
    setOpen(false);
  };
  useEffect(() => () => void (timer.current && clearTimeout(timer.current)), []);

  if (!label) return children;
  const props = children.props as Record<string, ((e: unknown) => void) | undefined>;
  const child = cloneElement(children, {
    ref: (el: HTMLElement | null) => {
      anchorRef.current = el;
      const r = (children.props as { ref?: unknown }).ref;
      if (typeof r === "function") r(el);
      else if (r && typeof r === "object") (r as { current: HTMLElement | null }).current = el;
    },
    "aria-describedby": open ? id : undefined,
    onPointerEnter: (e: unknown) => {
      props.onPointerEnter?.(e);
      show(350);
    },
    onPointerLeave: (e: unknown) => {
      props.onPointerLeave?.(e);
      hide();
    },
    onPointerDown: (e: unknown) => {
      props.onPointerDown?.(e);
      hide();
    },
    onFocus: (e: unknown) => {
      props.onFocus?.(e);
      if ((e as { target: Element }).target.matches?.(":focus-visible")) show(0);
    },
    onBlur: (e: unknown) => {
      props.onBlur?.(e);
      hide();
    },
  });

  return (
    <>
      {child}
      {open && typeof document !== "undefined"
        ? createPortal(
            <div ref={tipRef} id={id} role="tooltip" style={style} className="pointer-events-none z-[70] flex max-w-[260px] items-center gap-2 rounded-[8px] bg-ink px-2.5 py-1.5 text-[13px] leading-snug font-medium text-surface shadow-float">
              <span>{label}</span>
              {shortcut ? <kbd className="rounded-[4px] bg-surface/20 px-1 font-sans text-[11px]">{shortcut}</kbd> : null}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}

// ---------------------------------------------------------------------------
// Icon button
// ---------------------------------------------------------------------------

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "aria-label"> {
  /** What the button does, e.g. "Collapse the panel". Shown as the tooltip and read by screen readers. */
  label: string;
  /** Square size in pixels. */
  size?: 28 | 32 | 36 | 40;
  /** Draw it as selected (interface blue). */
  active?: boolean;
  tooltipSide?: Side;
  /** Set false when a tooltip would get in the way, e.g. inside a menu trigger that is already labelled. */
  tooltip?: boolean;
}

const ICON_BUTTON_SIZE = { 28: "size-7", 32: "size-8", 36: "size-9", 40: "size-10" } as const;

/** A square button holding one icon, with a tooltip saying what it does. */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, size = 36, active, tooltipSide = "bottom", tooltip = true, className, children, type = "button", ...rest },
  ref,
) {
  const button = (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      className={cn(
        "relative inline-flex shrink-0 items-center justify-center rounded-control transition-colors duration-100 disabled:cursor-not-allowed disabled:opacity-40",
        ICON_BUTTON_SIZE[size],
        active ? "bg-accent-soft text-accent" : "text-muted hover:bg-sunken hover:text-ink active:bg-rule",
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
  return tooltip ? (
    <Tooltip label={label} side={tooltipSide}>
      {button}
    </Tooltip>
  ) : (
    button
  );
});

// ---------------------------------------------------------------------------
// Popover
// ---------------------------------------------------------------------------

const PopoverContext = createContext<{ close: () => void } | null>(null);

/** The id of the popover a nested popover was opened from, so the outer one stays open. */
const FloatingParentContext = createContext<string | null>(null);

/** True when `target` is inside a popover that was opened (directly or not) from the panel `panelId`. */
function isInsideChildPanel(target: Element, panelId: string): boolean {
  let root = target.closest?.("[data-floating-root]") ?? null;
  while (root) {
    const parent = root.getAttribute("data-floating-parent");
    if (!parent) return false;
    if (parent === panelId) return true;
    root = document.getElementById(parent);
  }
  return false;
}

/** Close the popover or menu this component is inside. Returns a no-op outside one. */
export function usePopoverClose(): () => void {
  return useContext(PopoverContext)?.close ?? (() => {});
}

export interface PopoverProps {
  /** Builds the trigger. Spread `props` on a button; `open` tells you whether it is showing. */
  trigger: (props: { ref: (el: HTMLElement | null) => void; onClick: () => void; "aria-expanded": boolean; "aria-haspopup": "dialog" | "menu" }, open: boolean) => ReactNode;
  children: ReactNode | ((close: () => void) => ReactNode);
  side?: Side;
  align?: Align;
  /** Extra classes for the floating panel, e.g. a width. */
  className?: string;
  /** Screen-reader name for the panel, e.g. "Run review". */
  label?: string;
  role?: "dialog" | "menu";
  onOpenChange?: (open: boolean) => void;
}

/**
 * A panel that opens next to its trigger and closes on Escape or a click outside.
 *
 * Focus moves into the panel when it opens (to the first field or button) and
 * back to the trigger when it closes.
 */
export function Popover({ trigger, children, side = "bottom", align = "start", className, label, role = "dialog", onOpenChange }: PopoverProps) {
  const [open, setOpenState] = useState(false);
  const anchorRef = useRef<HTMLElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const style = useFloatingPosition(anchorRef, panelRef, open, side, align, 6);

  const setOpen = useCallback(
    (next: boolean) => {
      setOpenState(next);
      onOpenChange?.(next);
    },
    [onOpenChange],
  );
  const close = useCallback(() => {
    setOpen(false);
    anchorRef.current?.focus?.();
  }, [setOpen]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const t = e.target as Element;
      if (panelRef.current?.contains(t) || anchorRef.current?.contains(t)) return;
      // A menu opened from inside this popover lives in its own portal: leave this one open.
      if (panelRef.current && isInsideChildPanel(t, panelRef.current.id)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Only the innermost open panel answers Escape.
      const roots = document.querySelectorAll("[data-floating-root]");
      if (roots[roots.length - 1] !== panelRef.current) return;
      e.stopPropagation();
      close();
    };
    document.addEventListener("pointerdown", onDown, true);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("pointerdown", onDown, true);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open, close, setOpen]);

  // Move focus into the panel once it is placed.
  useEffect(() => {
    if (!open) return;
    const panel = panelRef.current;
    if (!panel) return;
    const first = panel.querySelector<HTMLElement>("[data-autofocus]") ?? panel.querySelector<HTMLElement>("[role=menuitem], [role=menuitemradio], input:not([type=hidden]), textarea, button, a[href]");
    (first ?? panel).focus({ preventScroll: true });
  }, [open]);

  const panelId = useId();
  const parentPanel = useContext(FloatingParentContext);

  return (
    <>
      {trigger(
        {
          ref: (el) => {
            anchorRef.current = el;
          },
          onClick: () => setOpen(!open),
          "aria-expanded": open,
          "aria-haspopup": role,
        },
        open,
      )}
      {open && typeof document !== "undefined"
        ? createPortal(
            <PopoverContext.Provider value={{ close }}>
              <FloatingParentContext.Provider value={panelId}>
                <div
                  ref={panelRef}
                  id={panelId}
                  data-floating-root=""
                  data-floating-parent={parentPanel ?? undefined}
                  role={role}
                  aria-label={label}
                  tabIndex={-1}
                  style={style}
                  // Keep clicks and keys inside from reaching React parents (the canvas treats them as its own).
                  onPointerDown={(e) => e.stopPropagation()}
                  onMouseDown={(e) => e.stopPropagation()}
                  onClick={(e) => e.stopPropagation()}
                  onKeyDown={(e) => e.stopPropagation()}
                  onWheel={(e) => e.stopPropagation()}
                  className={cn("drc-pop-in scroll-thin z-[60] max-h-[min(600px,calc(100dvh-16px))] overflow-y-auto rounded-float border border-rule bg-surface text-ink shadow-pop outline-none", className)}
                >
                  {typeof children === "function" ? children(close) : children}
                </div>
              </FloatingParentContext.Provider>
            </PopoverContext.Provider>,
            document.body,
          )
        : null}
    </>
  );
}

// ---------------------------------------------------------------------------
// Menu
// ---------------------------------------------------------------------------

/**
 * A menu of actions that opens from a trigger.
 *
 * Arrow keys move between items, Home and End jump, Enter or Space chooses.
 * Put `MenuItem`, `MenuLabel` and `MenuSeparator` inside.
 */
export function Menu({ trigger, children, side = "bottom", align = "start", className, label }: Omit<PopoverProps, "role" | "children"> & { children: ReactNode }) {
  return (
    <Popover trigger={trigger} side={side} align={align} role="menu" label={label} className={cn("min-w-[220px] p-1.5", className)}>
      <MenuKeys>{children}</MenuKeys>
    </Popover>
  );
}

function MenuKeys({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const onKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).tagName === "INPUT") return;
    const items = Array.from(ref.current?.querySelectorAll<HTMLElement>("[role=menuitem]:not([disabled]), [role=menuitemradio]:not([disabled])") ?? []);
    if (!items.length) return;
    const i = items.indexOf(document.activeElement as HTMLElement);
    let next = -1;
    if (e.key === "ArrowDown") next = (i + 1) % items.length;
    else if (e.key === "ArrowUp") next = (i - 1 + items.length) % items.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = items.length - 1;
    if (next === -1) return;
    e.preventDefault();
    items[next].focus();
  };
  return (
    <div ref={ref} onKeyDown={onKeyDown}>
      {children}
    </div>
  );
}

export interface MenuItemProps {
  children: ReactNode;
  onSelect?: () => void;
  /** A second, quieter line under the label. */
  description?: ReactNode;
  icon?: ReactNode;
  /** Shows a tick: this is the current choice. */
  checked?: boolean;
  tone?: "default" | "danger";
  disabled?: boolean;
  /** Keep the menu open after choosing (for toggles). */
  keepOpen?: boolean;
}

export function MenuItem({ children, onSelect, description, icon, checked, tone = "default", disabled, keepOpen }: MenuItemProps) {
  const close = usePopoverClose();
  return (
    <button
      type="button"
      role={checked === undefined ? "menuitem" : "menuitemradio"}
      aria-checked={checked}
      disabled={disabled}
      onClick={() => {
        if (!keepOpen) close();
        onSelect?.();
      }}
      className={cn(
        "flex min-h-10 w-full items-start gap-3 rounded-[8px] px-2.5 py-2 text-left text-[15px] outline-none transition-colors duration-75 focus-visible:bg-sunken disabled:cursor-not-allowed disabled:opacity-45",
        tone === "danger" ? "text-danger hover:bg-danger-soft focus-visible:bg-danger-soft" : "text-ink hover:bg-sunken",
      )}
    >
      {icon ? <span className="flex size-5 shrink-0 items-center justify-center text-muted [&>svg]:size-[18px]">{icon}</span> : null}
      <span className="min-w-0 flex-1">
        <span className="block leading-5">{children}</span>
        {description ? <span className="mt-0.5 block text-[13px] leading-snug text-muted">{description}</span> : null}
      </span>
      {checked ? <Icon.Check size={16} className="mt-0.5 shrink-0 text-accent" /> : null}
    </button>
  );
}

export function MenuLabel({ children }: { children: ReactNode }) {
  return <div className="label-caps px-2.5 pt-2 pb-1">{children}</div>;
}

export function MenuSeparator() {
  return <div role="separator" className="-mx-1.5 my-1.5 h-px bg-rule" />;
}
