# BLOCKERS.md — what is not working, and what unblocks it

**Updated:** 2026-12-22 (Phase 2 implementation). Short, owner-readable. Detailed logs live in
`docs/VERIFICATION_MATRIX.md` and `docs/BLOCKER_LOG.md` (historical WhatsApp /
capacity blockers keep their `B-xx` ids there; this file is the current
cross-phase view).

| ID | Blocker | Why it matters | What unblocks it | Owner action needed |
|---|---|---|---|---|
| **P1-D1** | Docker stack never executed in Arena | Arena has no Docker daemon, so image builds, container DNS, fresh-PostgreSQL migration, and the owner's exact HTTP 500 / React #441 page are **NOT RUN** | Local helper runs `scripts/docker/start.sh` + the probes in `docs/HANDOVER.md` §3 and pastes `status.sh`/`diagnose.sh` output back | Start Docker Desktop, run the commands |
| **P1-D2** | Owner's original HTTP 500 / React #441 exception not yet captured | Root cause can only be *correlated*, not confirmed, without the live log pair (web digest ↔ API exception). Five static defects were fixed; the exact originating exception may be one of them or something only the live stack shows | `scripts/docker/diagnose.sh` sections 6–7 after a reproduction | Send the redacted report |
| **P1-D3** | No model backend downloaded | Phase 2 needs an actual model; nothing in Phase 1 pulls weights | Helper: `docker compose --profile local up -d ollama-cpu` then an owner-confirmed pull (`ollama pull qwen3:4b` — Phase 2 flow) | Confirm download (~2.5 GB) |
| **P1-D4** | PostgreSQL-specific behaviour unverified | Reservation concurrency and pgvector path were only exercised on SQLite here | Run the suite against the compose PostgreSQL | none (helper) |
| **P1-D5** | PowerShell scripts unverified | No PowerShell in Arena | Helper runs `scripts\docker\start.ps1` on Windows | none (helper) |
| **P2-M1** | Phase 2 implemented but **real inference NOT RUN** | The code path, Model Manager, Studio, playground and honesty rules are implemented and mock-verified (226+35 tests), but no runtime/weights exist in the sandbox — green tests ≠ a working model, and scripted providers are **not** language models | Helper runs `docs/PHASE_2_LOCAL_VERIFICATION.md` §1–§7 (connect one runtime → discover → **Test model** → agent → DE/AL/EN playground) and updates `VERIFICATION_MATRIX.md` row 16 | approve the owner-confirmed `ollama pull` (never automatic) |
| **P3-V1** | Voice/microphone path (Phase 3) | Not started; needs Phase 2 model first | Phase 3 | none yet |
| **P4-W1** | WhatsApp live calls blocked | No WABA/token/payment/2000-limit/public webhook URL/country config (see `docs/WHATSAPP_OUTBOUND.md` §4 checklist) | Meta account prerequisites + owner budget approval | **explicit approval required — nothing is bought or enabled automatically** |
| **P4-W2** | Twilio | Not implemented as a verified connector; must stay off and labelled | Phase 5 | none yet |

Standing prohibitions (from the contract — not blockers, hard rules): no paid
services, no volume deletion, no secret exposure, no customer calls, no
destructive DB resets, no force-push, no merging to master without
authorization.
