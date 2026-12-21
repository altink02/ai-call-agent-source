"""Capture the dashboard screenshots used by README.md and docs/demo/index.html.

This is a **documentation fixture**, not part of the product and not part of the test suite. It
exists because both the README and the demo page claim screenshots of a working console, and the
only honest way to produce those is to drive the real UI against a real API.

Two things it deliberately does not do:

* It does not touch `data/dev.db`. It runs against a throwaway database created by
  `scripts/capture_demo.py`, so capturing screenshots can never damage a developer's working data.
* It does not fake UI state. Every pixel is rendered by Next.js from an API response.

**It signs in through the real login form.** The first version of this script hand-built the session
cookies, which was both fragile and dishonest: it bypassed the one code path a screenshot ought to
prove works. Signing in for real exercises `loginAction`, the API, and the cookie contract in
`lib/session.ts` — and if any of them breaks, this harness fails instead of quietly photographing a
redirect to `/login`.

Usage::

    python scripts/capture_screenshots.py --web http://127.0.0.1:3100 \\
        --email operator@nordwind.example --password "$DEMO_PASSWORD" \\
        --out docs/demo/screenshots
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Where the managed Node runtime and its workspace live, if this machine has one.
MANAGED_NODE_ROOT = Path.home() / ".workbuddy-ai" / "binaries" / "node"
NODE_WORKSPACE = MANAGED_NODE_ROOT / "workspace"


def find_node() -> Path | None:
    """Locate a Node binary, preferring the managed runtime.

    Deliberately *not* a hardcoded version path — see the same note in ``capture_demo.py``. Pinning
    ``versions/22.22.2-2`` broke the moment the managed runtime was updated to ``22.22.2-3``.
    """
    versions = MANAGED_NODE_ROOT / "versions"
    if versions.is_dir():
        candidates = sorted(
            (d / "node.exe" for d in versions.iterdir() if (d / "node.exe").is_file()),
            key=lambda p: p.parent.name,
            reverse=True,
        )
        if candidates:
            return candidates[0]
    found = shutil.which("node")
    return Path(found) if found else None


# Each entry: output filename, route, and a marker asserted against the rendered text. The marker is
# what stops a screenshot from silently capturing an error page or a login redirect and shipping.
#
# `viewport_only` is used for pages that legitimately render thousands of rows. `/tools` lists all
# 215 tools and is over 5 MB as a full-page capture -- far too large for a README, and unreadable at
# that height anyway. The headline statistic is at the top, so the first screen is the useful part.
SHOTS: list[dict[str, object]] = [
    {"file": "01-overview.png", "route": "/", "marker": "Overview"},
    {"file": "02-agents.png", "route": "/agents", "marker": "Agents"},
    {"file": "03-agent-new.png", "route": "/agents/new", "marker": "template"},
    {"file": "04-calls.png", "route": "/calls", "marker": "Calls"},
    {"file": "05-knowledge.png", "route": "/knowledge", "marker": "Knowledge"},
    {"file": "06-contacts.png", "route": "/contacts", "marker": "Contacts"},
    {"file": "07-providers.png", "route": "/providers", "marker": "Providers"},
    {"file": "08-tools.png", "route": "/tools", "marker": "Tools", "viewport_only": True},
    {"file": "09-system.png", "route": "/system", "marker": "System"},
]


def node_script(out_dir: Path, web: str, email: str, password: str, locale: str, width: int) -> str:
    """Build the Playwright driver. Kept as a string so the harness stays a single file."""
    return f"""
const {{ chromium }} = require('playwright-core');
const fs = require('fs');
const path = require('path');

const OUT = {json.dumps(str(out_dir))};
const WEB = {json.dumps(web)};
const EMAIL = {json.dumps(email)};
const PASSWORD = {json.dumps(password)};
const LOCALE = {json.dumps(locale)};
const WIDTH = {json.dumps(width)};
const SHOTS = {json.dumps(SHOTS)};

