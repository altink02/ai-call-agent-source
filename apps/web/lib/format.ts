/**
 * Presentation helpers.
 *
 * The single rule that matters here: **`null` is not `0`.** This API is explicit that "no data" is
 * `null` (see `LatencyReport.samples`, `DashboardSummary.answer_rate`). Formatting `null` as `0`
 * or `0 %` would turn "we never measured this" into "we measured it and it was zero" — a claim the
 * system cannot support. Every formatter below therefore takes `T | null` and returns an explicit
 * placeholder for the empty case.
 */

import type { Locale } from "./dictionaries";

/** Shown wherever a value is absent. Deliberately a word, not a dash, so it is unambiguous. */
export const EMPTY = "—";

const INTL_LOCALE: Record<Locale, string> = {
  en: "en-GB",
  de: "de-DE",
  sq: "sq-AL",
};

export function formatNumber(
  value: number | null | undefined,
  locale: Locale = "en",
  options: Intl.NumberFormatOptions = {},
): string {
  if (value === null || value === undefined || Number.isNaN(value)) return EMPTY;
  return new Intl.NumberFormat(INTL_LOCALE[locale], options).format(value);
}

export function formatInteger(value: number | null | undefined, locale: Locale = "en"): string {
  return formatNumber(value, locale, { maximumFractionDigits: 0 });
}

/** A ratio in 0..1 rendered as a percentage. `null` stays `null`. */
export function formatPercent(
  ratio: number | null | undefined,
  locale: Locale = "en",
  fractionDigits = 1,
): string {
  if (ratio === null || ratio === undefined || Number.isNaN(ratio)) return EMPTY;
  return new Intl.NumberFormat(INTL_LOCALE[locale], {
    style: "percent",
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  }).format(ratio);
}

/**
 * Milliseconds. Sub-second values keep one decimal so a 250 ms stage is not rounded to "0 s".
 */
export function formatMs(value: number | null | undefined, locale: Locale = "en"): string {
  if (value === null || value === undefined || Number.isNaN(value)) return EMPTY;
  if (value < 1000) return `${formatNumber(value, locale, { maximumFractionDigits: 1 })} ms`;
  return `${formatNumber(value / 1000, locale, { maximumFractionDigits: 2 })} s`;
}

/** A duration in seconds rendered as `m:ss`, or hours when it is long. */
export function formatDuration(
  seconds: number | null | undefined,
  locale: Locale = "en",
): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return EMPTY;
  const total = Math.max(0, Math.round(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) {
    return `${hours} h ${formatNumber(minutes, locale, { minimumIntegerDigits: 2 })} min`;
  }
  return `${minutes}:${formatNumber(secs, locale, { minimumIntegerDigits: 2 })}`;
}

export function formatBytes(bytes: number | null | undefined, locale: Locale = "en"): string {
  if (bytes === null || bytes === undefined || Number.isNaN(bytes)) return EMPTY;
  const units = ["B", "kB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${formatNumber(value, locale, { maximumFractionDigits: unit === 0 ? 0 : 1 })} ${units[unit]}`;
}

/**
 * Money. This API stores cost as integer cents (`external_cost_cents`) specifically so that no
 * floating-point rounding error can appear in a billing figure. The conversion happens once, here,
 * and the currency is configurable because the platform is sold into several jurisdictions.
 */
export function formatCents(
  cents: number | null | undefined,
  locale: Locale = "en",
  currency = "EUR",
): string {
  if (cents === null || cents === undefined || Number.isNaN(cents)) return EMPTY;
  return new Intl.NumberFormat(INTL_LOCALE[locale], {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
  }).format(cents / 100);
}

export function formatDateTime(
  iso: string | null | undefined,
  locale: Locale = "en",
): string {
  if (!iso) return EMPTY;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return EMPTY;
  return new Intl.DateTimeFormat(INTL_LOCALE[locale], {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

export function formatDate(iso: string | null | undefined, locale: Locale = "en"): string {
  if (!iso) return EMPTY;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return EMPTY;
  return new Intl.DateTimeFormat(INTL_LOCALE[locale], { dateStyle: "medium" }).format(date);
}

/** Turn `pii_redacted` into `PII redacted`. Used for enum-ish API values in table headers. */
export function humanise(value: string | null | undefined): string {
  if (!value) return EMPTY;
  const spaced = value.replace(/_/g, " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

/** Truncate a long string for a table cell, keeping the full value available via `title`. */
export function truncate(value: string, max = 80): string {
  if (value.length <= max) return value;
  return `${value.slice(0, max - 1)}…`;
}
