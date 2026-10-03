"use server";

/**
 * Session and preference Server Actions.
 *
 * Server Actions are the only place in the App Router where a cookie can be written during a
 * render-adjacent flow, which is why login, logout and the language switch all live here rather
 * than in a Server Component.
 */

import { revalidatePath } from "next/cache";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { describeErrorBody, rawAuthPost, rawCookiePost } from "@/lib/api";
import { isLocale } from "@/lib/dictionaries";
import { LOCALE_COOKIE } from "@/lib/i18n";
import {
  clearSession,
  persistSession,
  readRefreshTokenFromResponse,
} from "@/lib/session";

export interface FormState {
  error: string | null;
  /** Set when the API could not be reached at all, so the UI can give different advice. */
  unreachable: boolean;
}

// Note: a `"use server"` module may only export async functions. A convenience `emptyFormState`
// constant was removed from here because Next.js rejects any non-function export at build time
// ("A 'use server' file can only export async functions, found object"). The forms declare their
// own initial state instead.

/** Validate that a post-login redirect target is internal, preventing an open redirect. */
function safeNext(value: FormDataEntryValue | null): string {
  const raw = typeof value === "string" ? value : "";
  // Only a same-origin absolute path is allowed. `//evil.com` and `https://evil.com` are rejected.
  if (!raw.startsWith("/") || raw.startsWith("//")) return "/";
  return raw;
}

export async function loginAction(
  _previous: FormState,
  formData: FormData,
): Promise<FormState> {
  const email = String(formData.get("email") ?? "").trim();
  const password = String(formData.get("password") ?? "");

  if (!email || !password) {
    return { error: "Enter both an email address and a password.", unreachable: false };
  }

  const response = await rawAuthPost("/auth/login", { email, password });
  if (!response) {
    return { error: "unreachable", unreachable: true };
  }

  if (!response.ok) {
    const body = await response.text();
    return { error: describeErrorBody(body, response.status), unreachable: false };
  }

  const token = (await response.json()) as Parameters<typeof persistSession>[0];
  await persistSession(token, readRefreshTokenFromResponse(response));

  redirect(safeNext(formData.get("next")));
}

export async function setupAction(
  _previous: FormState,
  formData: FormData,
): Promise<FormState> {
  const payload = {
    email: String(formData.get("email") ?? "").trim(),
    password: String(formData.get("password") ?? ""),
    full_name: String(formData.get("full_name") ?? "").trim(),
    organization_name: String(formData.get("organization_name") ?? "").trim(),
    organization_slug: String(formData.get("organization_slug") ?? "").trim(),
    country_code: String(formData.get("country_code") ?? "DE").trim().toUpperCase(),
  };

  const missing = Object.entries(payload).filter(([, value]) => !value);
  if (missing.length > 0) {
    return {
      error: `Missing required field(s): ${missing.map(([key]) => key).join(", ")}.`,
      unreachable: false,
    };
  }

  const response = await rawAuthPost("/auth/setup", payload, 20000);
  if (!response) return { error: "unreachable", unreachable: true };

  if (!response.ok) {
    const body = await response.text();
    return { error: describeErrorBody(body, response.status), unreachable: false };
  }

  const token = (await response.json()) as Parameters<typeof persistSession>[0];
  await persistSession(token, readRefreshTokenFromResponse(response));

  redirect("/");
}

export async function logoutAction(): Promise<void> {
  const store = await cookies();
  const refresh = store.get("aca_rt")?.value;

  // Best-effort server-side revocation. A failure here must not stop the local sign-out: leaving
  // the operator signed in because the API was unreachable would be the worse outcome.
  if (refresh) {
    await rawCookiePost("/auth/logout", `${process.env.API_REFRESH_COOKIE_NAME ?? "aca_refresh"}=${refresh}`);
  }

  await clearSession();
  redirect("/login");
}

export async function setLocaleAction(locale: string): Promise<void> {
  if (!isLocale(locale)) return;

  const store = await cookies();
  store.set(LOCALE_COOKIE, locale, {
    httpOnly: false, // Readable by the client so the switcher can show the active locale.
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: 60 * 60 * 24 * 365,
  });

  revalidatePath("/", "layout");
}
