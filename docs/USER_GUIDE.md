# User Guide

For the people building and running AI call agents on this platform.

**Note:** there is **no dashboard yet** (`apps/web/` is empty). Everything below is done through the
REST API. If you are running the dev-lite profile, interactive API documentation is at
`http://127.0.0.1:8000/docs`, which is the easiest way to try any of this.

---

## 1. Getting started

### Log in

```bash
curl -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"you@example.com","password":"your-password"}'
```

You get an access token (60 minutes) and a refresh token (14 days, in an `aca_refresh` cookie).

Send the access token on every subsequent request:

```bash
curl http://127.0.0.1:8000/api/v1/agents \
  -H "Authorization: Bearer $TOKEN" \
  -H "X-Tenant-Id: $TENANT_ID"
```

**`X-Tenant-Id` is required** on tenant-scoped endpoints. It must be a valid UUID. A malformed value
returns `400`; a tenant you do not belong to returns `404`.

### Find your tenant ID

```bash
curl http://127.0.0.1:8000/api/v1/auth/me -H "Authorization: Bearer $TOKEN"
```

### Roles

Your role determines what you can do. Seven roles exist:

| Role | Can do |
|---|---|
| **Owner** | Everything, including billing and deletion |
| **Admin** | Everything except ownership transfer |
| **Manager** | Agents, campaigns, calls, contacts; read knowledge |
| **Agent Builder** | Build and test agents and knowledge bases; no calls |
| **Analyst** | Read-only: calls, analytics, evaluations |
| **Viewer** | Read agents, calls and analytics only |
| **Superadmin** | Platform operator across all tenants |

If an action returns `403 missing permission X`, that is the role matrix, not a bug.

---

## 2. Build an agent

### Start from a template

```bash
curl http://127.0.0.1:8000/api/v1/agents/templates -H "Authorization: Bearer $TOKEN"
```

Templates exist in German, Albanian and English. Each provides a starting prompt, a voice
configuration and a set of recommended tools.

### Create

```bash
curl -X POST http://127.0.0.1:8000/api/v1/agents \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Support DE",
    "language": "de",
    "description": "Inbound support for German customers"
  }'
```

### Configure

The agent is a draft until you publish it. While it is a draft you can change:

| Setting | Endpoint | Notes |
|---|---|---|
| Prompt | `PATCH /api/v1/agents/{id}` | Preview it before saving — see below |
| LLM / STT / TTS models | `PATCH /api/v1/agents/{id}` | Licence-checked on save |
| Voice | `POST /api/v1/providers/voices` | See §5 |
| Tools | `PUT /api/v1/tools/agents/{id}/bindings` | See §4 |

**Preview the prompt before saving it:**

```bash
curl "http://127.0.0.1:8000/api/v1/agents/$AGENT_ID/prompt-preview?..." \
  -H "Authorization: Bearer $TOKEN"
```

This shows the exact text the model will receive, including variable substitution. It is the fastest
way to catch a template that is not rendering.

### Check the model fits your hardware

```bash
curl http://127.0.0.1:8000/api/v1/agents/$AGENT_ID/model-recommendations \
  -H "Authorization: Bearer $TOKEN"
```

Each recommendation says whether it fits **your** machine and why:

```jsonc
{ "model_key": "qwen3", "fits_hardware": false,
  "fit_reason": "needs ~8 GB VRAM; this host has no CUDA GPU" }
```

**Do not ignore this.** Selecting a model that does not fit produces an agent that either fails at
runtime or runs far too slowly to hold a conversation.

### Test before publishing

```bash
curl -X POST http://127.0.0.1:8000/api/v1/agents/$AGENT_ID/test \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"message":"Ich brauche Hilfe mit meiner Bestellung"}'
```

This runs a real turn through the conversation loop — prompt building, tool selection, provider
routing. It does not place a call.

### Publish

```bash
curl -X POST http://127.0.0.1:8000/api/v1/agents/$AGENT_ID/publish \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID"
```

