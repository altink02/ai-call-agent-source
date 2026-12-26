# Capacity worksheet (500-attempt design target)

Required by master prompt §13. **Arithmetic is labeled as arithmetic; measured
values cite their command; assumptions are explicit. Nothing here is a
performance claim about real WhatsApp calls.**

## 1. Inputs

| Input | Value | Source |
|---|---|---|
| Owner design target | **~500 outbound attempts / day** | Fixed owner decision (brief §1) |
| Brief reference scenario | 500 **completed** 5-minute conversations / day | Brief §13 — deliberately a different quantity from the owner target; both are computed below |
| Uniform spread window | 8 h = 480 min | Brief §13 assumption ("spread uniformly over an eight-hour window") |
| Default conversation duration | 5 min | Brief §13 reference |
| Host measured at API startup | 2 threads · 3.9 GB RAM (3.4 GB free) · no usable GPU · 15.4 GB free disk · profile `cpu-only` · **max concurrent calls = 1** | `dev.py` startup log, 2026-12-21 (hardware probe, not an assumption) |
| Local concurrency default | **1** candidate session | `build_policy` / `tenant.max_concurrent_calls or 1` (`apps/api/app/services/…`, engine.py:81) — enforced by `reserve_outbound_call` |

## 2. Concurrency arithmetic (arithmetic only)

Average simultaneous conversations = connected minutes per day ÷ window minutes.

| Scenario | Attempts/day | Answer rate | Duration | Connected min/day | Avg concurrent (÷480) |
|---|---|---|---|---|---|
| Owner target, low answer rate | 500 | 20 % | 5 min | 500 × 0.20 × 5 = **500** | **1.04** |
| Owner target, mid answer rate | 500 | 30 % | 5 min | 500 × 0.30 × 5 = **750** | **1.56** |
| Owner target, high answer rate | 500 | 50 % | 5 min | 500 × 0.50 × 5 = **1,250** | **2.60** |
| Brief reference (completed, not attempts) | 500 **completed** | — | 5 min | **2,500** | **5.21** (brief's own figure) |
| Attempts needed for 500 completed | 500 ÷ answer rate | 40 % | 5 min | 2,500 | 5.21 — requires **1,250 attempts**, i.e. 2.5× the owner's attempt target |

Reading: the brief's "≈5.21 simultaneous" describes **500 completed**
conversations. Under the owner's **500 attempts/day** target and a 30 % answer
rate the average load is ≈1.6 simultaneous conversations; peaks, retries,
ringing and safety margin sit **above** every average here. Answer rates are
**assumptions for planning, not measurements** — the first real number must come
from an owner-approved pilot (B-07).

Attempt throughput ≠ connected load: at answer rate A the platform issues
500 API-accepted attempts/day regardless of answers; ringing/connecting
reservations and connected-model capacity are tracked as **different resources**
(§13 requirement; reservation path implemented in `reserve_outbound_call`).

## 3. Windows, limits, dedup

* Calling windows: `allowed_weekdays` (0 = Monday), wrap-midnight handling,
  contact timezone when `respect_contact_timezone` — enforced per attempt in
  `handle_campaign_tick` (tested: defer + `skip_reason`, no attempt burned).
* Channel/number/provider/machine/model/recipient limits: independent limit
  families per §13. Implemented today: **tenant `max_concurrent_calls`**
  (atomic, `BEGIN IMMEDIATE`). Others (per-number, per-provider quotas) are
  Phase C and must be read from provider configuration — **never hardcoded**
  from possibly stale Meta quota tables (brief §11/§12).
* Opt-out/suppression stops queued contacts across the relevant identity;
  campaign restart must not clear suppression (Phase C acceptance).

## 4. Resource load (measured where possible)

| Resource | Measurement | Implication |
|---|---|---|
| CPU/RAM for orchestration (campaign worker, API, SQLite) | Host: 2 threads / 3.9 GB; API + worker idle footprint fits (suite of 159 tests + API runs in ~19 s wall on this host) | Orchestration for ≈1–5 concurrent sessions is comfortable |
| CPU/RAM for **local** LLM+STT+TTS | API startup warnings: local models need 10–30 GB disk and will not run at conversational latency on 2 threads / 3.9 GB / no GPU | Local voice runtime **UNAVAILABLE on this host** (B-03). Text slice unaffected |
| Network | Signalling + (Phase B) audio for 1–5 sessions is negligible; Meta webhook/API calls are small JSON | Not a constraint at design target |
| Storage (recordings/transcripts) | Not yet produced (no real calls). SQLite WAL today | Backup/restore sizing (Phase B) must include recordings once they exist |
| Provider quotas | Meta limits are dynamic — read at dispatch time from provider/policy config, pause when status unknown (brief §11) | No numeric quota is copied into code |

## 5. Costs

| Item | Estimate | Basis |
|---|---|---|
| Local models (if hardware allowed) | €0 licence cost | Permissive licenses only (`docs/RESEARCH_MATRIX.md`); no paid AI authorized |
| External AI | **€0 — disabled** (`external_ai` flag off, backend-enforced) | Owner decision |
| WhatsApp conversation/call pricing | **Not pinned here.** Meta's rate card varies by market and changes; pull the current rate from Meta at campaign time and record actual costs from provider invoices | Never fabricate a price |
| This host's voice runtime | Blocked by hardware (B-03), not by budget | — |

## 6. Recommended tested concurrency cap

| Tier | Cap | Basis |
|---|---|---|
| **Default now** | **1** concurrent session | Matches detected profile `max concurrent calls=1` and the `or 1` policy; no load test has been run |
| Raise to 2–5 | Only after **load tests with isolated simulated media/fixtures** on the actual deployment (Phase D), measuring latency p50/p95 per language against the goals p50 ≤ 1.5 s, p95 ≤ 2.5 s (goals, not claims) | §13: "Raise it only after load tests on the actual deployment" |
| Simulated vs real | Simulated results are reported as simulated. **500 simulated calls are never reported as 500 successful WhatsApp calls** | Brief §13 / §21 |

## 7. Evidence status

| Item | Status |
|---|---|
| Arithmetic above | PASS (reproducible from this sheet's formulas) |
| Host hardware detection | PASS (startup log 2026-12-21) |
| Atomic reservation at concurrency 1 | PASS (`tests/integration/test_capacity.py`, 2/2) |
| Answer-rate / duration distributions | **NOT_RUN** — needs an approved pilot (B-07) |
| Load test at 2–5 sessions | **NOT_RUN** — Phase D, simulated media (B-06/B-09) |
| Real 500-attempt day | **BLOCKED** — owner approval, permission checks, B-01/B-02 |
