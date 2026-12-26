/**
 * Locale resolution for the dashboard.
 *
 * Resolution order:
 *   1. the `aca_locale` cookie (set by the language switcher),
 *   2. the `Accept-Language` request header,
 *   3. English.
 *
 * A cookie is used rather than a `/[locale]` route segment because the dashboard is a single-tenant
 * operations console with one operator: a locale prefix would add a redirect layer and duplicate
 * every route for no operational benefit. The chosen locale is also written back to the user's
 * profile by the switcher, so the API's own outbound voice language and the dashboard agree.
 */

import "server-only";

import { cookies, headers } from "next/headers";

import {
  type Locale,
  type Translator,
  localeFromAcceptLanguage,
  isLocale,
  translator,
} from "./dictionaries";

export { LOCALE_COOKIE } from "./i18n-cookie";
import { LOCALE_COOKIE } from "./i18n-cookie";

export async function resolveLocale(): Promise<Locale> {
  const store = await cookies();
  const fromCookie = store.get(LOCALE_COOKIE)?.value;
  if (isLocale(fromCookie)) return fromCookie;

  const headerStore = await headers();
  return localeFromAcceptLanguage(headerStore.get("accept-language"));
}

export async function getTranslator(): Promise<{ locale: Locale; t: Translator }> {
  const locale = await resolveLocale();
  return { locale, t: translator(locale) };
}

export { LOCALES, LOCALE_NAMES, type Locale, type Translator } from "./dictionaries";
