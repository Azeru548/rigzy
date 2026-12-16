import type { Metadata } from "next";

import "./globals.css";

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
      <body>{children}</body>
    </html>
  );
}
