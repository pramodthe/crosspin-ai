/**
 * The footer of the pages outside the app: the wordmark, the links, the note
 * that the demo house is made up, and the standing notice about findings.
 */
import Link from "next/link";
import { Wordmark } from "@/components/brand/BrandMark";
import { STANDING_NOTICE } from "@/components/ui/cn";
import { API_BASE } from "@/lib/api/client";

const LINK = "rounded-[4px] text-[15px] text-muted transition-colors hover:text-ink";

export function MarketingFooter() {
  return (
    <footer className="border-t border-rule bg-surface">
      <div className="mx-auto grid max-w-[1200px] grid-cols-2 gap-10 px-4 py-14 sm:px-8 md:grid-cols-[minmax(0,1fr)_auto_auto] md:gap-16">
        <div className="col-span-2 max-w-[46ch] md:col-span-1">
          <Wordmark size={26} textClassName="text-[16px]" />
          <p className="mt-2 text-[14px] leading-[22px] text-muted">Where your team and AI agents review drawings together.</p>
          <p className="mt-4 text-[14px] leading-[22px] text-muted">
            12 Example Street, Sampleton, its practice and its engineer are made up for the demo. The errors in its drawings are planted.
          </p>
          <p className="mt-2 text-[14px] leading-[22px] text-muted">{STANDING_NOTICE}</p>
        </div>
        <nav aria-label="Product">
          <p className="text-[14px] font-semibold text-ink">Product</p>
          <ul className="mt-3 space-y-2.5">
            <li>
              <Link href="/#features" className={LINK}>
                Features
              </Link>
            </li>
            <li>
              <Link href="/pricing" className={LINK}>
                Pricing
              </Link>
            </li>
            <li>
              <a href={`${API_BASE}/docs`} target="_blank" rel="noreferrer" className={LINK}>
                Docs
              </a>
            </li>
          </ul>
        </nav>
        <nav aria-label="Account">
          <p className="text-[14px] font-semibold text-ink">Account</p>
          <ul className="mt-3 space-y-2.5">
            <li>
              <Link href="/login" className={LINK}>
                Log in
              </Link>
            </li>
            <li>
              <Link href="/signup" className={LINK}>
                Start free
              </Link>
            </li>
          </ul>
        </nav>
      </div>
    </footer>
  );
}
