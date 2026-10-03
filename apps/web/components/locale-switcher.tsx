"use client";

import { useTransition } from "react";

import { setLocaleAction } from "@/app/actions/session";
import { LOCALE_NAMES, LOCALES, type Locale } from "@/lib/dictionaries";

/**
 * Language switcher for the dashboard (EN / DE / SQ).
 *
 * Writes the choice to a cookie via a Server Action and revalidates the layout, so the whole tree —
 * including the `<html lang>` attribute — re-renders in the new language without a full reload.
 */
export function LocaleSwitcher({ current }: { current: Locale }) {
  const [pending, startTransition] = useTransition();

  return (
    <div
      className="flex items-center gap-0.5 rounded-lg border border-line-subtle bg-surface-overlay p-0.5"
      role="group"
      aria-label="Dashboard language"
    >
      {LOCALES.map((locale) => (
        <button
          key={locale}
          type="button"
          disabled={pending || locale === current}
          aria-pressed={locale === current}
          title={LOCALE_NAMES[locale]}
          onClick={() => {
            startTransition(async () => {
              await setLocaleAction(locale);
            });
          }}
          className={`rounded-md px-2 py-1 text-[11px] font-semibold uppercase transition-colors ${
            locale === current
              ? "bg-accent-soft text-accent"
              : "text-ink-muted hover:bg-surface-hover hover:text-ink-primary"
          } ${pending ? "opacity-60" : ""}`}
        >
          {locale}
        </button>
      ))}
    </div>
  );
}
