/**
 * Locale cookie name, split out of `lib/i18n.ts` so Client Component error boundaries
 * can read it without pulling in `server-only` (which would be a build error).
 * Keep the value in sync with `LOCALE_COOKIE` in `lib/i18n.ts` — the test in
 * `lib/i18n-cookie.test.ts` asserts they match by reading the source.
 */
export const LOCALE_COOKIE = "aca_locale";