Publishing creates an immutable **version**. Calls always reference a version, so editing a live
agent cannot change what an in-progress call is doing.

### Roll back

```bash
curl http://127.0.0.1:8000/api/v1/agents/$AGENT_ID/versions -H "Authorization: Bearer $TOKEN"
curl -X POST http://127.0.0.1:8000/api/v1/agents/$AGENT_ID/rollback \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"version":3}'
```

Rollback is instant and non-destructive — old versions are kept.

---

## 3. Knowledge base

Give the agent documents to answer from.

### Create a knowledge base

```bash
curl -X POST http://127.0.0.1:8000/api/v1/knowledge \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"name":"Product FAQ","language":"de"}'
```

### Add a source

```bash
curl -X POST http://127.0.0.1:8000/api/v1/knowledge/$KB_ID/sources \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"type":"text","name":"Returns policy","content":"..."}'
```

### Preview chunking before committing

```bash
curl -X POST http://127.0.0.1:8000/api/v1/knowledge/chunk-preview \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"content":"...","chunk_size":800}'
```

Worth doing. If a chunk splits mid-sentence, retrieval quality suffers and you will blame the model
for a chunking problem.

### Test retrieval

```bash
curl -X POST http://127.0.0.1:8000/api/v1/knowledge/search \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"query":"Wie lange dauert die Rückgabe?","top_k":5}'
```

### Find the gaps

```bash
curl http://127.0.0.1:8000/api/v1/knowledge/gaps -H "Authorization: Bearer $TOKEN"
```

This lists questions the agent **could not answer**. It is the most useful endpoint in the
knowledge API — it tells you what documentation to write next, driven by real calls rather than
guesswork. Resolve a gap once you have added the missing content:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/knowledge/gaps/$GAP_ID/resolve \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID"
```

---

## 4. Tools

An agent can call tools during a conversation. All 215 are declared and permission-gated, but **176
are not implemented yet** — check before relying on one.

```bash
curl "http://127.0.0.1:8000/api/v1/tools?search=calendar" -H "Authorization: Bearer $TOKEN"
```

Each tool reports its `implementation` (`IMPLEMENTED` or `STUB`) and its `side_effect`.

### Side effects

| Class | Count | Meaning |
|---|---|---|
| `READ_ONLY` | 61 | Safe, no changes |
| `WRITE` | 112 | Changes data |
| `EXTERNAL` | 27 | Calls an outside system |
| `DESTRUCTIVE` | 12 | Deletes or is irreversible |
| `FINANCIAL` | 3 | Moves money |

```bash
curl http://127.0.0.1:8000/api/v1/tools/dangerous -H "Authorization: Bearer $TOKEN"
```

### Bind tools to an agent

```bash
curl -X PUT http://127.0.0.1:8000/api/v1/tools/agents/$AGENT_ID/bindings \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"tools":[{"name":"calendar.check_availability","enabled":true}]}'
```

**`DESTRUCTIVE` and `FINANCIAL` tools require explicit confirmation** before executing. This gate is
enforced in code, not by asking the model to be careful — so a prompt-injected conversation cannot
talk the agent into deleting data or moving money.

---

## 5. Voices

```bash
curl http://127.0.0.1:8000/api/v1/providers/voices -H "Authorization: Bearer $TOKEN"
```

Preview a voice before assigning it:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/providers/voices/$VOICE_ID/preview \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"text":"Guten Tag, wie kann ich helfen?"}'
```

