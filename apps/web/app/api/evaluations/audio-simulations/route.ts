/** Audio simulation proxy: same-origin POST → API `/evaluations/audio-simulations`.

 * The recording is forwarded as-is (multipart body streamed) so the browser
 * never talks to the API origin directly and the session cookie stays
 * same-origin. */
import { cookies } from "next/headers";

import { resolveApiBaseUrl } from "@/lib/api-url";

const API_BASE_URL = resolveApiBaseUrl(process.env);

export async function POST(request: Request): Promise<Response> {
  const jar = await cookies();
  const token = jar.get("aca_at")?.value;
  if (!token) {
    return Response.json(
      { error: { code: "unauthorized", message: "Your session has expired. Sign in again." } },
      { status: 401 },
    );
  }
  try {
    const upstream = await fetch(
      `${API_BASE_URL}/api/v1/evaluations/audio-simulations`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "content-type":
            request.headers.get("content-type") ?? "multipart/form-data",
        },
        body: request.body,
        cache: "no-store",
        signal: request.signal,
      },
    );
    const text = await upstream.text();
    return new Response(text, {
      status: upstream.status,
      headers: { "content-type": "application/json" },
    });
  } catch {
    return Response.json(
      { error: { code: "api_unreachable", message: "The API is not reachable." } },
      { status: 502 },
    );
  }
}
