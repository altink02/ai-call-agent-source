/**
 * Session storage for the dashboard.
 *
 * Security posture (why it is built this way):
 *
 * - The browser never receives a JWT. Access and refresh tokens live in `httpOnly` cookies set by
 *   the Next.js server, so a cross-site scripting bug in a dashboard page cannot read them.
 * - All API calls happen server-side, in Server Components and Server Actions. There is therefore
 *   no CORS surface at all and no `Authorization` header in client JavaScript.
 * - The API's own refresh cookie is scoped to `path=/api/v1/auth` on the *API's* origin. A browser
 *   on the dashboard's origin would never send it, so the dashboard captures the refresh token
 *   from the login response and manages rotation itself.
 *
 * This module is server-only. Importing it from a Client Component is a build error, which is
 * intentional — see the `server-only` import below.
 */

import "server-only";

import { cookies } from "next/headers";

import type { TokenResponse } from "./types";

const ACCESS_COOKIE = "aca_at";
const REFRESH_COOKIE = "aca_rt";
const EXPIRES_COOKIE = "aca_exp";
const TENANT_COOKIE = "aca_tenant";

/** Refresh this many seconds before the access token actually expires. */
const REFRESH_SKEW_SECONDS = 60;

export interface Session {
  accessToken: string;
  refreshToken: string | null;
  /** Unix epoch seconds at which `accessToken` stops being accepted. */
  expiresAt: number;
  /** Explicitly selected tenant, or `null` to let the API pick the user's default membership. */
  tenantId: string | null;
}

function cookieOptions(maxAgeSeconds: number) {
  return {
    httpOnly: true,
    sameSite: "lax" as const,
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: maxAgeSeconds,
  };
}

/**
 * Read the session without touching the API.
 *
 * Returns `null` when there is no usable session, including the case where the access token has
 * already expired — callers that can refresh should use `getFreshSession` instead.
 */
export async function getSession(): Promise<Session | null> {
  const store = await cookies();
  const accessToken = store.get(ACCESS_COOKIE)?.value;
  if (!accessToken) return null;

  const expiresAt = Number(store.get(EXPIRES_COOKIE)?.value ?? 0);
  return {
    accessToken,
    refreshToken: store.get(REFRESH_COOKIE)?.value ?? null,
    expiresAt: Number.isFinite(expiresAt) ? expiresAt : 0,
    tenantId: store.get(TENANT_COOKIE)?.value ?? null,
  };
}

/** True when the access token is expired or close enough to expiry that a refresh is worthwhile. */
export function isExpiring(session: Session): boolean {
  if (!session.expiresAt) return false; // unknown expiry: assume valid and let the API say otherwise
  return session.expiresAt - REFRESH_SKEW_SECONDS <= Math.floor(Date.now() / 1000);
}

/** Persist a login or refresh response. `refreshToken` is omitted on responses that do not rotate it. */
export async function persistSession(
  token: TokenResponse,
  refreshToken: string | null,
): Promise<void> {
  const store = await cookies();
  const ttl = Math.max(token.expires_in, 60);

  store.set(ACCESS_COOKIE, token.access_token, cookieOptions(ttl));
  store.set(
    EXPIRES_COOKIE,
    String(Math.floor(Date.now() / 1000) + token.expires_in),
    cookieOptions(ttl),
  );

  if (refreshToken) {
    // Outlive the access token: the refresh token is what lets the session survive.
    store.set(REFRESH_COOKIE, refreshToken, cookieOptions(60 * 60 * 24 * 14));
  }

  if (token.tenant_id) {
    store.set(TENANT_COOKIE, token.tenant_id, cookieOptions(60 * 60 * 24 * 14));
  }
}

/** Remember an explicitly chosen tenant. */
export async function persistTenant(tenantId: string | null): Promise<void> {
  const store = await cookies();
  if (tenantId) {
    store.set(TENANT_COOKIE, tenantId, cookieOptions(60 * 60 * 24 * 14));
  } else {
    store.delete(TENANT_COOKIE);
  }
}

/** Clear every cookie this module owns. Used by logout and by any unrecoverable 401. */
export async function clearSession(): Promise<void> {
  const store = await cookies();
  for (const name of [ACCESS_COOKIE, REFRESH_COOKIE, EXPIRES_COOKIE, TENANT_COOKIE]) {
    store.delete(name);
  }
}

/**
 * Extract the refresh token from a login/refresh response.
 *
 * The API sets it as an `httpOnly` cookie scoped to `/api/v1/auth`, so it is not in the JSON body.
 * Node's `Headers.getSetCookie()` is the reliable way to read it; `get("set-cookie")` collapses
 * multiple cookies into one comma-joined string and would corrupt a token containing a comma.
 */
export function readRefreshTokenFromResponse(response: Response): string | null {
  const name = process.env.API_REFRESH_COOKIE_NAME ?? "aca_refresh";
  const raw = response.headers.getSetCookie?.() ?? [];

  for (const header of raw) {
    const [pair] = header.split(";");
    const eq = pair.indexOf("=");
    if (eq === -1) continue;
    if (pair.slice(0, eq).trim() !== name) continue;
    const value = pair.slice(eq + 1).trim();
    if (value) return decodeURIComponent(value);
  }
  return null;
}
