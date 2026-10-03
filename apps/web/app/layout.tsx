import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";

import { resolveLocale } from "@/lib/i18n";

import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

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
