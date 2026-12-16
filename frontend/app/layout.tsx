import type { Metadata } from "next";

import { SiteChrome } from "@/components/SiteChrome";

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
      <body>
        <SiteChrome>{children}</SiteChrome>
      </body>
    </html>
  );
}
