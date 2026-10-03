# Dashboard

The operator console for the AI Call Agent platform. Next.js 16 (App Router), React 19, TypeScript,
Tailwind v4. It runs in `apps/web` and talks to the API on the server side only.

---

## 1. What it is

Eleven routes. Every one of them renders real data from the API, and every one of them says so
explicitly when the API has no data, is degraded, or cannot be reached. Two of them write.

| Route | Purpose |
|---|---|
| `/login` | Sign-in, and first-run setup when no account exists |
| `/` | Overview: call metrics, component health, hardware, capabilities |
| `/agents` | Voice agents configured for the organisation |
| `/agents/new` | **Create** an agent from one of 25 use-case templates |
| `/agents/[id]` | Agent detail: configuration, **publish**, version history, **delete** |
| `/calls` | Call history and measured latency percentiles |
| `/knowledge` | Retrieval bases |
| `/contacts` | Contacts and the do-not-call list |
| `/providers` | Configured providers, the model catalogue, the licence audit |
| `/tools` | The callable tool catalogue, declared versus implemented |
| `/system` | Runtime state, organisation settings, members, audit trail |

Nine of these are read-only views. `/agents/new` and `/agents/[id]` are the write routes, and they
form the platform's core workflow: **create → configure → publish**, which is what makes an agent
able to take a call.

---

## 2. The write path

Writes are Server Actions in `app/actions/`, one module per resource. Three rules apply to all of
them, and all three come from the fact that a write is not a read:

**Validation is server-side, and the API's message is shown verbatim.** The browser also gets
`required` and `pattern` attributes, but those are convenience, not the check. The API owns the
rules — template validity, language consistency, phone lengths — and paraphrasing its messages would
lose the specific detail (the phone validator, for example, reports the national lengths it accepts).

**A failure returns state; it never redirects.** A redirect from inside a form submission discards
everything the operator typed. Only success navigates.

**A missing session returns a message, not a redirect.** Same reason: `requireSession()` redirects,
which is right for a page and wrong for an action. `getActionContext()` returns `null` instead and
the action decides.

### Publishing is separate from saving, deliberately

Calls run the **published** version, not the working copy. Publishing snapshots the configuration as
an immutable version with a label, a changelog and a prompt hash. The UI says so explicitly:

> Publishing snapshots the current configuration as a new immutable version. Calls use the published
> version, not your edits.

A newly created agent is a draft — the detail page shows a warning banner until it is published. If
editing an agent silently changed live traffic, the version history would be decoration rather than
a record of what was actually running.

### Templates do the heavy lifting

The create form fetches the template catalogue from the API rather than hard-coding it, so a
template added on the server appears without a frontend change — and the form cannot offer a
template the API would reject. Choosing one populates the greeting, the system prompt and the
suggested tool bindings server-side; the operator does not have to write a prompt to get a working
agent.

The action sends `greeting: ""` on purpose: a non-empty value would override the template's own
greeting, and overriding it is not what an empty field means.

---

## 3. How it authenticates

The browser never receives a token.

```
Browser ──cookie──> Next.js server ──Bearer JWT──> API
                    (httpOnly)
```

- **Tokens live in `httpOnly` cookies** set by the Next.js server (`aca_at`, `aca_rt`, `aca_exp`,
  `aca_tenant`). A cross-site scripting bug in a page cannot read them.
- **All API calls are server-side**, in Server Components and Server Actions. There is no CORS
  surface and no `Authorization` header in client JavaScript.
- **The refresh token is captured from the login response.** The API sets its refresh cookie scoped
  to `path=/api/v1/auth` on the *API's* origin, so a browser on the dashboard's origin would never
  send it. `lib/session.ts` reads it out of the `Set-Cookie` header and the dashboard rotates it
  itself.

### Token refresh

Access tokens last 60 minutes (`access_token_ttl_minutes`). `proxy.ts` — Next.js 16's rename of
`middleware` — refreshes the access token when it is inside a 60-second window of expiry, and writes
the new tokens onto the outgoing response. This has to happen before rendering, because a Server
Component cannot set a cookie.

Two things `proxy.ts` deliberately does **not** do:

- It is **not** the authorisation decision. It performs an optimistic redirect for a request with no
  session cookie at all — the pattern the Next.js authentication guide recommends. Every route
  re-checks the session server-side via `requireSession()`, and the API enforces permissions
  independently. A forged cookie gets past `proxy.ts` and is rejected by the API.
- It does **not** clear the session when the API is unreachable. Logging an operator out because the
  API restarted would be a worse outcome than one failed request.

### The three failure modes

`lib/context.ts` distinguishes them, because they need different responses:

| Situation | Behaviour |
|---|---|
| No session at all | `redirect('/login')` |
| Session rejected by the API (401/403) | `redirect('/login?reason=expired')` |
| API unreachable | Render the page with `me: null` and an inline error banner |

The third is the one that matters. An operator whose API has crashed must see *something* that tells
them so — not a blank page, and not an infinite redirect loop.

---

## 4. Internationalisation

English, German and Albanian (`en`, `de`, `sq`), switchable from the header. The choice is stored in
a cookie and revalidates the layout, so `<html lang>` changes too — screen readers and hyphenation
behave correctly rather than assuming English.

`lib/dictionaries.ts` holds all three. English is the reference locale: its key set defines the
TypeScript type, so **a missing translation in German or Albanian is a compile error**, not a string
that silently renders in English.

Two things are intentionally **not** translated:

- **API enum values.** `CallState`, `CallOutcomeEnum`, licence risk levels. These are shown as the
  API sends them, because translating a state machine's states in the view layer would make the UI
  disagree with the audit log.
