# AGENTS.md — entry point for coding assistants

**Read before editing anything, in this order:**

1. `docs/OWNER_REQUIREMENTS.md` — the durable project contract (owner-confirmed
   requirements, architecture rules, budget/safety/privacy defaults, evidence
   and delivery rules). Overrides any older document where they disagree.
2. `docs/IMPLEMENTATION_PLAN.md` — the seven phases and their status. Work one
   phase at a time; do not mark a dependent feature complete while a
   prerequisite is blocked.
3. `docs/HANDOVER.md` — where the project stands right now, what was fixed,
   what was tested, what is NOT RUN, and the exact start/verify commands.
4. `docs/VERIFICATION_MATRIX.md` + `docs/BLOCKERS.md` — evidence and gaps.

**Phase 3.1 (current work):** acceptance procedure
`docs/PHASE_3_1_ACCEPTANCE.md`, benchmark `docs/PHASE_3_1_BENCHMARK.md`;
verify target ≥341 tests (`scripts/dev.py verify` = licence + lint + types +
tests). Latency/quality targets are measured by WorkBuddy on the owner machine
— never claimed from the sandbox.

**House rules that are load-bearing** (details in the root `HANDOVER.md`):

- Claim only what you ran. Network/hardware/credential limits are **NOT RUN**,
  never PASS. Simulated tests label themselves.
- Never expose secrets in logs, diagnostics, commits or screenshots; inspect
  staged changes before committing.
- Push the agreed working branch only; verify the remote SHA afterwards; never
  force-push or discard unrelated work. If push fails, say **PUSH BLOCKED**.
- Simulated providers stay visibly simulated; scripted answers are never
  presented as model output; eSpeak is never presented as quality speech.
- `apps/web/AGENTS.md` carries Next.js-specific rules for frontend work —
  follow them when touching `apps/web`.
