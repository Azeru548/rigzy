import type { Metadata } from "next";
import Link from "next/link";

import "./globals.css";
import styles from "./layout.module.css";

export const metadata: Metadata = {
  title: {
    default: "Rigzy — Less hype. More evidence.",
    template: "%s — Rigzy",
  },
  description:
    "Rigzy measures Solana token launches from candle data and compares each one with launches of the same launch period and pool type.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className={styles.header}>
          <div className={`shell ${styles.inner}`}>
            <Link href="/" className={styles.brand}>
              Rigzy
              <small>Launch intelligence</small>
            </Link>
            <span className={styles.tagline}>Less hype. More evidence.</span>
            <span className={styles.headerMeta}>Solana · On-chain candles</span>
          </div>
        </header>
        {children}
        <footer className={styles.footer}>
          <div className={`shell ${styles.footerInner}`}>
            <p>
              Measured from on-chain OHLCV candles. No back-filled liquidity history, no wallet,
              no price predictions.
            </p>
            <p className={styles.footerNote}>
              A status is not a zero. Missing candles are reported as gaps.
            </p>
          </div>
        </footer>
      </body>
    </html>
  );
}
