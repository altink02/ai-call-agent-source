# WhatsApp outbound calling — contract, implementation, launch checklist

**Status: control plane implemented and tested; live placement BLOCKED on
account prerequisites (B-01/B-02). Nothing here is claimed as live-verified.**

This document records the official Meta contract the code implements, where
each piece lives, and the exact checklist that flips outbound from BLOCKED to
placeable. Sources were fetched 2026-12-21 (links at the end).

---

## 1. The API that makes outbound real

WhatsApp *Business-initiated calls* (BIC) are an official part of the Cloud
API Calling surface (launched 2025-07-15). The app places the call:

```
POST https://graph.facebook.com/<version>/<PHONE_NUMBER_ID>/calls
Authorization: Bearer <token>
{
  "messaging_product": "whatsapp",
  "to": "491701234567",                 // digits only, no "+"
  "action": "connect",
  "session": { "sdp_type": "offer", "sdp": "<RFC 8866 SDP, OPUS>" },
  "biz_opaque_callback_data": "<call-row UUID, ≤512 chars>"
}
→ 200 { "id": "wacid.…" }
```

Then the webhook loop (all delivered to `POST /api/v1/whatsapp/webhook`):

| Event | Payload | Our action |
|---|---|---|
| **Call Connect** | `session.sdp` = Meta's SDP **answer** + echoed `biz_opaque_callback_data` | persist to durable inbox (`CallEvent wa.sdp.answer`), apply to the local `RTCPeerConnection` |
| **Call Status** | `status`: `RINGING` \| `ACCEPTED` \| `REJECTED` | advance `Call.state`; on ACCEPTED fire the conversation loop; on REJECTED → `FAILED`/`NO_ANSWER` + unanswered counter |
| **Call Terminate** | `start_time`, `end_time`, `status: Completed\|Failed` | finalise: duration, `COMPLETED` (answered) or `FAILED` (not), campaign row bookkeeping, reset unanswered counter when answered |
| **Call permission reply** (messages channel) | `interactive.call_permission_reply` `{response, is_permanent, expiration_timestamp, response_source}` | fold into `call_permissions` row |

Terminate (our side, required for pricing accuracy even after RTCP BYE):

```
POST …/calls  { "messaging_product": "whatsapp", "call_id": "wacid.…", "action": "terminate" }
```

Permission request (free-form interactive, inside a customer-service window;
templates required outside it):

```
POST …/messages
{ "messaging_product": "whatsapp", "to": "…", "type": "interactive",
  "interactive": { "type": "call_permission_request",
                   "action": { "name": "call_permission_request" },
                   "body": { "text": "…" } } }
```

**Error codes that drive our state machine:**

* `138006` — no call permission for the user → `NoCallPermission` → contact
  FAILED, permission mirrored to `REVOKED` (Meta is authoritative).
* `138013` — business-initiated calling unavailable for this business number
  (country) → `CountryNotSupported`.

## 2. Permission rules (encoded in `app/services/wa_calling.py`)

* No grant → no call. Checked **immediately before dispatch** (campaign tick
  and manual dial), not only at import: grants expire and get revoked.
* Temporary grants: 7 calendar days (`expires_at`; no webhook on natural
  expiry — validity is evaluated at dispatch).
* Permanent grants: until the user revokes.
* Request throttle: **1 / 24 h and 2 / 7 rolling days** per user (rolling 24 h
  is enforced from `request_sent_at`, not calendar days).
* 2 consecutive unanswered → user prompted to reconsider; **4 → auto-revoke**
  (arrives as `reject` + `response_source: automatic`; our local counter stops
  dispatch at 4 as a belt-and-braces mirror).
* A connected call resets the unanswered counter.
* Campaigns **never send permission requests automatically** — a cold message
  asking for permission is itself unsolicited contact. Requests are
  operator-initiated from the contact row.

## 3. Where the code lives

| Piece | Module |
|---|---|
| Graph client (connect/terminate/permission message), error mapping, readiness probes, permission state machine | `apps/api/app/services/wa_calling.py` |
| WebRTC media: aiortc peer connection, SDP offer, answer application, cross-process answer inbox poll, conversation-hook registry | `apps/api/app/services/wa_media.py` |
| Placement orchestration (offer → Graph → answer → `RINGING`; honest failure + terminate on timeout) | `call_service.place_whatsapp_call` |
| Transport selection: WhatsApp first, SIP/PSTN fallback; combined readiness reason | `call_service.transport_ready`, `active_transport_kind` |
| Permission dispatch gate | `call_service.wa_permission_gate` (tick + `/calls/outbound`) |
| Inbound webhook: verify challenge, raw-body HMAC, strict `phone_number_id` → tenant mapping, event → state machine, dedup/idempotency | `apps/api/app/api/v1/whatsapp.py` + `schemas/whatsapp.py` |
| Worker: permission gate before dispatch; placement after reserve; transient-error requeue vs terminal failure | `apps/api/app/worker.py` (`handle_campaign_tick`) |
| Permission endpoints (status + operator-initiated request, throttled) | `GET/POST /contacts/{id}/call-permission` |
| Schema | `call_permissions` table, `calls.wa_call_id`, `phone_numbers.wa_phone_number_id` (migration `e3b845b91a4f`) |
| UI | contacts "WhatsApp calls" pill + request action; Settings → WhatsApp readiness card; campaigns transport-honesty banner; `channels.whatsapp` on `/system/capabilities` |
| Tests | `tests/integration/test_wa_outbound.py` (27 tests) |

