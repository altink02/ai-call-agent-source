# WhatsApp capabilities — what each channel actually does (V2 review §11)

**Rule this document exists for:** messaging, voice notes and calling are
THREE different capabilities with three different states. None of them is
live-verified in this repository, none of them is free, and no screen or
document may claim otherwise.

## Capability matrix

| Capability | Implementation state | Live state | Evidence |
| --- | --- | --- | --- |
| **Text messaging** (inbound webhook) | Webhook verification + HMAC signature check, explicit per-tenant inbound gate, message envelope parsed (`WaMessage`) — **message bodies are not parsed, stored or answered**; only interactive call-permission replies are folded into state | **Not live** — needs the owner's Meta credentials (BLOCKER B-01/B-02) | `apps/api/app/api/v1/whatsapp.py`, `apps/api/app/schemas/whatsapp.py`, settings test-connection + webhook registration |
| **Outbound message send** | Graph `POST /{phone_number_id}/messages` exists and is used for the call-permission request flow (`wa_calling.py`) | **Not live** — no credentials in this environment; no message was ever sent | `apps/api/app/services/wa_calling.py` |
| **Voice notes** (audio messages) | **Not implemented** — the webhook does not download or transcribe audio media; an inbound voice note is acknowledged by Meta's retry contract only as far as the envelope goes, and is not turned into a conversation | **Not implemented** — a known gap, not a pending test | schema has no audio body; no STT path from the webhook |
| **Business-initiated calling** | Control plane complete: permission request/reply state machine, connect/status/terminate webhooks, SDP offer/answer via aiortc, unanswered counters, launch checklist | **BLOCKED on account prerequisites** (B-01/B-02: WABA number on Cloud API with calling enabled + Meta approval). Outbound calling live test: **not run** | `docs/WHATSAPP_OUTBOUND.md`, `apps/api/app/services/wa_calling.py`, `wa_media.py` |
| **Campaign engine / 500-call target** | Implemented behind the same guards | **Not exercised live** — placement refuses without transport readiness | `docs/WHATSAPP_OUTBOUND.md` §4 |

## Official provider requirements (verified against Meta's docs, fetched 2026-12-21)

* Business-initiated calls are an official Cloud API surface; they require a
  WABA number **on the Cloud API** (not the Business app), calling enabled on
  that number, and per-call **user permission** from the customer (request →
  reply, throttles, auto-revoke).
* Meta publishes error `138013` for "business-initiated calling unavailable
  for this business number" — our mapping treats it as a hard stop, not a retry.
* Calling, messaging and media are **metered by Meta** — there is no free
  external calling path anywhere in this product, and none may be advertised.
* Sources and links: `docs/WHATSAPP_OUTBOUND.md` §6.

## Implementation plan (research only — V2.1 item 9; nothing implemented)

This is the execution order an owner-approved WhatsApp rollout would take.
**No step below has been executed**: no webhook registered, no credentials
requested, no billing activated, no customer contacted. Each phase ends at a
gate that only the owner can open (credentials/approval/money), so the plan
cannot silently progress into a live state.

**Phase 0 — prerequisites (owner, external).**
Meta business verification; a WABA number migrated to the Cloud API with
calling enabled; Cloud API access token + phone-number-id + app secret stored
as tenant secrets (never in the repo); a public HTTPS callback URL for
webhooks. Gate: tokens present AND `test-connection` returns verified — the
readiness UI must show *verified*, not *configured*.

**Phase 1 — inbound text (smallest live surface).**
Register `POST /api/v1/whatsapp/webhook` with Meta after Phase 0; run the
existing HMAC/verification test suite against Meta's subscription challenge;
flip the per-tenant inbound gate; observe one real inbound message land in the
envelope log (bodies still not stored — that decision needs its own privacy
review). Exit gate: one verified inbound round-trip, audit entry written.

**Phase 2 — outbound messages (permission flow only).**
Reuse the already-implemented `wa_calling.py` permission request/reply path
with a throwaway internal number the owner controls; watch the throttles and
auto-revoke rules from `docs/WHATSAPP_OUTBOUND.md` §2; confirm error `138013`
maps to hard stop. Exit gate: one owner-to-owner permission cycle, zero
customer contacts.

**Phase 3 — business-initiated calling.**
Follow `docs/WHATSAPP_OUTBOUND.md` §4 launch checklist item by item (each item
flips a specific guard); first live call only to the owner's own number;
campaign placement stays refused until transport readiness reports verified;
the 500-call target remains aspirational until Meta metering costs are
accepted in writing by the owner. Exit gate: one completed owner call with
connect/status/terminate webhooks observed.

**Phase 4 — voice notes (product decision first).**
Requires an explicit owner decision plus a privacy review (audio downloads,
STT of customer audio, retention) before any media download code exists; the
current documented gap stays visible in UI and docs until then.

**Continuous constraints (all phases):** metered-by-Meta costs surface in the
UI before any send; readiness never claims *connected* from a saved token;
every live claim in docs/UI is evidence-backed with the actual run id; no
phase may be executed from an unattended agent session.

## Honesty rules (pinned by review)

1. Readiness UI shows **configured vs verified vs blocked** — a saved token
   is never "connected" (see `settings/channels` readiness states and the
   `test-connection` action that actually calls Graph).
2. "Nothing was sent to Meta" is shown after save until an explicit action
   runs — registration and sends never happen automatically.
3. Outbound calling shows **"live test: not run (requires eligible Meta
   credentials and owner approval)"** until an owner-approved live call has
   actually completed.
4. Voice notes are a documented **gap**, not an implied feature: the docs and
   the handover say "not implemented" until an audio pipeline exists.
