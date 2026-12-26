/** Voice readiness proxy (Phase 3): same-origin GET → API `/voice/readiness`. */

import { cookies } from "next/headers";

import { resolveApiBaseUrl } from "@/lib/api-url";

const API_BASE_URL = resolveApiBaseUrl(process.env);

export async function GET(request: Request) {
  const jar = await cookies();
  const token = jar.get("aca_at")?.value;
  if (!token) {
    return Response.json(
      { error: { code: "unauthorized", message: "Your session has expired. Sign in again." } },
      { status: 401 },
    );
  }
  const agentId = new URL(request.url).searchParams.get("agent_id") ?? "";
  try {
    const upstream = await fetch(
      `${API_BASE_URL}/api/v1/voice/readiness?agent_id=${encodeURIComponent(agentId)}`,
      { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" },
    );
    const body = await upstream.json().catch(() => ({}));
    return Response.json(body, { status: upstream.status });
  } catch {
    return Response.json(
      { error: { code: "api_unreachable", message: "The API is not reachable." } },
      { status: 502 },
    );
  }
}
