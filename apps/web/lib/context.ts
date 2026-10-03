/**
 * Per-request application context.
 *
 * Every authenticated page starts with `requireSession()`. It resolves the session, the identity
 * and the translator in one place, so no page has to remember to do any of it and none of them can
 * forget to check authentication.
 *
 * Failure handling is deliberately split three ways, because they need different responses:
 *
 * - **No session at all** → `redirect('/login')`. Nothing to show.
 * - **Session rejected by the API (401)** → `redirect('/login')`. The token is no longer valid.
 * - **API unreachable** → render the page with `me: null` and an error banner. This is the
 *   important case: an operator whose API has crashed must still see *something* that tells them
 *   so, rather than an infinite redirect loop or a blank page.
 */

import "server-only";

import { redirect } from "next/navigation";

import { type RequestContext, apiGet } from "./api";
import type { Locale, Translator } from "./dictionaries";
import { getTranslator } from "./i18n";
import { type Session, getSession } from "./session";
import type { ApiResult, MeResponse } from "./types";

export interface AppContext {
  session: Session;
  /** Convenience context for `apiGet` / `apiPost`: the token plus the selected tenant. */
  api: RequestContext;
  me: MeResponse | null;
  /** Set only when the identity could not be loaded; `me` is `null` in that case. */
  meError: { code: string; message: string; status: number } | null;
  locale: Locale;
  t: Translator;
}

/** Extract a session or send the user to the sign-in page. */
export async function requireSession(): Promise<AppContext> {
  const session = await getSession();
  if (!session) redirect("/login");

  const { locale, t } = await getTranslator();
  const api: RequestContext = {
    accessToken: session.accessToken,
    tenantId: session.tenantId,
  };

  const result: ApiResult<MeResponse> = await apiGet<MeResponse>("/auth/me", api);

  if (!result.ok) {
    if (result.status === 401 || result.status === 403) {
      // The token is present but no longer accepted. Clear it so the login page does not bounce.
      redirect("/login?reason=expired");
    }
    return {
      session,
      api,
      me: null,
      meError: { code: result.code, message: result.message, status: result.status },
      locale,
      t,
    };
  }

  return { session, api, me: result.data, meError: null, locale, t };
}

/**
 * Load a resource for a page, converting a 401 into a redirect.
 *
 * Pages use this instead of calling `apiGet` directly so that a token that expires mid-navigation
 * produces a sign-in prompt rather than an error panel that looks like a bug.
 */
export async function load<T>(
  path: string,
  ctx: RequestContext,
  search?: Record<string, string | number | boolean | undefined>,
): Promise<ApiResult<T>> {
  const result = await apiGet<T>(path, ctx, search);
  if (!result.ok && result.status === 401) redirect("/login?reason=expired");
  return result;
}

/**
 * Session context for a Server Action, without redirecting.
 *
 * Actions must be able to return a structured error rather than a redirect, because a redirect
 * from inside a form submission discards whatever the user typed. `requireSession` is therefore the
 * wrong tool here: it redirects on a missing session, which for an action means the operator loses
 * their form. This returns `null` and lets the caller decide.
 */
export async function getActionContext(): Promise<RequestContext | null> {
  const session = await getSession();
  if (!session) return null;
  return { accessToken: session.accessToken, tenantId: session.tenantId };
}
