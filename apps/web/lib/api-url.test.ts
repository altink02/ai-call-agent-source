import { describe, expect, it } from "vitest";

import { DEFAULT_API_BASE_URL, resolveApiBaseUrl } from "./api-url";

/**
 * Phase-1 regression (HTTP 500 / React #441 investigation):
 * docker-compose.yml set `API_INTERNAL_URL=http://api:8000`, but `lib/api.ts` and
 * `proxy.ts` only read `API_BASE_URL` — inside the web container every server-side
 * fetch therefore went to 127.0.0.1:8000 (the container itself) and failed.
 */
describe("resolveApiBaseUrl", () => {
  it("prefers an explicit API_BASE_URL override", () => {
    expect(
      resolveApiBaseUrl({ API_BASE_URL: "http://override:9000", API_INTERNAL_URL: "http://api:8000" }),
    ).toBe("http://override:9000");
  });

  it("falls back to the compose-network API_INTERNAL_URL when API_BASE_URL is unset", () => {
    expect(resolveApiBaseUrl({ API_INTERNAL_URL: "http://api:8000" })).toBe("http://api:8000");
  });

  it("uses the local dev default when neither variable is set", () => {
    expect(resolveApiBaseUrl({})).toBe(DEFAULT_API_BASE_URL);
    expect(resolveApiBaseUrl({})).toBe("http://127.0.0.1:8000");
  });

  it("treats empty or whitespace values as unset (a half-filled .env must not become an empty host)", () => {
    expect(resolveApiBaseUrl({ API_BASE_URL: "", API_INTERNAL_URL: "http://api:8000" })).toBe(
      "http://api:8000",
    );
    expect(resolveApiBaseUrl({ API_BASE_URL: "   " })).toBe(DEFAULT_API_BASE_URL);
  });

  it("strips trailing slashes so path joining cannot produce double slashes", () => {
    expect(resolveApiBaseUrl({ API_BASE_URL: "http://api:8000///" })).toBe("http://api:8000");
  });
});
