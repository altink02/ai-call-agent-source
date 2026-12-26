"use client";

import { ErrorBoundaryBody } from "@/components/error-boundary";
import { LOCALE_COOKIE } from "@/lib/i18n-cookie";
import { isLocale, type Locale } from "@/lib/dictionaries";

/** Boundary for the public group (login, root redirect). */
export default function PublicError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return <ErrorBoundaryBody locale={clientLocale()} digest={error.digest} reset={reset} />;
}

function clientLocale(): Locale {
  if (typeof document === "undefined") return "en";
  const match = document.cookie.match(new RegExp(`(?:^|; )${LOCALE_COOKIE}=([^;]*)`));
  return isLocale(match?.[1]) ? (match[1] as Locale) : "en";
}
