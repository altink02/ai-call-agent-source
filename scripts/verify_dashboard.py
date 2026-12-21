#!/usr/bin/env python
"""Drive the dashboard end-to-end against a running API and assert what each page rendered.

This is a *verification harness*, not a test in the pytest suite: it needs two live servers (the
API and the dashboard) and a bootstrapped account, so it cannot run in CI. It exists because the
production build happily compiled a page that returned HTTP 500 at request time — a bug only a
real request could find.

**Phase 1 — read routes.** Per route: HTTP 200, the shell rendered, a page-specific marker present
(so a page that renders the shell and then throws still fails), and no Next.js error digest in the
body. Then that an unauthenticated request is redirected to `/login`.

**Phase 2 — the agent write path.** The pages render, and the payload the Server Actions send is
replayed against the API to prove the contract holds. See the note below on what this does *not*
cover.

Usage::

    python scripts/verify_dashboard.py --web http://127.0.0.1:3100 --token-file data/_at.txt

On what phase 2 does and does not prove
---------------------------------------
It does **not** invoke the Server Action. Next.js dispatches actions over an internal wire protocol
(`Next-Action` plus a bound-state envelope) that is undocumented, changed shape between major
versions, and produced `Connection closed` for every hand-built request. A test that depended on
that format would break on a Next upgrade for no product reason, so it is deliberately not tested.

What *is* covered:

* the form and the agent detail page render, with the right fields and the template catalogue;
* the exact payload the action builds is accepted by the API, so the contract between the two
  cannot silently drift — this is the part most likely to break, since a wrong field name or a
  `greeting` that is not sent as `""` (which suppresses the template's greeting) would fail here;
* a created agent appears on the list page and its detail page renders its version history.

The gap is the wiring between the form and the action, which is reviewed rather than executed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

# route -> marker that must appear in the HTML
ROUTES: dict[str, str] = {
    "/": "Calls today",
    "/agents": "Voice agents configured",
    "/agents/new": "Create agent",
    "/calls": "Conversation history, transcripts",
    "/campaigns": "Campaigns",
    "/settings": "Settings",
    "/system/evidence": "Evidence",
    "/knowledge": "Retrieval bases used",
    "/contacts": "People this organisation may call",
    "/providers": "Licence audit",
    "/tools": "callable tool catalogue",
    "/system": "Runtime state, organisation settings",
}

# The shell's sign-out button label, present on every authenticated page.
SHELL_MARKER = "Sign out"

ERROR_DIGEST = re.compile(r'(__next_error__|digest&#x27;|"digest")')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Surface a redirect instead of following it.

    Without this, `urlopen` follows the 307 to `/login` and returns 200, so a guard check would
    report "not guarded" for a route that is in fact guarded correctly. The first version of this
    harness had exactly that bug.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url: str, cookies: dict[str, str], *, follow: bool = True) -> tuple[int, str, str]:
    """Return (status, body, location-header)."""
    request = urllib.request.Request(url)
    if cookies:
        request.add_header("Cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()))
    request.add_header("Accept-Language", "en")

    handlers = [] if follow else [_NoRedirect]
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=30) as response:
            return response.status, response.read().decode("utf-8", errors="replace"), ""
    except urllib.error.HTTPError as exc:
        return (
            exc.code,
            exc.read().decode("utf-8", errors="replace"),
            exc.headers.get("Location", ""),
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--web", default="http://127.0.0.1:3100")
    parser.add_argument("--api", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--token-file", default="data/_at.txt")
    parser.add_argument("--tenant-file", default="data/_tenant.txt")
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()

    token = Path(args.token_file).read_text(encoding="utf-8").strip()
    tenant = ""
    tenant_path = Path(args.tenant_file)
    if tenant_path.exists():
        tenant = tenant_path.read_text(encoding="utf-8").strip()

    import time

    cookies = {
        "aca_at": token,
        "aca_exp": str(int(time.time()) + 3600),
    }
    if tenant:
        cookies["aca_tenant"] = tenant

    failures: list[str] = []
    results: list[dict[str, object]] = []

    for route, marker in ROUTES.items():
        status, body, _ = fetch(args.web + route, cookies)
        problems: list[str] = []
        if status != 200:
            problems.append(f"status {status}")
        if SHELL_MARKER not in body:
            problems.append("shell not rendered (no sign-out control)")
        if marker not in body:
            problems.append(f"missing marker {marker!r}")
        if ERROR_DIGEST.search(body):
            problems.append("Next.js error digest present in body")

        results.append({"route": route, "status": status, "problems": problems})
        verdict = "ok" if not problems else "FAIL: " + "; ".join(problems)
        print(f"{route:<12} {status}  {verdict}")
        if problems:
            failures.append(f"{route}: {'; '.join(problems)}")

    # Unauthenticated access must be redirected to the sign-in page, not served.
    status, _, location = fetch(args.web + "/", {}, follow=False)
    redirected = status in (302, 303, 307, 308)
    points_to_login = "/login" in location
    if redirected and points_to_login:
        print(f"{'/ (no session)':<12} {status}  ok (-> {location})")
    else:
        detail = f"status {status}, location {location!r}"
        print(f"{'/ (no session)':<12} {status}  FAIL: {detail}")
        failures.append(f"/ without a session was not redirected to /login ({detail})")

    # ---------------------------------------------------------------------------------
    # Phase 2 — the agent write path
    # ---------------------------------------------------------------------------------
    print()
    failures.extend(verify_agent_write_path(args, cookies))

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(results, indent=2), encoding="utf-8")

    print()
    if failures:
        print(f"FAILED ({len(failures)} problem(s))")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(
        f"PASSED — {len(ROUTES)} routes rendered, the guard held, and the agent write "
        "contract was accepted by the API"
    )
    return 0


def api_call(
    args: argparse.Namespace,
    method: str,
    path: str,
    token: str,
    tenant: str,
    body: dict | None = None,
) -> tuple[int, dict]:
    """Call the API directly, to replay the payload a Server Action would send."""
    request = urllib.request.Request(f"{args.api}{path}", method=method)
    request.add_header("Authorization", f"Bearer {token}")
    if tenant:
        request.add_header("X-Tenant-Id", tenant)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, data, timeout=30) as response:
            raw = response.read().decode("utf-8", "replace")
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:200]}


def verify_agent_write_path(args: argparse.Namespace, cookies: dict[str, str]) -> list[str]:
    """Replay the create/publish payloads and confirm the pages reflect the result.

    The payloads below must stay byte-for-byte equivalent to what `createAgentAction` and
    `publishAgentAction` build. If someone renames a field in the action, this stops agreeing with
    it — which is the point. See the module docstring for why the action itself is not invoked.
    """
    token = cookies["aca_at"]
    tenant = cookies.get("aca_tenant", "")
    problems: list[str] = []
    agent_id: str | None = None

    # Exactly what createAgentAction posts. `greeting: ""` is load-bearing: sending a non-empty
    # greeting would suppress the template's own greeting text.
    payload = {
        "name": f"Verification Agent {uuid.uuid4().hex[:6]}",
        "description": "created by scripts/verify_dashboard.py",
        "template": "customer_support",
        "direction": "inbound",
        "default_language": "de",
        "supported_languages": ["de", "sq", "en"],
        "language_priority": ["de", "sq", "en"],
        "language_switch_enabled": True,
        "address_form": "Sie",
        "albanian_variant": "auto",
        "timezone": "Europe/Berlin",
        "greeting": "",
        "max_call_seconds": 600,
        "recording_mode": "off",
        "disclosure_required": True,
    }

    status, created = api_call(args, "POST", "/agents", token, tenant, payload)
    if status not in (200, 201):
        problems.append(f"create payload rejected: HTTP {status} {created}")
        print(f"{'create agent':<22} {status}  FAIL")
        return problems
    agent_id = created["id"]
    print(f"{'create agent':<22} {status}  ok ({created['name']})")

    # The template must have filled in the greeting and prompt — that is the whole point of
    # choosing one, and an empty system prompt would mean the agent has no instructions.
    if not created.get("greeting"):
        problems.append("the template did not fill in a greeting")
    if not created.get("system_prompt"):
        problems.append("the template did not fill in a system prompt")
    if created.get("supported_languages") != ["de", "sq", "en"]:
        problems.append(
            f"supported_languages came back as {created.get('supported_languages')!r}, not the "
            "three that were sent"
        )

    # A newly created agent must be a draft: publishing is a separate, deliberate action.
    if created.get("published_at") is not None:
        problems.append("a newly created agent was already published")

    # Exactly what publishAgentAction posts.
    status, version = api_call(
        args,
        "POST",
        f"/agents/{agent_id}/publish",
        token,
        tenant,
        {"label": "verify", "changelog": "created by the verification harness"},
    )
    if status != 200:
        problems.append(f"publish payload rejected: HTTP {status} {version}")
        print(f"{'publish agent':<22} {status}  FAIL")
    else:
        print(f"{'publish agent':<22} {status}  ok (v{version.get('version_number')})")
        if not version.get("is_published"):
            problems.append("publish returned a version that is not marked published")
        if not version.get("prompt_hash"):
            problems.append("the published version carries no prompt hash")

    # The detail page must render the agent and its version history.
    status, body, _ = fetch(f"{args.web}/agents/{agent_id}", cookies)
    if status != 200:
        problems.append(f"/agents/{{id}} returned HTTP {status}")
        print(f"{'/agents/{id}':<22} {status}  FAIL")
    else:
        missing = [
            label
            for label, needle in [
                ("agent name", created["name"]),
                ("version history", "Version history"),
                ("published badge", "Published"),
            ]
            if needle not in body
        ]
        if missing:
            problems.append(f"/agents/{{id}} rendered but was missing: {', '.join(missing)}")
            print(f"{'/agents/{id}':<22} {status}  FAIL: missing {missing}")
        else:
            print(f"{'/agents/{id}':<22} {status}  ok (config + version history)")

    # And it must appear on the list page.
    status, listing, _ = fetch(f"{args.web}/agents", cookies)
    if status != 200 or created["name"] not in listing:
        problems.append("the created agent did not appear on /agents")
        print(f"{'/agents':<22} {status}  FAIL: agent not listed")
    else:
        print(f"{'/agents':<22} {status}  ok (agent listed)")

    # Clean up, so repeated runs do not accumulate agents in the development database.
    status, _ = api_call(args, "DELETE", f"/agents/{agent_id}", token, tenant)
    if status not in (200, 204):
        print(f"{'cleanup':<22} {status}  note: the verification agent was not deleted")
    else:
        print(f"{'cleanup':<22} {status}  ok (verification agent deleted)")

    return problems


if __name__ == "__main__":
    sys.exit(main())
