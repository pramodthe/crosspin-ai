"use client";
/**
 * The navigation bar of the pages outside the app: the logo, Features,
 * Pricing and Docs, then Log in and a blue Start free. Someone already signed
 * in sees "Open workspace" instead of the two account actions.
 *
 * Below 768 px the three page links fold into a menu button.
 */
import { Menu, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useState } from "react";
import { BrandMark } from "@/components/brand/BrandMark";
import { API_BASE } from "@/lib/api/client";
import { NavAccount } from "./NavAccount";
import { marketingButton } from "./buttons";
import { useMarketingSession } from "./session";

const LINKS: { label: string; href: string; external?: boolean }[] = [
  { label: "Features", href: "/#features" },
  { label: "Pricing", href: "/pricing" },
  { label: "Docs", href: `${API_BASE}/docs`, external: true },
];

const NAV_LINK = "rounded-control px-3 py-2 text-[15px] font-medium text-muted transition-colors hover:text-ink";

function NavLink({ link, className }: { link: (typeof LINKS)[number]; className?: string }) {
  return link.external ? (
    <a href={link.href} target="_blank" rel="noreferrer" className={className}>
      {link.label}
    </a>
  ) : (
    <Link href={link.href} className={className}>
      {link.label}
    </Link>
  );
}

export function MarketingNav() {
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const signedIn = useMarketingSession().status === "signed-in";

  // Close the small-screen menu with Escape.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <header className="sticky top-0 z-40 border-b border-rule/70 bg-white/85 backdrop-blur-md">
      <div className="mx-auto flex h-16 max-w-[1200px] items-center gap-2 px-4 sm:h-[72px] sm:px-8">
        <Link href="/" className="mr-auto flex items-center gap-2.5 rounded-control" aria-label="Design Review Canvas, home">
          <BrandMark size={28} />
          <span className="hidden text-[17px] font-semibold tracking-[-0.01em] whitespace-nowrap text-ink min-[400px]:inline">Design Review Canvas</span>
        </Link>

        <nav aria-label="Main" className="mr-4 hidden items-center gap-1 md:flex">
          {LINKS.map((l) => (
            <NavLink key={l.label} link={l} className={NAV_LINK} />
          ))}
        </nav>

        <NavAccount />

        <button
          type="button"
          className={marketingButton("quiet", "sm", "w-9 px-0 md:hidden")}
          aria-expanded={open}
          aria-controls={menuId}
          aria-label={open ? "Close menu" : "Open menu"}
          onClick={() => setOpen((o) => !o)}
        >
          {open ? <X size={20} strokeWidth={1.75} /> : <Menu size={20} strokeWidth={1.75} />}
        </button>
      </div>

      {open ? (
        <nav id={menuId} aria-label="Main" className="drc-pop-in border-t border-rule bg-white px-4 pt-2 pb-4 md:hidden">
          <ul>
            {LINKS.map((l) => (
              <li key={l.label}>
                <NavLink link={l} className="block rounded-control px-2 py-3 text-[16px] font-medium text-ink hover:bg-surface-2" />
              </li>
            ))}
            {signedIn ? null : (
              <li>
                <Link href="/login" className="block rounded-control px-2 py-3 text-[16px] font-medium text-ink hover:bg-surface-2">
                  Log in
                </Link>
              </li>
            )}
          </ul>
        </nav>
      ) : null}
    </header>
  );
}
