/**
 * Adaptive simulation SSE proxy (V2 §7).
 *
 * The browser never holds the API Bearer token: this same-origin route reads
 * the httpOnly session cookie, forwards the request to the API's
 * `/evaluations/adaptive` stream and pipes the Server-Sent Events through.
 * `request.signal` is forwarded upstream, so when the user presses Stop the
 * abort propagates to the API and the run is saved as cancelled.
 */

import { cookies } from "next/headers";

import { resolveApiBaseUrl } from "@/lib/api-url";

const API_BASE_URL = resolveApiBaseUrl(process.env);

export async function POST(request: Request) {
  const jar = await cookies();
  const token = jar.get("aca_at")?.value;
  if (!token) {
    return Response.json(
      { error: { code: "unauthorized", message: "Your session has expired. Sign in again." } },
      { status: 401 },
    );
  }

  let body: string;
  try {
    body = JSON.stringify((await request.json()) as Record<string, unknown>);
  } catch {
    return Response.json(
      { error: { code: "validation_error", message: "Invalid JSON body." } },
      { status: 400 },
    );
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${API_BASE_URL}/api/v1/evaluations/adaptive`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body,
      cache: "no-store",
      signal: request.signal,
    });
  } catch {
    return Response.json(
      {
        error: {
          code: "api_unreachable",
          message: "The API is not reachable. Is the local stack running?",
        },
      },
      { status: 502 },
    );
  }

  if (!upstream.ok) {
    const payload = (await upstream.json().catch(() => ({}))) as {
      error?: { message?: string };
      detail?: unknown;
    };
    return Response.json(
      { error: { code: "adaptive_failed", message: payload.error?.message ?? "Run failed." } },
      { status: upstream.status === 401 ? 401 : 502 },
    );
  }

  return new Response(upstream.body, {
    status: 200,
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      Connection: "keep-alive",
    },
  });
}
