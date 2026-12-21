"use client";

import { ErrorBoundaryBody } from "@/components/error-boundary";
import { LOCALE_COOKIE } from "@/lib/i18n-cookie";
import { isLocale, type Locale } from "@/lib/dictionaries";

/**
 * Last-resort boundary: must render its own <html>/<body> because the root layout
 * is above it and its own render already failed.
 */
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <html lang="en">
      <body style={{ margin: 0, padding: "2rem", fontFamily: "system-ui, sans-serif" }}>
        <ErrorBoundaryBody
          locale={clientLocale()}
          digest={error.digest}
          reset={reset}
          isGlobal
        />
      </body>
    </html>
  );
}

function clientLocale(): Locale {
  if (typeof document === "undefined") return "en";
  const match = document.cookie.match(new RegExp(`(?:^|; )${LOCALE_COOKIE}=([^;]*)`));
  return isLocale(match?.[1]) ? (match[1] as Locale) : "en";
}
