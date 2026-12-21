import type { Metadata, Viewport } from "next";
// Self-hosted via the `geist` package (next/font/local) rather than next/font/google:
// fetching from fonts.googleapis.com at build time made `next build` depend on reaching
// Google's CDN — it failed outright behind a proxy or offline, for a font we could ship
// in the repo's own dependency tree instead. Same typeface, same CSS variables.
import { GeistMono } from "geist/font/mono";
import { GeistSans } from "geist/font/sans";

import { resolveLocale } from "@/lib/i18n";

import "./globals.css";

const geistSans = GeistSans;
const geistMono = GeistMono;

export const metadata: Metadata = {
  title: "AI Call Agent",
  description: "Self-hosted multilingual voice agent console",
  // The console is an internal tool; it must never be indexed.
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#070b14",
  colorScheme: "dark",
};

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // `lang` is set from the resolved locale so screen readers and hyphenation behave correctly for
  // German and Albanian, not just English.
  const locale = await resolveLocale();

  return (
    <html
      lang={locale}
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full">{children}</body>
    </html>
  );
}
