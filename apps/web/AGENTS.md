<!-- BEGIN:nextjs-agent-rules -->

# This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->

---

## Project contract (Phase 1, 2026-12-21)

Before changing this frontend, read (from the repository root)
`docs/OWNER_REQUIREMENTS.md`, `docs/IMPLEMENTATION_PLAN.md` and
`docs/HANDOVER.md`. Phase-1 facts that matter here:

- `lib/api-url.ts` is the single source of the server-side API base URL
  (`API_BASE_URL` → `API_INTERNAL_URL` → `127.0.0.1:8000`); never reintroduce a
  second resolution site.
- `error.tsx` / `loading.tsx` boundaries exist and must stay — they are what
  turns a raw React #441 digest into an actionable message.
- `next.config.ts` must keep `output: "standalone"` or
  `infra/docker/Dockerfile.web` cannot build.
