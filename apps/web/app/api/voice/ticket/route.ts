/**
 * Voice Playground ticket proxy (Phase 3).
 *
 * The browser never holds the API Bearer token. This same-origin route reads the
 * httpOnly session cookie, asks the API for a single-use voice WebSocket ticket and
 * returns the ticket plus the WebSocket URL. The ticket expires in 60 s and is
 * consumed on connect, so leaking it in a URL is bounded.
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

  let body: Record<string, unknown>;
  try {
    body = (await request.json()) as Record<string, unknown>;
  } catch {
    return Response.json(
      { error: { code: "validation_error", message: "Invalid JSON body." } },
      { status: 400 },
    );
  }
  if (!body.agent_id || typeof body.agent_id !== "string") {
    return Response.json(
      { error: { code: "validation_error", message: "agent_id is required." } },
      { status: 400 },
    );
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${API_BASE_URL}/api/v1/voice/stream-ticket`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
      cache: "no-store",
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

  const payload = (await upstream.json().catch(() => ({}))) as {
    ticket?: string;
    expires_in?: number;
    ws_path?: string;
    error?: { message?: string };
    detail?: unknown;
  };
  if (!upstream.ok || !payload.ticket || !payload.ws_path) {
    return Response.json(
      {
        error: {
          code: "ticket_failed",
          message: payload.error?.message ?? "Could not create a voice session.",
        },
      },
      { status: upstream.status === 401 ? 401 : 502 },
    );
  }

  // Browser-facing base: NEXT_PUBLIC_API_URL when the API is not on the dashboard's host.
  const browserBase = process.env.NEXT_PUBLIC_API_URL || API_BASE_URL;
  const wsUrl = `${browserBase.replace(/^http/, "ws").replace(/\/$/, "")}${payload.ws_path}`;
  return Response.json({ ticket: payload.ticket, ws_url: wsUrl, expires_in: payload.expires_in });
}