**Voice cloning requires recorded consent.** The platform tracks this:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/providers/voice-consents \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"voice_id":"...","subject_name":"...","consent_type":"voice_cloning"}'
```

Do not clone a voice without documented consent. In several of the configured jurisdictions this is
a legal requirement, and the platform records it so you can prove you did it.

---

## 6. Contacts

### Import

```bash
curl -X POST http://127.0.0.1:8000/api/v1/contacts/import \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"csv":"name,phone\nAnna Müller,+491701234567","dry_run":true}'
```

**`dry_run` defaults to `true`.** Run it first: it reports what *would* be imported, including
validation errors, without writing anything. Set `"dry_run": false` to commit.

### Do-not-call

```bash
# Add
curl -X POST http://127.0.0.1:8000/api/v1/contacts/dnc \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"phone":"+491701234567","reason":"customer_request"}'

# Check before dialling
curl -X POST http://127.0.0.1:8000/api/v1/contacts/dnc/check \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"phone":"+491701234567"}'
```

**An empty DNC list is not a compliant DNC list.** The platform only knows what you load into it.
National registry screening (US National DNC, UK TPS/CTPS) must be integrated externally. See
[`COMPLIANCE_CHECKLIST.md`](COMPLIANCE_CHECKLIST.md) §5.

### Consent

```bash
curl -X POST http://127.0.0.1:8000/api/v1/contacts/$CONTACT_ID/consents \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"type":"marketing","granted":true,"source":"web_form"}'
```

In most configured jurisdictions, marketing calls require **prior express consent**. A contact
without it will be refused with reason `no_consent`.

### Phone normalisation

```bash
curl "http://127.0.0.1:8000/api/v1/contacts/phone/normalize?phone=0170%201234567&region=DE" \
  -H "Authorization: Bearer $TOKEN"
```

Do this before importing. Unnormalised numbers silently fail DNC matching.

---

## 7. Campaigns

A campaign dials a list of contacts with an agent.

### Create and populate

```bash
curl -X POST http://127.0.0.1:8000/api/v1/campaigns \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" \
  -d '{"name":"March follow-up","agent_id":"...","max_concurrent_calls":1}'

curl -X POST http://127.0.0.1:8000/api/v1/campaigns/$CAMPAIGN_ID/contacts \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"contact_ids":["...","..."]}'
```

### Pre-flight before starting

```bash
curl http://127.0.0.1:8000/api/v1/campaigns/$CAMPAIGN_ID/preflight \
  -H "Authorization: Bearer $TOKEN"
```

**Always run this.** It reports how many contacts will be dialled, how many will be refused, and
**why** — DNC, no consent, outside hours, quota. Catching a compliance problem here costs nothing;
catching it after 500 calls costs a great deal.

### Start, pause, cancel

```bash
curl -X POST .../campaigns/$CAMPAIGN_ID/start  -H "Authorization: Bearer $TOKEN"
curl -X POST .../campaigns/$CAMPAIGN_ID/pause  -H "Authorization: Bearer $TOKEN"
curl -X POST .../campaigns/$CAMPAIGN_ID/cancel -H "Authorization: Bearer $TOKEN"
```

Campaigns dial only inside the permitted window for each contact's jurisdiction. Outside it, they
wait.

---

## 8. Calls

### Live calls

```bash
curl http://127.0.0.1:8000/api/v1/calls/live -H "Authorization: Bearer $TOKEN"
```

### Read a transcript

```bash
curl http://127.0.0.1:8000/api/v1/calls/$CALL_ID/transcript -H "Authorization: Bearer $TOKEN"
```

### Read the event timeline

```bash
curl http://127.0.0.1:8000/api/v1/calls/$CALL_ID/events -H "Authorization: Bearer $TOKEN"
```

Shows tool calls, compliance decisions and state transitions. This is where you look when a call
behaved unexpectedly.

### Latency

```bash
curl "http://127.0.0.1:8000/api/v1/calls/metrics/latency?window_hours=24" \
  -H "Authorization: Bearer $TOKEN"
