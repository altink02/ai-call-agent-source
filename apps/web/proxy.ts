/**
 * Next.js 16 Proxy (formerly `middleware`).
 *
 * Next 16 renamed the `middleware` file convention to `proxy` and removed the Edge runtime for it;
 * it now always runs on Node.js. The rename is not cosmetic — the docs are explicit that this file
 * is a *network boundary*, not an authorisation layer.
 *
 * This file does exactly two things, both of which are appropriate for a network boundary:
 *
 * 1. **An optimistic redirect.** A request with no session cookie at all is sent to `/login`
 *    before any page renders. This is cheap, needs no network call, and is the pattern the Next.js
 *    authentication guide recommends for Proxy. It is *not* the authorisation decision — every
 *    route still re-checks the session server-side via `requireSession()`, and the API enforces
 *    permissions independently. A forged cookie gets past this file and is rejected by the API.
 *
 * 2. **Access-token refresh.** Access tokens live 60 minutes (`access_token_ttl_minutes`). When the
 *    token is inside the refresh window and a refresh token is present, the new tokens are fetched
 *    here and written onto the outgoing response. This has to happen before rendering because a
 *    Server Component cannot set a cookie. It costs one small POST per user per hour, which is a
 *    deliberate trade against the alternative — an operator being logged out mid-session every hour.
 */

import { NextResponse, type NextRequest } from "next/server";

const ACCESS_COOKIE = "aca_at";
const REFRESH_COOKIE = "aca_rt";
const EXPIRES_COOKIE = "aca_exp";
const TENANT_COOKIE = "aca_tenant";

/** Matches `REFRESH_SKEW_SECONDS` in `lib/session.ts`. */
const REFRESH_SKEW_SECONDS = 60;

import { resolveApiBaseUrl } from "./lib/api-url";

const API_BASE_URL = resolveApiBaseUrl(process.env);
const API_PREFIX = "/api/v1";
const REFRESH_COOKIE_NAME = process.env.API_REFRESH_COOKIE_NAME ?? "aca_refresh";

/** Paths that must render without a session. */
const PUBLIC_PATHS = ["/login", "/api/health"];

function isPublic(pathname: string): boolean {
  return PUBLIC_PATHS.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

export async function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;

  if (isPublic(pathname)) return NextResponse.next();

  const accessToken = request.cookies.get(ACCESS_COOKIE)?.value;
  if (!accessToken) {
    return NextResponse.redirect(loginUrl(request));
  }

  const expiresAt = Number(request.cookies.get(EXPIRES_COOKIE)?.value ?? 0);
  const refreshToken = request.cookies.get(REFRESH_COOKIE)?.value;

  const needsRefresh =
    Number.isFinite(expiresAt) &&
    expiresAt > 0 &&
    expiresAt - REFRESH_SKEW_SECONDS <= Math.floor(Date.now() / 1000);

  if (!needsRefresh) return NextResponse.next();

  if (!refreshToken) {
    // Expired with nothing to refresh from: send the operator to sign in rather than letting the
    // page render a 401 that looks like an application fault. Clear the dead cookies too — leaving
    // them in place is what turned a stale session into a redirect loop.
    const response = NextResponse.redirect(loginUrl(request));
    clearAuthCookies(response);
    return response;
  }

  const refreshed = await tryRefresh(refreshToken);
  if (refreshed === "api_unreachable") {
    // The API is down or timed out — NOT a rejected session. Clearing cookies here
    // (the pre-Phase-1 behaviour) logged the operator out every time the API restarted
    // and turned "intentionally stopped API" into a silent logout loop. Render instead:
    // `requireSession` surfaces `meError` as an actionable banner on the page itself.
    return NextResponse.next();
  }
  if (!refreshed) {
    // The API actively rejected the refresh token: the session is over.
    const response = NextResponse.redirect(loginUrl(request));
    clearAuthCookies(response);
    return response;
  }

  // Pass the new access token to the current render *and* persist it for the next request.
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-aca-access-token", refreshed.accessToken);

  const response = NextResponse.next({ request: { headers: requestHeaders } });
  applySession(response, refreshed.accessToken, refreshed.expiresIn, refreshed.refreshToken);
  return response;
}

function loginUrl(request: NextRequest): URL {
  const url = request.nextUrl.clone();
  url.pathname = "/login";
  url.search = "";
  // Preserve where the operator was heading so sign-in can return them there.
  if (request.nextUrl.pathname !== "/") {
    url.searchParams.set("next", `${request.nextUrl.pathname}${request.nextUrl.search}`);
  }
  url.searchParams.set("reason", "expired");
  return url;
}

interface Refreshed {
  accessToken: string;
  expiresIn: number;
  refreshToken: string | null;
}

/**
 * `Refreshed` on success, `"api_unreachable"` when the API could not be reached
 * (network error / timeout / non-JSON), `null` when the API rejected the session.
 * The distinction matters: only the last one may destroy cookies.
 */
async function tryRefresh(
  refreshToken: string,
): Promise<Refreshed | null | "api_unreachable"> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${API_PREFIX}/auth/refresh`, {
      method: "POST",
      headers: { Accept: "application/json", Cookie: `${REFRESH_COOKIE_NAME}=${refreshToken}` },
      cache: "no-store",
      signal: AbortSignal.timeout(6000),
    });
  } catch {
    // The API is down. Do not clear the session — the operator's credentials are still good and
    // logging them out would be a worse outcome than one failed request.
    return "api_unreachable";
  }

  if (!response.ok) return null;

  let body: { access_token?: string; expires_in?: number };
  try {
    body = (await response.json()) as typeof body;
  } catch {
    // 200 with an unparseable body is a broken API, not a broken session.
    return "api_unreachable";
  }
  if (!body.access_token) return "api_unreachable";

  return {
    accessToken: body.access_token,
    expiresIn: body.expires_in ?? 3600,
    refreshToken: readRefreshCookie(response),
  };
}

function readRefreshCookie(response: Response): string | null {
  for (const header of response.headers.getSetCookie?.() ?? []) {
    const [pair] = header.split(";");
    const eq = pair.indexOf("=");
    if (eq === -1) continue;
    if (pair.slice(0, eq).trim() !== REFRESH_COOKIE_NAME) continue;
    const value = pair.slice(eq + 1).trim();
    if (value) return decodeURIComponent(value);
  }
  return null;
}

function applySession(
  response: NextResponse,
  accessToken: string,
  expiresIn: number,
  refreshToken: string | null,
): void {
  const secure = process.env.NODE_ENV === "production";
  const base = { httpOnly: true, sameSite: "lax" as const, secure, path: "/" };

  response.cookies.set(ACCESS_COOKIE, accessToken, { ...base, maxAge: expiresIn });
  response.cookies.set(EXPIRES_COOKIE, String(Math.floor(Date.now() / 1000) + expiresIn), {
    ...base,
    maxAge: expiresIn,
  });
  if (refreshToken) {
    response.cookies.set(REFRESH_COOKIE, refreshToken, { ...base, maxAge: 60 * 60 * 24 * 14 });
  }
}

function clearAuthCookies(response: NextResponse): void {
  for (const name of [ACCESS_COOKIE, REFRESH_COOKIE, EXPIRES_COOKIE, TENANT_COOKIE]) {
    response.cookies.delete(name);
  }
}

export const config = {
  /**
   * Run on page navigations only. Static assets, the Next.js internals and the favicon are
   * excluded — running a token refresh on every image request would be pure waste.
   */
  matcher: ["/((?!_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)"],
};
