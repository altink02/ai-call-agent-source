"use client";

import { ErrorBoundaryBody } from "@/components/error-boundary";
import { LOCALE_COOKIE } from "@/lib/i18n-cookie";
import { isLocale, type Locale } from "@/lib/dictionaries";

/**
 * Boundary for every authenticated route. Before Phase 1 this file did not exist:
 * an exception in any Server Component became HTTP 500 + React digest #441 with
 * no actionable message.
 */
export default function AppError({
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
