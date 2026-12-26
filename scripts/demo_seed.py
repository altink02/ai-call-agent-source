#!/usr/bin/env python
"""Seed a throwaway demo database with realistic content and print a working login token.

Why this exists: `README.md` and `docs/demo/index.html` both show screenshots of a working console,
and the only honest way to produce them is to render the real UI from a real API. Doing that against
`data/dev.db` would risk a developer's working data and would photograph whatever half-finished state
happens to be there. So the screenshots are taken against a **dedicated** database with **known**
content, created by this script.

**It drives the public HTTP API, not the ORM.** That is deliberate: the fixture therefore exercises
the same setup → login → create → publish path a real operator walks, so if the API is broken the
fixture fails loudly instead of quietly writing rows the API could never have produced.

Nothing here is a product feature. It is a documentation fixture.

Usage::

    # 1. start an API on a scratch database
    DATABASE_URL=sqlite+aiosqlite:///./data/demo-shots.db \\
      python -m uvicorn app.main:app --port 8137 --app-dir apps/api

    # 2. seed it
    python scripts/demo_seed.py --base-url http://127.0.0.1:8137

    # 3. capture screenshots with the printed token
    python scripts/capture_screenshots.py --web http://127.0.0.1:3100 --token <token>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEMO_EMAIL = os.environ.get("DEMO_EMAIL", "operator@nordwind.example")
DEMO_ORG = "Nordwind Callcenter GmbH"
DEMO_SLUG = "nordwind"


def demo_password() -> str:
    """Read the fixture credential from the environment.

    Deliberately not a literal in this file: a committed credential -- even a throwaway one for a
    scratch database -- trains people to ignore credential warnings, and a secret scanner cannot
    tell a demo password from a real one. Generate one with `python -c "import secrets;
    print(secrets.token_urlsafe(18))"` if you do not have one to hand.
    """
    value = os.environ.get("DEMO_PASSWORD")
    if not value:
        sys.stderr.write(
            "DEMO_PASSWORD is not set.\n"
            "This script creates a throwaway account on a scratch database; it still will not\n"
            "carry a credential in the repository. Set one for this shell only:\n\n"
            "  export DEMO_PASSWORD=\"$(python -c 'import secrets; print(secrets.token_urlsafe(18))')\"\n"
        )
        raise SystemExit(2)
    return value


SYSTEM_PROMPT = (
    "Du bist eine professionelle, höfliche Telefonassistentin für ein deutschsprachiges "
    "Callcenter.\n\n"
    "Regeln:\n"
    "- Antworte immer in der Sprache des Anrufers, kurz und natürlich.\n"
    "- Erfinde niemals Fakten. Wenn du etwas nicht weißt, sage es offen und biete einen Rückruf an.\n"
    "- Nenne zu Beginn, dass du ein KI-System bist.\n"
    "- Respektiere eine Abmeldung sofort und ohne Nachfragen."
)

# Realistic, mundane German call-centre content. A screenshot full of "Test Agent 1" would
# misrepresent what the console looks like in use, and lorem ipsum hides layout problems.
AGENTS: list[dict[str, str]] = [
    {
        "name": "Bestandskunden-Rückgewinnung",
        "description": "Win-back für auslaufende Mobilfunkverträge mit Rückgewinnungsangebot.",
        "language": "de",
        "greeting": (
            "Guten Tag, hier spricht die digitale Assistentin von Nordwind. Ich rufe an, weil Ihr "
            "Vertrag ausläuft – haben Sie kurz zwei Minuten?"
        ),
        "publish": True,
    },
    {
        "name": "Terminvereinbarung Innendienst",
        "description": "Qualifiziert Termine für den Außendienst und trägt sie ein.",
        "language": "de",
        "greeting": (
            "Schönen guten Tag, ich bin die digitale Terminassistenz. Ich möchte für Sie einen "
            "Beratungstermin vereinbaren – passt es Ihnen gerade?"
        ),
        "publish": True,
    },
    {
        "name": "Kundenzufriedenheits-Umfrage",
        "description": "Kurze NPS-Befragung nach Serviceabschluss, mit Eskalation.",
        "language": "de",
        "greeting": (
            "Guten Tag, ich rufe im Namen des Kundenservice an. Wir möchten kurz wissen, wie "
            "zufrieden Sie mit der letzten Bearbeitung waren."
        ),
        "publish": False,
    },
    {
        "name": "Zahlungserinnerung",
        "description": "Höfliche Erinnerung an offene Rechnungen mit Zahlungsoption.",
        "language": "de",
        "greeting": (
            "Guten Tag, ich melde mich im Auftrag der Buchhaltung zu einer offenen Rechnung. "
            "Hätten Sie kurz Zeit?"
        ),
        "publish": True,
    },
    {
        "name": "Rikthim i klientëve",
        "description": "Albanischsprachige Rückgewinnung für den Kosovo- und Albanienmarkt.",
        "language": "sq",
        "greeting": "Përshëndetje, po ju kontaktoj në emër të Nordwind. A keni dy minuta?",
        "publish": False,
    },
    {
        "name": "Appointment booking (EN)",
        "description": "English-language booking line for the export desk.",
        "language": "en",
        "greeting": "Good morning, this is the digital assistant from Nordwind. Do you have a minute?",
        "publish": True,
    },
]

CONTACTS = [
    ("Anna", "Schneider", "+4915112345601", "de"),
    ("Markus", "Weber", "+4915112345602", "de"),
    ("Fatime", "Krasniqi", "+4915112345603", "sq"),
    ("Thomas", "Fischer", "+4915112345604", "de"),
    ("Elena", "Meier", "+4915112345605", "de"),
]

DNC_NUMBERS = ["+4915112345699", "+4915112345698"]


def call(
    method: str,
    path: str,
    body: object | None = None,
    token: str | None = None,
    base: str = "",
) -> tuple[int, object]:
    """One API call. Returns (status, parsed_body_or_error_text). Never raises on 4xx/5xx."""
    req = urllib.request.Request(base + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    if data:
        req.data = data
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:500]
    except urllib.error.URLError as exc:
        return 0, f"could not reach the API: {exc}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8137")
    parser.add_argument(
        "--reuse",
        action="store_true",
        help="the database already has an account; just log in instead of running first-run setup",
    )
    args = parser.parse_args()
    base = args.base_url.rstrip("/") + "/api/v1"
    password = demo_password()

    status, body = call("GET", "/auth/setup-status", base=base)
    if status != 200:
        print(f"setup-status failed: {status} {body}")
        print("Is the API running against the scratch database?")
        return 1
    assert isinstance(body, dict)
    print(f"setup-status: needs_setup={body['needs_setup']} next_step={body['next_step']}")

    if body["needs_setup"]:
        status, body = call(
            "POST",
            "/auth/setup",
            {
                "email": DEMO_EMAIL,
                "password": password,
                "full_name": "Altin Berisha",
                "organization_name": DEMO_ORG,
                "organization_slug": DEMO_SLUG,
                "country_code": "DE",
                "timezone": "Europe/Berlin",
                "default_locale": "de",
                # The hardware warnings are real and are displayed, not suppressed.
                "accept_hardware_warnings": True,
            },
            base=base,
        )
        if status not in (200, 201):
            print(f"setup failed: {status} {body}")
            return 1
        assert isinstance(body, dict)
        token = body["access_token"]
        print(f"  created organisation '{DEMO_ORG}' and admin {DEMO_EMAIL}")
    else:
        status, body = call(
            "POST", "/auth/login", {"email": DEMO_EMAIL, "password": password}, base=base
        )
        if status != 200:
            print(f"login failed: {status} {body}")
            return 1
        assert isinstance(body, dict)
        token = body["access_token"]
        print(f"  logged in as {DEMO_EMAIL}")

    # ---- agents ------------------------------------------------------------------------------
    created, published = [], []
    for spec in AGENTS:
        status, res = call(
            "POST",
            "/agents",
            {
                "name": spec["name"],
                "description": spec["description"],
                "language": spec["language"],
                "greeting": spec["greeting"],
                "system_prompt": SYSTEM_PROMPT,
            },
            token=token,
            base=base,
        )
        if status not in (200, 201):
            print(f"  agent '{spec['name']}' FAILED: {status} {res}")
            continue
        assert isinstance(res, dict)
        created.append(spec["name"])
        if spec["publish"]:
            st, pub = call("POST", f"/agents/{res['id']}/publish", {}, token=token, base=base)
            if st in (200, 201):
                published.append(spec["name"])
            else:
                print(f"  publish '{spec['name']}' FAILED: {st} {pub}")
    print(f"agents: {len(created)} created, {len(published)} published")

    # ---- contacts ----------------------------------------------------------------------------
    made = 0
    for first, last, phone, locale in CONTACTS:
        st, res = call(
            "POST",
            "/contacts",
            {
                "first_name": first,
                "last_name": last,
                "phone": phone,
                "locale": locale,
            },
            token=token,
            base=base,
        )
        if st in (200, 201):
            made += 1
    print(f"contacts: {made}/{len(CONTACTS)} created")

    # ---- do-not-call -------------------------------------------------------------------------
    # The register lives at `/contacts/dnc` and takes a `DncReason` enum value, not free text.
    dnc = 0
    for number in DNC_NUMBERS:
        st, res = call(
            "POST",
            "/contacts/dnc",
            {
                "phone": number,
                "reason": "caller_request",
                "scope": "tenant",
                "note": "Der Anrufer hat der Kontaktaufnahme widersprochen (Art. 21 DSGVO).",
            },
            token=token,
            base=base,
        )
        if st in (200, 201):
            dnc += 1
        else:
            print(f"  dnc '{number}' FAILED: {st} {res}")
    print(f"do-not-call entries: {dnc}/{len(DNC_NUMBERS)} created")

    print()
    print("=" * 72)
    print(f"email    {DEMO_EMAIL}")
    print(f"password {password}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
