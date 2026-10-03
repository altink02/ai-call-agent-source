# Compliance Checklist

**What the engine enforces, what it does not, and what you must still do yourself.**

---

## 0. Read this first

> The compliance engine **helps implement** a compliance policy. It does **not** make a deployment
> legally compliant, and the product never claims that it does.

That disclaimer is in the source (`apps/api/app/compliance/engine.py`) and it is repeated here
because it is the single most important sentence in this document.

The engine encodes **conservative defaults**. Defaults are not legal advice. A jurisdiction's
calling window is not a legal opinion, and the absence of a rule is not permission. Before going
live in any jurisdiction, have the configuration reviewed by a qualified adviser.

**Also note:** this engine governs *outbound* compliance. It says nothing about whether your
business model, your data processing agreement, or your AI-disclosure wording satisfies local law.

---

## 1. Where enforcement happens

Compliance is evaluated **in Python, before a dial is attempted**. The LLM is never asked whether it
is permitted to call.

```
outbound request
      │
      ▼
┌─────────────────────────────────┐
│  ComplianceEngine.evaluate()    │   ← plain functions over data the model does not control
│  • tenant status                │
│  • quota / concurrency          │
│  • do-not-call list             │
│  • consent                      │
│  • blacklist                    │
│  • calling hours / holidays     │
│  • disclosure feasibility       │
└─────────────────────────────────┘
      │
      ├── blocked  → refusal returned, reason recorded, NO dial
      │
      ▼ allowed
   transport (LiveKit / SIP)
```

**Why this ordering matters, and how it is protected:** `test_compliance_is_evaluated_before_transport`
asserts that a DNC number is refused **for being on the DNC list** — not for a missing transport. If
the ordering ever inverted, compliance would silently depend on infrastructure state: it would
appear to work on a machine with no telephony and fail open on a machine with telephony. The test
pins the *reason*, not just the refusal.

---

## 2. Block reasons

Every refusal carries a machine-readable reason. There are 11:

| Reason | Meaning | Operator action |
|---|---|---|
| `do_not_call` | Number is on the internal DNC list | None — working as intended |
| `opted_out` | Contact withdrew consent | None — working as intended |
| `no_consent` | Jurisdiction requires consent; none recorded | Record consent, or do not call |
| `outside_calling_hours` | Local time outside the permitted window | Retry when allowed; `next_allowed_at` is returned |
| `holiday` | Date is a configured holiday | Retry the next working day |
| `tenant_suspended` | The organisation is suspended | Contact the platform operator |
| `concurrency_limit` | Tenant's concurrent-call ceiling reached | Capacity planning |
| `quota_exceeded` | Monthly minutes quota exhausted | Upgrade the plan |
| `disclosure_not_possible` | The AI disclosure could not be delivered | Investigate the agent configuration |
| `blacklisted` | Number is on a tenant blacklist | None — working as intended |
| `none` | **Allowed** | — |

`disclosure_not_possible` deserves a note: it blocks the call rather than proceeding without the
disclosure. Placing an undisclosed AI call is worse than not placing it.

---

## 3. Jurisdiction defaults

Seven jurisdictions are configured. These are **starting points**, not legal determinations.

| Code | Jurisdiction | Window | Days | Disclosure | Recording consent | Marketing consent |
|---|---|---|---|---|---|---|
| `DE` | Germany | 08:00–20:00 | Mon–Sat | Required | Required | Required |
| `AT` | Austria | 08:00–19:00 | Mon–Sat | Required | Required | Required |
| `CH` | Switzerland | 08:00–20:00 | Mon–Sat | Required | Required | Required |
| `XK` | Kosovo | 08:00–19:00 | Mon–Sat | Required | Required | Required |
| `AL` | Albania | 08:00–19:00 | Mon–Sat | Required | Required | Required |
| `GB` | United Kingdom | 08:00–20:00 | Mon–Sat | Required | Not required | Required |
| `US` | United States (federal baseline) | 08:00–21:00 | **Mon–Sun** | Required | Required | Required |
| `DEFAULT` | Unknown jurisdiction | — | — | Required | Required | Required |