(async () => {{
  const executablePath = process.env.CHROMIUM_PATH || undefined;
  const browser = await chromium.launch({{ executablePath, args: ['--no-sandbox'] }});
  const context = await browser.newContext({{
    viewport: {{ width: 1440, height: 1000 }},
    deviceScaleFactor: 2,
    locale: 'en-GB',
  }});

  const page = await context.newPage();
  const problems = [];
  page.on('pageerror', e => problems.push('pageerror: ' + e.message));

  // ---- sign in through the real form -------------------------------------------------------
  await page.goto(WEB + '/login', {{ waitUntil: 'networkidle', timeout: 60000 }});

  // The console may open in German (the seeded organisation defaults to `de`), so select the field
  // by its stable `name` attribute rather than by its visible label.
  await page.fill('input[name="email"]', EMAIL);
  await page.fill('input[name="password"]', PASSWORD);
  await Promise.all([
    page.waitForURL(u => !u.pathname.startsWith('/login'), {{ timeout: 45000 }}).catch(() => {{}}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForLoadState('networkidle', {{ timeout: 45000 }}).catch(() => {{}});

  const signedIn = !page.url().includes('/login');
  const signInError = signedIn ? null : (await page.innerText('body')).slice(0, 400);
  if (!signedIn) {{
    await browser.close();
    console.log(JSON.stringify({{ signed_in: false, sign_in_error: signInError, results: [], problems }}));
    process.exit(0);
  }}

  // The console localises itself from the organisation's default locale. Force English so the
  // screenshots match the English README.
  await context.addCookies([{{ name: 'aca_locale', value: LOCALE, domain: 'localhost', path: '/' }}]);

  fs.mkdirSync(OUT, {{ recursive: true }});
  const results = [];

  for (const shot of SHOTS) {{
    try {{
      const resp = await page.goto(WEB + shot.route, {{ waitUntil: 'networkidle', timeout: 60000 }});
      await page.waitForTimeout(1400);

      const body = await page.innerText('body');
      results.push({{
        file: shot.file,
        route: shot.route,
        status: resp ? resp.status() : 0,
        marker: body.toLowerCase().includes(String(shot.marker).toLowerCase()),
        crashed: /Application error|Internal Server Error/i.test(body),
        isLogin: page.url().includes('/login'),
        len: body.length,
      }});
      await page.screenshot({{
        path: path.join(OUT, shot.file),
        fullPage: !shot.viewport_only,
      }});
    }} catch (err) {{
      results.push({{ file: shot.file, route: shot.route, error: String(err) }});
    }}
  }}

  await browser.close();
  console.log(JSON.stringify({{ signed_in: true, results, problems }}, null, 2));
}})().catch(e => {{ console.error('FATAL', e); process.exit(2); }});
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web", default="http://127.0.0.1:3100")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--out", default="docs/demo/screenshots")
    parser.add_argument("--locale", default="en")
    parser.add_argument("--width", type=int, default=1440)
    args = parser.parse_args()

    out_dir = (REPO_ROOT / args.out).resolve()
    driver = REPO_ROOT / ".screenshot-driver.cjs"
    driver.write_text(
        node_script(out_dir, args.web, args.email, args.password, args.locale, args.width),
        encoding="utf-8",
    )

    merged = dict(os.environ)
    merged["NODE_PATH"] = str(NODE_WORKSPACE / "node_modules")

    node = find_node()
    if node is None:
        driver.unlink(missing_ok=True)
        print("no Node.js runtime found (looked in the managed runtime and on PATH)")
        return 1

    try:
        proc = subprocess.run(
            [str(node), str(driver)],
            cwd=str(NODE_WORKSPACE),
            env=merged,
            capture_output=True,
            text=True,
        )
    finally:
        driver.unlink(missing_ok=True)

    if proc.stderr.strip():
        sys.stderr.write(proc.stderr[-2500:])
    if proc.returncode != 0:
        print(proc.stdout[-3000:])
        return proc.returncode

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        print("could not parse driver output:")
        print(proc.stdout[-3000:])
        return 1

    if not payload.get("signed_in"):
        print("SIGN-IN FAILED — the harness cannot photograph an unauthenticated console.")
        print("page said:", (payload.get("sign_in_error") or "")[:400])
        return 1

    results = payload["results"]
    bad = [
        r
        for r in results
        if r.get("error")
        or r.get("status") != 200
        or not r.get("marker")
        or r.get("crashed")
        or r.get("isLogin")
    ]
    print(f"\n{len(results) - len(bad)}/{len(results)} screenshots clean")
    for r in bad:
        why = ""
        if r.get("isLogin"):
            why = " -> redirected to /login"
        elif r.get("crashed"):
            why = " -> the page rendered an error screen"
        elif not r.get("marker"):
            why = " -> expected text was absent"
        print("  PROBLEM:", r, why)
    for p in payload.get("problems") or []:
        print("  PAGE ERROR:", p)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
