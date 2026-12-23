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
  colorScheme: "light dark",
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
      <body className="min-h-full">
        {/*
          No-flash theme boot (V2 §4): resolves light/dark/system before the first
          frame paints so a server-rendered page never flashes the wrong theme.
          First child of <body> is the proven placement — App Router owns <head>,
          and a React effect would run after the first frame.
        */}
        <script
          dangerouslySetInnerHTML={{
            __html:
              '(function(){try{var t=localStorage.getItem("aca.theme")||"system";' +
              'var d=t==="system"?(window.matchMedia("(prefers-color-scheme: light)").matches?"light":"dark"):t;' +
              'if(d!=="light"&&d!=="dark"){d="dark";}' +
              'document.documentElement.setAttribute("data-theme",d);' +
              'document.documentElement.style.colorScheme=d;}catch(e){}})();',
          }}
        />
        {children}
      </body>
    </html>
  );
}
