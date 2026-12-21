/**
 * Server-side client for the AI Call Agent API.
 *
 * Design rules, all of which exist to keep the dashboard honest about failure:
 *
 * 1. **Never throws for an expected failure.** Every call returns `ApiResult<T>`. A page renders
 *    `ok: false` as a visible error panel. A dashboard that shows a blank screen when the API is
 *    down is worse than one that says "the API is down".
 * 2. **Always times out.** Every request carries an `AbortSignal` deadline. Without one, a hung
 *    upstream would hang the server render and the user would see nothing at all.
 * 3. **Never logs a token.** Errors are reported with status, code and message only.
 * 4. **Never invents data.** If a field is missing the type says so; nothing is coerced to `0`.
 *
 * This module is server-only: `API_BASE_URL` and the tokens must never reach the browser bundle.
 */

import "server-only";

import { resolveApiBaseUrl } from "./api-url";
import type { ApiResult } from "./types";

/**
 * Server-side API base URL. Resolved by `resolveApiBaseUrl` so compose containers
 * (which set `API_INTERNAL_URL`) and local dev (which may set `API_BASE_URL`)
 * cannot silently disagree — see `lib/api-url.ts` for the Phase 1 incident.
 */
const API_BASE_URL = resolveApiBaseUrl(process.env);

/** Prefix applied by the API's router. */
const API_PREFIX = "/api/v1";

const DEFAULT_TIMEOUT_MS = Number(process.env.API_TIMEOUT_MS ?? 8000);

export interface RequestContext {
  accessToken: string | null;
  tenantId?: string | null;
  /** Override the default deadline, e.g. for an endpoint known to be slow. */
  timeoutMs?: number;
  /** Forwarded so the API can attribute audit entries and rate-limit correctly. */
  requestId?: string;
}

/**
 * Perform a request and normalise the outcome into an `ApiResult`.
 *
 * The distinction between "the API said no" (a 4xx/5xx with a body) and "the API is not there"
 * (a network or timeout failure) is preserved: the first is `ok: false` with the server's message,
 * the second is `ok: false` with `code: "unreachable"`.
 */
async function request<T>(
  method: string,
  path: string,
  ctx: RequestContext,
  body?: unknown,
  search?: Record<string, string | number | boolean | undefined>,
): Promise<ApiResult<T>> {
  const url = new URL(`${API_BASE_URL}${API_PREFIX}${path}`);
  if (search) {
    for (const [key, value] of Object.entries(search)) {
      if (value !== undefined) url.searchParams.set(key, String(value));
    }
  }

  const headers: Record<string, string> = { Accept: "application/json" };
  if (ctx.accessToken) headers.Authorization = `Bearer ${ctx.accessToken}`;
  if (ctx.tenantId) headers["X-Tenant-Id"] = ctx.tenantId;
  if (ctx.requestId) headers["X-Request-Id"] = ctx.requestId;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      // The dashboard is an operations console: it must show current state, never a cached one.
      cache: "no-store",
      signal: AbortSignal.timeout(ctx.timeoutMs ?? DEFAULT_TIMEOUT_MS),
    });
  } catch (error) {
    return {
      ok: false,
      status: 0,
      code: "unreachable",
      message:
        `The API at ${API_BASE_URL} did not respond within ` +
        `${ctx.timeoutMs ?? DEFAULT_TIMEOUT_MS} ms. Check that it is running ` +
        `(python scripts/dev.py dev) and that API_BASE_URL is correct.`,
    };
  }

  if (response.status === 204) {
    return { ok: true, data: undefined as T, status: 204 };
  }

  const text = await response.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    const envelope = (parsed ?? {}) as { code?: string; message?: string; detail?: unknown };
    return {
      ok: false,
      status: response.status,
      code: envelope.code ?? `http_${response.status}`,
      message:
        envelope.message ??
        (typeof envelope.detail === "string" ? envelope.detail : null) ??
        // Fall back to the raw body only when it is short enough to be a message rather than a
        // stack trace or an HTML error page.
        (text && text.length < 400 ? text : `request failed with status ${response.status}`),
    };
  }

  return { ok: true, data: parsed as T, status: response.status };
}

export function apiGet<T>(
  path: string,
  ctx: RequestContext,
  search?: Record<string, string | number | boolean | undefined>,
): Promise<ApiResult<T>> {
  return request<T>("GET", path, ctx, undefined, search);
}

export function apiPost<T>(
  path: string,
  ctx: RequestContext,
  body?: unknown,
  search?: Record<string, string | number | boolean | undefined>,
): Promise<ApiResult<T>> {
  return request<T>("POST", path, ctx, body, search);
}

export function apiPatch<T>(
  path: string,
  ctx: RequestContext,
  body?: unknown,
): Promise<ApiResult<T>> {
  return request<T>("PATCH", path, ctx, body);
}

export function apiDelete<T>(path: string, ctx: RequestContext): Promise<ApiResult<T>> {
  return request<T>("DELETE", path, ctx);
}

/** The base URL, for display in the UI so an operator can see what they are pointed at. */
export const apiBaseUrl = API_BASE_URL;

/** Credential-free context used for the two unauthenticated auth endpoints. */
export const anonymous: RequestContext = { accessToken: null };

/**
 * Raw POST used by the auth flows, which must inspect response headers (the refresh cookie) and
 * therefore cannot go through the normalised envelope.
 *
 * Returns `null` on any failure so callers can distinguish "no response" from "a response with an
 * error body" — login needs that distinction to show the right message.
 */
export async function rawAuthPost(
  path: string,
  body: unknown,
  timeoutMs = DEFAULT_TIMEOUT_MS,
): Promise<Response | null> {
  try {
    return await fetch(`${API_BASE_URL}${API_PREFIX}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch {
    return null;
  }
}

/** Raw POST that forwards a Cookie header. Used by refresh, which has no Bearer token yet. */
export async function rawCookiePost(
  path: string,
  cookie: string,
  timeoutMs = DEFAULT_TIMEOUT_MS,
): Promise<Response | null> {
  try {
    return await fetch(`${API_BASE_URL}${API_PREFIX}${path}`, {
      method: "POST",
      headers: { Accept: "application/json", Cookie: cookie },
      cache: "no-store",
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch {
    return null;
  }
}

/** Parse an error body into a human message, tolerating a non-JSON body. */
export function describeErrorBody(text: string, status: number): string {
  try {
    const parsed = JSON.parse(text) as { message?: string; detail?: unknown };
    if (parsed.message) return parsed.message;
    if (typeof parsed.detail === "string") return parsed.detail;
  } catch {
    /* fall through */
  }
  return text && text.length < 400 ? text : `request failed with status ${status}`;
}
