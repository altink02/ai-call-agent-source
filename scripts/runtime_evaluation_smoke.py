#!/usr/bin/env python3
"""Phase-A runtime evaluation slice for the §3 Pipecat-vs-LiveKit decision.

Runs *offline* against an installed ``pipecat-ai`` (the evaluation used
``pipecat-ai==1.19.0`` with the ``[webrtc]`` extra, matching git tag v1.19.0).
It proves the pieces of the WhatsApp transport that do not need a WhatsApp
Business account, and it proves by API surface that outbound call initiation is
NOT part of the transport — the gap the brief warns about:

    "Build outbound support explicitly rather than assuming an incoming-call
    example supplies it."

Checks (all local, no network):
  1. WhatsApp transport imports (webhook client + Cloud API wrapper).
  2. Meta verification-challenge handling (``handle_verify_webhook_request``).
  3. HMAC-SHA256 webhook signature validation accepts a good signature and
     rejects a forged one (``hmac.compare_digest`` path).
  4. Webhook payload parsing into the typed connect-call model.
  5. SDP filtering used before answering (``_filter_sdp_for_whatsapp``).
  6. API surface inventory: ``answer``/``reject``/``terminate`` exist,
     no outbound ``create``/``initiate`` call method exists.

Exit codes: 0 = all checks passed, 1 = a check failed, 2 = pipecat-ai not
installed (install with ``pip install 'pipecat-ai[webrtc]==1.19.0'``).

What this deliberately does NOT claim: live media, real ringing/answer, or
outbound calling. Those require a WhatsApp Business Account, a Meta app with
calling enabled, and a public HTTPS webhook — recorded as BLOCKED in
docs/BLOCKER_LOG.md.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys


def _result(name: str, ok: bool, detail: str) -> dict:
    return {"check": name, "ok": ok, "detail": detail}


async def main() -> int:
    try:
        from pipecat.transports.whatsapp.api import (  # noqa: F401
            WhatsAppApi,
            WhatsAppConnectCall,
            WhatsAppWebhookRequest,
        )
        from pipecat.transports.whatsapp.client import WhatsAppClient
    except ImportError as exc:
        print(f"pipecat-ai not installed: {exc}", file=sys.stderr)
        print("install: pip install 'pipecat-ai[webrtc]==1.19.0'", file=sys.stderr)
        return 2

    import aiohttp

    results: list[dict] = []

    # 1. Imports already succeeded above.
    results.append(_result("whatsapp_transport_imports", True, "WhatsAppClient + WhatsAppApi"))

    async with aiohttp.ClientSession() as session:
        client = WhatsAppClient(
            whatsapp_token="eval-token",
            phone_number_id="eval-phone",
            session=session,
            whatsapp_secret="eval-app-secret",
        )

        # 2. Meta's verification challenge (GET webhook setup) — good token passes,
        #    a mismatched token must raise.
        verify_params = {
            "hub.mode": "subscribe",
            "hub.verify_token": "eval-token",
            "hub.challenge": "12345",
        }
        try:
            challenge = await client.handle_verify_webhook_request(
                verify_params, "eval-token"
            )
            verify_ok, verify_detail = challenge == 12345, f"returned {challenge!r}"
        except Exception as exc:
            verify_ok, verify_detail = False, f"valid token rejected: {exc}"
        results.append(_result("webhook_verification_challenge", verify_ok, verify_detail))
        try:
            await client.handle_verify_webhook_request(verify_params, "wrong-token")
            token_ok, token_detail = False, "wrong verify token accepted"
        except Exception as exc:
            token_ok, token_detail = True, f"wrong verify token raised: {exc}"
        results.append(_result("webhook_verify_token_mismatch_rejected", token_ok, token_detail))

        # 3. Signature validation: good passes, forged raises.
        payload = json.dumps(
            {"entry": [{"changes": [{"value": {"messaging_product": "whatsapp"}}]}]}
        ).encode()
        good = "sha256=" + hmac.new(
            b"eval-app-secret", payload, hashlib.sha256
        ).hexdigest()
        try:
            await client._validate_whatsapp_webhook_request(payload, good)
            good_ok = True
            good_detail = "valid signature accepted"
        except Exception as exc:
            good_ok = False
            good_detail = f"valid signature rejected: {exc}"
        results.append(_result("signature_accepts_valid", good_ok, good_detail))

        try:
            await client._validate_whatsapp_webhook_request(payload, "sha256=deadbeef")
            forged_ok, forged_detail = False, "forged signature accepted"
        except Exception as exc:
            forged_ok, forged_detail = True, f"forged signature raised: {exc}"
        results.append(_result("signature_rejects_forged", forged_ok, forged_detail))

        # 4. Typed parsing of an inbound connect-call webhook body.
        body = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "waba-eval",
                    "changes": [
                        {
                            "field": "calls",
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {
                                    "display_phone_number": "499999999",
                                    "phone_number_id": "eval-phone",
                                },
                                "contacts": [
                                    {
                                        "profile": {"name": "Eval Caller"},
                                        "wa_id": "491701234567",
                                    }
                                ],
                                "calls": [
                                    {
                                        "id": "wamid.EVAL",
                                        "from": "491701234567",
                                        "to": "499999999",
                                        "event": "connect",
                                        "timestamp": "2026-12-21T19:45:00Z",
                                        "direction": "inbound",
                                        "session": {
                                            "sdp": "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\n",
                                            "sdp_type": "offer",
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                }
            ],
        }
        parsed = WhatsAppWebhookRequest.model_validate(body)
        call = parsed.entry[0].changes[0].value.calls[0]
        results.append(
            _result(
                "inbound_connect_call_parses",
                call.event == "connect" and call.session.sdp_type == "offer",
                f"call id={call.id} event={call.event} from={call.from_} "
                f"direction={call.direction}",
            )
        )

        # 5. SDP filtering applied before the answer is sent to Meta.
        filtered = client._filter_sdp_for_whatsapp(call.session.sdp)
        results.append(
            _result(
                "sdp_filter_runs",
                isinstance(filtered, str) and filtered.startswith("v=0"),
                f"{len(call.session.sdp)} -> {len(filtered)} bytes",
            )
        )

        # 6. API surface: inbound lifecycle only — outbound initiation absent.
        api_methods = {m for m in dir(WhatsAppApi) if not m.startswith("_")}
        client_methods = {m for m in dir(WhatsAppClient) if not m.startswith("_")}
        required_inbound = {
            "answer_call_to_whatsapp",
            "reject_call_to_whatsapp",
            "terminate_call_to_whatsapp",
        }
        results.append(
            _result(
                "inbound_lifecycle_methods_present",
                required_inbound <= api_methods,
                f"present={sorted(required_inbound & api_methods)}",
            )
        )
        outbound_markers = {
            m
            for m in api_methods | client_methods
            if any(tok in m.lower() for tok in ("outbound", "start_call", "create_call", "initiate"))
        }
        results.append(
            _result(
                "outbound_initiation_absent",
                not outbound_markers,
                "no create/initiate/outbound call method in WhatsAppApi or WhatsAppClient"
                if not outbound_markers
                else f"unexpected markers: {sorted(outbound_markers)}",
            )
        )

        # Lifecycle maps + defaults that Phase C will build on.
        results.append(
            _result(
                "call_state_maps_ready",
                isinstance(client._ongoing_calls_map, dict)
                and len(client._ice_servers) >= 1,
                f"ongoing_calls={len(client._ongoing_calls_map)} "
                f"ice[0]={client._ice_servers[0].urls}",
            )
        )

    passed = sum(1 for r in results if r["ok"])
    print(json.dumps({"passed": passed, "total": len(results), "results": results}, indent=2))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
