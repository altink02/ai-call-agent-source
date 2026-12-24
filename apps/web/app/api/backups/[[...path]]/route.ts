/**
 * Backup workflow proxy (V2.2 Phase D).
 *
 * The browser never holds the API Bearer token: this same-origin route reads
 * the httpOnly session cookie and forwards requests under `/api/backups/*`
 * to the API's owner-only `/api/v1/backup` endpoints. Multipart uploads are
 * re-encoded by `fetch` (passing the `FormData` through sets the boundary
 * itself) and binary downloads are streamed back untouched.
 *
 * The upstream API enforces the superadmin gate — this proxy only carries
 * the credentials; it grants nothing on its own.
 */

import { cookies } from "next/headers";

import { resolveApiBaseUrl } from "@/lib/api-url";

const API_BASE_URL = resolveApiBaseUrl(process.env);

interface RouteParams {
  path?: string[];
}

async function proxy(request: Request, params: RouteParams): Promise<Response> {
  const jar = await cookies();
  const token = jar.get("aca_at")?.value;
  if (!token) {
    return Response.json(
      {
        error: {
          code: "unauthorized",
          message: "Your session has expired. Sign in again.",
        },
      },
      { status: 401 },
    );
  }

  const segments = params.path ?? [];
  const base = `${API_BASE_URL}/api/v1/backup${
    segments.length > 0 ? `/${segments.join("/")}` : ""
  }`;
  const target = `${base}${new URL(request.url).search}`;

  const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
  let body: BodyInit | undefined;
  if (request.method !== "GET" && request.method !== "HEAD") {
    const contentType = request.headers.get("content-type") ?? "";
    if (contentType.includes("multipart/form-data")) {
      // fetch re-encodes the FormData and sets its own boundary header.
      body = await request.formData();
    } else {
      body = await request.text();
      if (contentType) headers["Content-Type"] = contentType;
    }
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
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

  const passthrough = new Headers();
  const contentType = upstream.headers.get("content-type");
  if (contentType) passthrough.set("Content-Type", contentType);
  const disposition = upstream.headers.get("content-disposition");
  if (disposition) passthrough.set("Content-Disposition", disposition);

  return new Response(upstream.body, {
    status: upstream.status,
    headers: passthrough,
  });
}

export async function GET(
  request: Request,
  context: { params: Promise<RouteParams> },
): Promise<Response> {
  return proxy(request, await context.params);
}

export async function POST(
  request: Request,
  context: { params: Promise<RouteParams> },
): Promise<Response> {
  return proxy(request, await context.params);
}