Notes carried in the source:

- **DE** — UWG §7 requires prior express consent for telephone advertising to consumers;
  BDSG/DSGVO require a lawful basis for recording. Sundays and public holidays are generally
  excluded for advertising calls.
- **AT** — TKG §174 / UWG: prior consent required for automated marketing calls.
- **CH** — UWG Art. 3(1)(o): consent required; "Robinson list" / `*` entries must be respected.
- **XK** — Law No. 06/L-082 on Protection of Personal Data; consent-based marketing.
- **AL** — Law No. 9887 on Personal Data Protection; consent-based marketing.
- **GB** — PECR reg. 19–22; TPS/CTPS screening expected. UK GDPR applies to recordings.
- **US** — TCPA: prior express written consent for marketing; internal DNC plus the National DNC
  Registry. Recording consent varies by state; the engine defaults to the **strictest common
  denominator** (all-party consent).

**US recording consent is state law, not federal law.** Twelve states require all-party consent.
The engine applies the strictest baseline; if you operate only in one-party states, that is a
business decision to relax — deliberately, not by accident.

---

## 4. What the engine enforces

| Control | Status | Where |
|---|---|---|
| Do-not-call list, per tenant | **Enforced** | `POST /api/v1/contacts/dnc/check` |
| Opt-out / consent withdrawal | **Enforced** | Consent records per contact |
| Consent required before marketing | **Enforced** per jurisdiction | `marketing_consent_required` |
| Calling hours, per timezone | **Enforced** | `check_calling_hours()` |
| Weekday restrictions | **Enforced** | `allowed_weekdays` |
| Holiday exclusion | **Enforced** | `policy.holidays` |
| AI disclosure | **Enforced** — blocks if undeliverable | `DISCLOSURE_NOT_POSSIBLE` |
| Recording consent | **Enforced** — gate before recording starts | `requires_recording_consent` |
| Recording disabled by default | **Enforced** | `DEFAULT_RECORDING_ENABLED=false` |
| Monthly minutes quota | **Enforced** | `QUOTA_EXCEEDED` |
| Concurrent-call ceiling | **Enforced** | `CONCURRENCY_LIMIT` |
| Blacklist | **Enforced** | `BLACKLISTED` |
| Refusal reason returned | **Enforced** | Every `ComplianceDecision` |
| Next allowed time returned | **Enforced** | `next_allowed_at` when blocked by hours |

---

## 5. What the engine does NOT do

Be clear about these. Each one is a real gap, not a technicality.

| Not done | Consequence | You must |
|---|---|---|
| **National DNC registries** | No integration with the US National DNC Registry, UK TPS/CTPS, or any national list | Import/screen externally and load results into the internal DNC list |
| **Number portability / validity** | A number may be reassigned | Validate before dialling |
| **Legal advice** | Defaults may not match your jurisdiction's current law | Get a legal review |
| **Automated recording-consent capture** | The gate exists; the caller-facing consent flow is not built | Build the consent prompt |
| **Cross-border transfer rules** | GDPR Chapter V transfers are not evaluated | Assess your data flows |
| **Data subject access requests (DSAR)** | No export/erasure workflow for a data subject | Build it, or handle manually |
| **Records of processing (Art. 30)** | No ROPA generation | Maintain separately |
| **DPIA** | Not performed or templated | Perform one before high-risk processing |
| **AI Act conformity** | Not assessed | Assess if you deploy in the EU |
| **Per-state US rules** | Only a federal baseline plus strictest-common-denominator recording | Configure per state |
| **Time-zone accuracy for mobile numbers** | Uses the tenant/contact configured timezone | Ensure the contact's timezone is right |

The **national DNC registry** gap is the most serious. `do_not_call` only knows what you have loaded
into it. An empty DNC list is not a compliant DNC list.

---

