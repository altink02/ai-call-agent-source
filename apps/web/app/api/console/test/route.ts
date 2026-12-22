/**
 * Playground message proxy (Phase 2).
 *
 * Why a route handler instead of a server action: the playground's **Stop**
 * button must abort an in-flight generation. A server action runs to completion
 * once dispatched; a route handler receives the browser's abort on `req.signal`
 * and forwards it upstream, so pressing Stop actually stops the request.
 *
 * Same-origin only (`/api/console/...`) — no CORS surface, no token in
 * JavaScript: the httpOnly session cookie is read server-side and swapped for
 * the API's Bearer header here.
 */

import { cookies } from "next/headers";

import { resolveApiBaseUrl } from "@/lib/api-url";

const API_BASE_URL = resolveApiBaseUrl(process.env);
const API_PREFIX = "/api/v1";

/** CPU inference can legitimately take a while; beyond this it is not "thinking". */
const DEADLINE_MS = 90_000;

interface TestRequestBody {
  agent_id: string;
  message: string;
  language?: string;
  session_id?: string;
  use_published?: boolean;
  model?: string;
  /** Only ever set by developer simulations — the owner UI never sends true. */
  allow_simulated?: boolean;
}

export async function POST(request: Request) {
  const jar = await cookies();
  const token = jar.get("aca_at")?.value;
  if (!token) {
    return Response.json(
      { error: { code: "unauthorized", message: "Your session has expired. Sign in again." } },
      { status: 401 },
    );
  }

  let body: TestRequestBody;
  try {
    body = (await request.json()) as TestRequestBody;
  } catch {
    return Response.json(
      { error: { code: "validation_error", message: "Invalid JSON body." } },
      { status: 400 },
    );
  }

  if (!body.agent_id || typeof body.message !== "string" || !body.message.trim()) {
    return Response.json(
      { error: { code: "validation_error", message: "agent_id and message are required." } },
      { status: 400 },
    );
  }

  const { agent_id: agentId, ...payload } = body;

  const headers: Record<string, string> = {
    Authorization: `Bearer ${token}`,
    "Content-Type": "application/json",
    Accept: "application/json",
  };

  try {
    const upstream = await fetch(
      `${API_BASE_URL}${API_PREFIX}/agents/${encodeURIComponent(agentId)}/test`,
      {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
        cache: "no-store",
        // Forward the browser's abort (Stop button) and enforce our own deadline.
        signal: AbortSignal.any([
          request.signal,
          AbortSignal.timeout(DEADLINE_MS),
        ]),
      },
    );

    const text = await upstream.text();
    return new Response(text, {
      status: upstream.status,
      headers: { "Content-Type": "application/json; charset=utf-8" },
    });
  } catch (error) {
    const aborted = (error as Error)?.name === "TimeoutError" || (error as Error)?.name === "AbortError";
    return Response.json(
      {
        error: {
          code: aborted ? "deadline_exceeded" : "unreachable",
          message: aborted
            ? "The model did not answer within 90 seconds. Check the runtime in AI Models."
            : "The API did not respond. Check that it is running.",
        },
      },
      { status: aborted ? 504 : 502 },
    );
  }
}