- **`degraded_reasons`, `warnings`, `notes`.** Every one of these strings is composed by the API. If
  the dashboard invented its own wording it would eventually disagree with the API about why
  something is unavailable.

---

## 5. Design decisions

**Server Components everywhere except two.** The only client components are the login forms and the
language switcher — both genuinely need browser state. Everything else renders on the server, which
keeps the JavaScript payload close to zero.

**`null` is never rendered as `0`.** The API is explicit that "no data" is `null`, never `0`
(`DashboardSummary.answer_rate`, `LatencyReport.samples`). `lib/format.ts` takes `T | null` for every
formatter and returns an explicit placeholder. A percentage that was never measured must not read as
"0 %".

**Dark only, no theme switch.** An operator leaves this open on a second monitor next to a softphone.
A single consistent surface avoids the flash-of-wrong-theme problem that `prefers-color-scheme`
causes on server-rendered pages, and removes a class of "the chart is unreadable in the other mode"
bugs. Colours are semantic tokens meeting WCAG AA.

**Filtering goes to the API.** The tools page passes `search`, `category` and `implemented_only`
through to the API rather than filtering in the browser, so there is one source of truth for the
question "how many tools are implemented".

**No counts in the navigation.** The shell renders on every route; putting list totals there would
add an API round trip to every navigation and make the whole sidebar fail whenever one endpoint is
slow. Counts belong on the page that owns the data.

---

## 6. Surfacing the platform's honesty signals

The API is careful about what it claims. The dashboard's job is to not undo that.

| Signal | Where it appears |
|---|---|
| `degraded_reasons` | Banner at the top of the overview and system pages, rendered verbatim |
| `cpu_cores_exact: false` | A `~` marker next to the core count, with the reason on hover |
| `DashboardSummary.data_available: false` | A banner stating the figures are empty, not zero |
| `LatencyReport.samples === 0` | An explicit "no samples in this window", not an empty table |
| `LicenseAuditResponse.rejected` | The rejected-model list, with an explanation of what rejection means |
| `blocked_commercially` | A distinct column, separate from `commercial_allowed` |
| `fits_hardware` + `fit_reason` | The per-model verdict, with the API's own reason text |
| `ToolCatalogue.note` | The API's plain-language statement of how many tools really work |

That last one is the clearest example. The tool catalogue advertises all 215 tools to the model, but
only 39 have an implementation. The dashboard shows the split as a headline stat and renders the
API's own note verbatim:

> 39 of 215 tools have a real implementation. The remainder are declared in the catalogue and return
> an explicit 'not implemented' result rather than pretending to work.

---

## 7. Running it

```bash
# 1. Install dependencies (once)
python scripts/dev.py web-setup

# 2. Start the API
python scripts/dev.py dev

# 3. Start the dashboard (separate terminal)
python scripts/dev.py web --port 3000
```

Open <http://127.0.0.1:3000>. On a fresh database the dashboard shows the **first-run setup** form,
which creates the administrator account and the first organisation.

### Configuration

Copy `apps/web/.env.example` to `apps/web/.env.local`:

| Variable | Default | Purpose |
|---|---|---|
| `API_BASE_URL` | `http://127.0.0.1:8000` | Base URL of the API, no trailing slash, no `/api/v1` |
| `API_TIMEOUT_MS` | `8000` | Per-request deadline. A hung upstream must never hang a page render |
| `API_REFRESH_COOKIE_NAME` | `aca_refresh` | Must match `cookie_name` in the API settings |

All three are read by the Next.js **server**. None reaches the browser bundle.

### Production build

```bash
python scripts/dev.py web-build   # type-check + build
```

---

## 8. Verification

```bash
python scripts/dev.py verify-web --web http://127.0.0.1:3000
```

Two phases.

**Phase 1 — read routes.** All nine authenticated routes against a running API. Per route: HTTP 200,
the shell rendered, a page-specific marker present, and no Next.js error digest in the body. Then
that an unauthenticated request is redirected to `/login`.

**Phase 2 — the agent write path.** Creates an agent through the API using the exact payload the
Server Action builds, publishes it, then confirms `/agents/{id}` renders the configuration and
version history and that the agent appears on `/agents`. It cleans up after itself.

The harness is not a pytest suite — it needs two live servers and a bootstrapped account, so it
cannot run in CI. It exists for a specific reason: `next build` compiled a page that returned
**HTTP 500 at request time**. A function was being passed from a Server Component to a Client
Component, which Next.js refuses to serialise ("Functions cannot be passed directly to Client
Components…"). The build was green; the page was broken. Only a real request could find that.

### What is not verified

**The Server Action dispatch is not executed.** Phase 2 replays the action's *payload*; it does not
invoke the action. Next.js dispatches actions over an internal wire protocol (`Next-Action` plus a
bound-state envelope) that is undocumented and has changed shape between major versions. Every
hand-built request produced `Connection closed`, and a test depending on that format would break on
a Next upgrade for no product reason.

So the wiring between the form and the action is **reviewed, not executed**. What that leaves
uncovered is narrow but real: a field name in the form that does not match what the action reads
would not be caught. Everything either side of it is covered — the form renders with the right
fields, and the payload the action constructs is accepted by the API.

- **No browser-based end-to-end test.** The harness fetches HTML and asserts on its contents. It does
  not click the sign-in form, the language switcher, or the create-agent form. Those client
  components are verified by rendering, not by interaction.
- **No visual regression testing.** Layout is asserted structurally (markers present), not
  pixel-wise.
- **No accessibility audit.** Focus rings and contrast ratios were chosen deliberately and are
  documented in `app/globals.css`, but no automated audit (axe, Lighthouse) has been run.
