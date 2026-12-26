/**
 * Single source of truth for how the dashboard's *server side* reaches the API.
 *
 * Why this exists (Phase 1, HTTP 500 / React #441 investigation):
 *
 * - `docker-compose.yml` sets `API_INTERNAL_URL=http://api:8000` for the `web` container,
 *   but nothing read that variable — both `lib/api.ts` and `proxy.ts` defaulted to
 *   `http://127.0.0.1:8000`, which inside a container is the container itself. Every
 *   server-side fetch failed with "unreachable".
 * - The browser-facing URL is a different value (`NEXT_PUBLIC_API_URL`, inlined at build
 *   time) and must never be used for server-side fetches: the browser and the container
 *   resolve names differently.
 *
 * Precedence (most specific first):
 *   1. `API_BASE_URL`        — the long-standing explicit override (dev scripts, tests).
 *   2. `API_INTERNAL_URL`    — the compose-network address set by `infra/docker/docker-compose.yml`.
 *   3. `http://127.0.0.1:8000` — local development default (matches `API_PORT`).
 *
 * This module must stay dependency-free and environment-free so it is trivially testable
 * in vitest without mocking `server-only` or Next internals.
 */

/** Default matches `API_PORT` in the API's own settings. */
export const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";

export type ApiUrlEnv = Record<string, string | undefined>;

/**
 * Resolve the base URL for server-side API calls from an environment snapshot.
 * Empty strings are treated as unset so a half-filled `.env` cannot produce `""` as a host.
 */
export function resolveApiBaseUrl(env: ApiUrlEnv = process.env): string {
  const candidates = [env.API_BASE_URL, env.API_INTERNAL_URL];
  for (const candidate of candidates) {
    const trimmed = candidate?.trim();
    if (trimmed) return trimmed.replace(/\/+$/, "");
  }
  return DEFAULT_API_BASE_URL;
}