**Media honesty:** a placement only starts when the *conversation loop*
(`wa_media.register_conversation`, attached by the voice worker) is present —
a call that would ring a real person into silence is never placed. Until the
voice worker attaches it, dispatch defers with that exact reason.

**Process topology:** media sessions are in-memory. The webhook persists every
SDP answer to the durable `CallEvent` inbox *before* trying the local peer
connection, and placement polls that inbox — so offer and answer can land in
different processes. A restart mid-call fails the call honestly ("media
session lost") rather than pretending audio flowed.

## 4. Launch checklist (each item flips a specific guard)

| # | Prerequisite | Where checked | Status |
|---|---|---|---|
| 1 | WABA + Meta app, business number **on Cloud API** (not the Business app), calling enabled on the number | account | BLOCKED (no account) |
| 2 | `WHATSAPP_TOKEN` (whatsapp_business_messaging) | `account_readiness` | BLOCKED (unset) |
| 3 | `WHATSAPP_PHONE_NUMBER_ID` | `account_readiness` | BLOCKED (unset) |
| 4 | `WHATSAPP_APP_SECRET` (signature verification) + `WHATSAPP_VERIFY_TOKEN` (challenge) | `account_readiness` + webhook rejects unsigned | BLOCKED (unset) |
| 5 | `WHATSAPP_BUSINESS_COUNTRY` set and **not** US/CA/EG/VN/NG | `account_readiness` (unknown ⇒ blocked) | BLOCKED (unset) |
| 6 | Messaging limit ≥ 2,000 business-initiated conversations / 24 h | Meta-side (cannot be probed offline) | BLOCKED (new accounts start at 250) |
| 7 | Valid **payment method / credit line** on the WABA (BIC billed per 6-second pulse) | Meta-side — **no spending authorized** | BLOCKED (owner budget decision) |
| 8 | Webhook subscribed to the `calls` field, publicly reachable HTTPS URL | Meta-side + route exists | BLOCKED (public URL) |
| 9 | aiortc installed (SDP provider) | `account_readiness` | DONE (dep declared) |
| 10 | Voice-worker conversation loop attached | `conversation_ready` | BLOCKED (Phase B voice worker) |
| 11 | Per-contact call permission granted | `wa_permission_gate` per dispatch | per contact (UI to request) |
| 12 | Consent/DNC/window (existing compliance) | `evaluate_outbound` | DONE (existing) |

Volume limits to respect at launch (Meta): 10,000 new BIC calls / 24 h per
number; 100 connected BIC per business+user pair / 24 h (5 on the lowest tier);
1,000 concurrent inbound. The capacity worksheet's ~500 attempts/day target
sits well inside these.

## 5. What "done" will look like (never claimed before it happens)

A real consented test call with provider event ids: `wacid` in `calls.wa_call_id`,
webhook sequence connect → RINGING → ACCEPTED → terminate with measured
duration, media RTP observed on the aiortc peer, actual cost recorded from the
Meta invoice. Simulated or mocked handshakes never count — they only prove the
plumbing, and the tests say so.

## 6. Sources (fetched 2026-12-21)

* Meta — Cloud API Calling overview: https://developers.facebook.com/documentation/business-messaging/whatsapp/calling
* Meta — Business-initiated calls (connect/status/terminate, `biz_opaque_callback_data`): https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/business-initiated-calls
* Meta — User call permissions (request/reply payloads, throttles, auto-revoke): https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/user-call-permissions
* Meta — Messages reference (interactive `call_permission_request`): https://developers.facebook.com/docs/whatsapp/cloud-api/reference/messages/
* Twilio — WhatsApp Business Calling (country exclusions, permission lifecycle): https://www.twilio.com/docs/voice/whatsapp-business-calling
* Dualhook — calling API reference + permissions (webhook shapes, limits): https://dualhook.com/docs/calling-api-reference · https://dualhook.com/docs/calling-permissions
