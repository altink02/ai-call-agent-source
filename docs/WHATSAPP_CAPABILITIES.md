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