```

Returns p50/p90/p95/p99 per stage. If no calls have run, the percentiles are **`null`** and a note
says so — that is an absence of data, not a measurement of zero.

### Simulate a call

```bash
curl -X POST http://127.0.0.1:8000/api/v1/calls/simulate \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"agent_id":"...","turns":["Guten Tag"]}'
```

Runs a full conversation and writes a **real** call record, transcript and metrics. No telephony
involved. This is how you test an agent end-to-end today.

### Outbound calls

```bash
curl -X POST http://127.0.0.1:8000/api/v1/calls/outbound \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"agent_id":"...","phone":"+491701234567"}'
```

On this machine this returns a refusal with `transport_unavailable` — there is no telephony
configured. Note the refusal is explicit about *why*.

---

## 9. Evaluations

Test an agent against a fixed set of scenarios and score the results.

```bash
curl http://127.0.0.1:8000/api/v1/evaluations/scenarios -H "Authorization: Bearer $TOKEN"
curl -X POST http://127.0.0.1:8000/api/v1/evaluations/suites/ensure -H "Authorization: Bearer $TOKEN"
curl -X POST http://127.0.0.1:8000/api/v1/evaluations/runs \
  -H "Authorization: Bearer $TOKEN" -H "X-Tenant-Id: $TENANT_ID" \
  -H "Content-Type: application/json" -d '{"agent_id":"...","language":"de"}'
```

Read the report:

```bash
curl http://127.0.0.1:8000/api/v1/evaluations/runs/$RUN_ID/report -H "Authorization: Bearer $TOKEN"
curl http://127.0.0.1:8000/api/v1/evaluations/runs/$RUN_ID/failures -H "Authorization: Bearer $TOKEN"
```

40 scenarios are defined: **20 German, 10 Albanian, 10 English.**

Scoring is **rule-based** — expected phrases present, forbidden phrases absent, required tool calls
made, compliance respected. Hard failures score `0.0`, soft failures `0.5`.

**Be aware of what this measures.** It is deterministic and cannot be gamed by a persuasive model,
but it judges whether the agent hit checkpoints — not whether the answer was *helpful*. See
[`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) §6.3.

---

## 10. Common problems

| Symptom | Cause | Fix |
|---|---|---|
| `403 missing permission X` | Your role lacks the capability | Check the role matrix (§1) |
| `400` on a request with `X-Tenant-Id` | Header is not a valid UUID | Use the UUID from `/auth/me` |
| `404 no tenant with id ...` | Tenant does not exist, or you are not a member | Verify the ID |
| `409 requires an api_key` | You sent `credentials: {...}`; the schema wants a top-level `api_key` | **Unknown fields are silently ignored** — see [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) §4.1 |
| Call refused: `do_not_call` | Number is on the DNC list | Correct behaviour |
| Call refused: `no_consent` | Jurisdiction requires consent; none recorded | Record consent |
| Call refused: `outside_calling_hours` | Outside the permitted window | Use `next_allowed_at` from the response |
| Call refused: `transport_unavailable` | No telephony configured | Expected on dev-lite |
| Call refused: `concurrency_limit` | Too many calls in flight | Raise the ceiling, or lower `max_concurrent_calls` |
| Agent ignores the knowledge base | Retrieval returns nothing | Test `/knowledge/search` directly |
| Agent answers from memory instead of documents | Chunks too large, or the prompt does not require citation | Review chunking and prompt |
| Latency percentiles are `null` | No calls in the window | Run a simulation |
| Tool call does nothing | Tool is a `STUB` | Check the `implementation` field |
| Webhooks never arrive | `WEBHOOK_ALLOWED_HOSTS` is empty — default deny | Configure it |

---

## 11. What does not work yet

So you do not spend time on it:

- **No dashboard.** API only.
- **No voice calls.** No WebRTC, no SIP, no PSTN. `POST /calls/outbound` refuses.
- **176 of 215 tools are stubs.** They are declared and gated, but do nothing.
- **Simulation providers only.** Text responses are scripted, not from a real model.
- **No email.** Invites return a token in the API response instead of sending mail.
- **No self-service signup.** `POST /auth/setup` works once; after that an operator must onboard you.
