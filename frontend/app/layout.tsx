import type { Metadata } from "next";
import Link from "next/link";

import { BrandMark } from "@/components/BrandMark";
import { Tooltip } from "@/components/Tooltip";

import "./globals.css";
import styles from "./layout.module.css";

export const metadata: Metadata = {
  title: {
    default: "Rigzy — Less hype. More evidence.",
    template: "%s — Rigzy",
  },
  description:
    "Rigzy is evidence-based Solana token launch intelligence. It finds the canonical launch pool, measures price and activity from the launch hour, and compares each token with launches at the same stage.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className={styles.header}>
          <div className={`shell ${styles.inner}`}>
            <Link href="/" className={styles.brand} aria-label="Rigzy home">
              <BrandMark size={32} />
              <span className={styles.brandText}>
                Rigzy
                <small>Launch intelligence</small>
              </span>
            </Link>
            <nav className={styles.nav} aria-label="Primary">
              <Tooltip label="Three steps: find the pool, measure it, compare it">
                <Link href="/#how-it-works" title="Three steps: find the pool, measure it, compare it">How it works</Link>
              </Tooltip>
              <Tooltip label="See how a token ranks against launches at the same age">
                <Link href="/#benchmarking" title="See how a token ranks against launches at the same age">Benchmarking</Link>
              </Tooltip>
              <Tooltip label="What Rigzy measures, and what it never invents">
                <Link href="/#methodology" title="What Rigzy measures, and what it never invents">Methodology</Link>
              </Tooltip>
            </nav>
            <Link href="/#analyse" className={styles.headerCta} title="Analyse a token (opens the mint search)">
              Analyse a token
            </Link>
          </div>
        </header>
        {children}
        <footer className={styles.footer}>
          <div className={`shell ${styles.footerInner}`}>
            <div className={styles.footerBrand}>
              <span className={styles.footerLogo}>
                <BrandMark size={28} />
                Rigzy
              </span>
              <p>Less hype. More evidence.</p>
              <p>
                Measured from on-chain OHLCV candles. No back-filled liquidity history, no wallet,
                no price predictions.
              </p>
            </div>
            <nav className={styles.footerNav} aria-label="Footer">
              <h2>Product</h2>
              <Link href="/#analyse">Analyse a token</Link>
              <Link href="/#how-it-works">How it works</Link>
              <Link href="/#methodology">Methodology</Link>
            </nav>
            <div className={styles.footerNote}>
              <h2>Data promise</h2>
              <p>A status is not a zero. Missing candles are reported as gaps with a reason.</p>
              <p>Every value shows its status, sample size and observation time.</p>
            </div>
          </div>
        </footer>
      </body>
    </html>
  );
}
