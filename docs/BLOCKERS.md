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

## Update 2026-12-22 — owner-machine local model

- **P1-D3 / P2-M1 are superseded for the dev-lite path:** a real CPU-only model now runs and
  answers through the app (llama.cpp b13584 + Qwen3-1.7B-Q4_K_M on LucidLink; see
  `docs/HANDOVER.md` §6). Still **NOT RUN** inside Docker Compose (P1-D1 stays open: the owner
  must create `infra/docker/.env` + `app.env` and free disk for image builds).
- **Disk reserve:** C: free ~6.1 GB vs the 10 GB target. Candidates needing owner approval:
  `docker_data.vhdx` 19.4 GB (hosts an unrelated running Supabase stack), `hiberfil.sys`
  6.7 GB, `pagefile.sys` ~9.7 GB, LucidLink cache 1.6 GB. Speech models stay deferred.
- **LucidLink trial:** weights live only on the mount `C:\Volumes\localai\test`. If the trial
  expires, `start_llm.py` refuses to start; re-download the same GGUF and verify the SHA256 in
  the manifest, or renew.
- **Model quality:** 1.7B Q4 answers DE/EN correctly, SQ in Albanian with imperfect wording,
  and can lapse to German on later mixed-language turns. Next: benchmark a 3-4B quantised model
  when disk/RAM allow, without changing the provider abstraction.

## Update 2026-12-22 (late) — speech providers + multilingual evidence

- **Speech is installed on the dev-lite path:** faster-whisper `base` (int8 CPU) and Piper
  `de_DE-thorsten-medium` weights on LucidLink, both registered as providers and health-tested;
  `pipecat-ai` is still **not installed**, so no live microphone call path exists (P3-V1 open).
- **1.7B quality is the main open risk:** 25-turn multilingual suite (HANDOVER §7) shows
  correct DE opening/hours/context, but wrong DE price, ignored DE objection, failing SQ
  (repetition/echo) and EN answered in German. Verified not a prompt bug: the same system
  prompt without tool schemas answers EN correctly; the 4 bound tool schemas push the request
  to ~2,000 tokens and the 1.7B model loses the language directive.
  Cheap mitigations to try first (no new download): fewer tool bindings on the agent, shorter
  `company_facts`/instructions. Proper fix: 3-4B quantised model when disk/RAM allow.
- **Disk:** C: 8.0 GB free (target 10 GB). LucidLink cache (on C:) is 1.8 GB and has no size
  limit configured — every new model read grows the SSD footprint. Do not download another
  model without either limiting the LucidLink cache or freeing SSD space first.
- **Still NOT RUN:** Docker Compose `app + local` boot; restart / LucidLink reconnect.