## 6. Operator checklist

### Before first outbound call

- [ ] `DEFAULT_DISCLOSURE_REQUIRED=true` — unless you have a documented legal reason
- [ ] `DEFAULT_RECORDING_ENABLED=false` — turn on only with a consent flow
- [ ] `DEFAULT_RETENTION_DAYS` set to match your jurisdiction
- [ ] `PII_REDACTION_ENABLED=true`
- [ ] Correct jurisdiction per tenant (`country_code`, `timezone`)
- [ ] Calling window and weekdays reviewed against local law — **not** left at defaults
- [ ] Public holidays loaded for the current and next year
- [ ] Internal DNC list imported
- [ ] National DNC registry screening integrated (external)
- [ ] Consent records loaded for every contact you intend to call
- [ ] Agent's disclosure wording reviewed
- [ ] Monthly minutes quota set per plan
- [ ] Concurrent-call ceiling set within hardware capacity

### Before recording any call

- [ ] Jurisdiction's recording-consent rule confirmed (`recording_consent_required`)
- [ ] Consent capture flow in place, **before** recording starts
- [ ] Lawful basis under GDPR/UK GDPR documented
- [ ] Retention period set and enforced by the purge job
- [ ] **Object-store lifecycle rule configured** — otherwise the purge tombstones the reference but
      the audio bytes remain (see [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) §5.4)
- [ ] Access to recordings restricted by role

### Ongoing

- [ ] Audit log reviewed (`GET /api/v1/system/audit`)
- [ ] Refusal reasons monitored — a spike in `no_consent` or `outside_calling_hours` is a signal
- [ ] DNC list kept current
- [ ] Retention purge verified to be running (it is a periodic job)
- [ ] Consent withdrawal processed promptly

### Before selling to a third party

- [ ] `COMMERCIAL_MODE=true`
- [ ] `python scripts/licence_gate.py` passes
- [ ] [`THIRD_PARTY_LICENSE_AUDIT.md`](THIRD_PARTY_LICENSE_AUDIT.md) reviewed — **seven models are
      refused**, including two that are licence-clean but capability-unsuitable
- [ ] `THIRD_PARTY_NOTICES.md` regenerated for the shipping environment
- [ ] [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md) §5 open items addressed
- [ ] Data processing agreement template prepared
- [ ] Sub-processor list documented

---

## 7. Data protection notes

### Personal data the platform processes

| Category | Examples | Where |
|---|---|---|
| Identifiers | Name, phone, email | `contacts` |
| Call content | Transcripts, recordings | `calls` |
| Consent records | What, when, which channel | `contacts/consents` |
| Technical | Call metadata, timings, latency | `calls` |
| AI interaction | Prompts, completions | `calls/events` |

### Controls present

- **PII redaction** — `PII_REDACTION_ENABLED=true` by default
- **Retention purge** — a periodic job, not a manual process
- **Tenant isolation** — proven for agents and calls; other resources untested
- **Audit logging** — privileged actions recorded
- **Encryption at rest** — provider credentials (verified by canary scan)
- **Right to erasure** — deletion endpoints exist per contact

### Controls absent

- No automated DSAR export across all data categories
- No records-of-processing generation
- No cross-border transfer assessment
- No consent-withdrawal propagation audit trail beyond the consent record itself

---

## 8. Honest summary

**What is solid:** the *mechanism* is genuinely good. Enforcement is outside the model, every
refusal carries a reason, the ordering is pinned by a test, the defaults are conservative, and
`next_allowed_at` turns a block into an actionable retry time. Very few systems do this much.

**What is missing:** everything that connects the mechanism to the outside world. No national DNC
registry integration, no DSAR workflow, no legal review, no consent capture UI.

**The trap to avoid:** an empty DNC list and default calling windows produce a system that *looks*
compliant — it blocks calls, it returns reasons, the audit log fills up — while providing almost no
actual protection. Configuration is not compliance. The engine gives you the machinery; the policy
is still yours.
