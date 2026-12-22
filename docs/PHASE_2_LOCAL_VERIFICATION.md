# PHASE_2_LOCAL_VERIFICATION.md — verify real AI on your own machine

**Status:** Phase 2 is **implemented** on this branch and **verified against
mocked runtimes** in the development sandbox. **Real inference has NOT RUN
there** — the sandbox has no Ollama, no llama.cpp and no model weights, and
downloading multi-GB weights just to tick a box is explicitly out of scope.
This document is the exact, beginner-level sequence that turns "implemented"
into "locally verified" on the owner machine.

**You need ONE runtime, not both.** Ollama *or* llama.cpp is enough. Steps
marked *(optional)* only apply if you use that runtime.

**Nothing here requires LucidLink.** If your models live on a LucidLink (or
any other external) volume, point the runtime's file path at that volume
yourself — the platform never mounts, syncs or manages external storage. It
only talks HTTP to `127.0.0.1` (or another address you explicitly configure).

---

## 0. One-time sanity (read-only)

```bash
cd <repo>
./scripts/docker/diagnose.sh     # sanitized report; no secrets are printed
git log -1 --oneline             # note the commit you are verifying
```

Start the stack (Docker path):

```bash
./scripts/docker/start.sh
./scripts/docker/status.sh       # shows git HEAD vs the API's build_revision
```

Open <http://127.0.0.1:3000> and sign in.

---

## 1. Connect Ollama *(runtime A)*

1. Install Ollama from <https://ollama.com> (or
   `docker compose --profile local up -d ollama-cpu` for the bundled
   CPU-only service).
2. Pull a model **yourself, in your terminal** — the platform never downloads
   weights automatically:

   ```bash
   ollama pull qwen3:1.7b     # small, multilingual, CPU-viable
   # or: ollama pull qwen3:4b  # stronger; ~2.5 GB download
   ```

3. Confirm the runtime answers:

   ```bash
   curl http://127.0.0.1:11434/v1/models
   ```

   You should see JSON listing your model id (e.g. `"qwen3:1.7b"`).

### Docker containers reaching the host's Ollama

The API container must address the host, not `localhost` (inside a container
`localhost` is the container itself):

* **Linux:** use the docker-network gateway, e.g. `http://172.17.0.1:11434/v1`,
  **or** start Ollama with `OLLAMA_HOST=0.0.0.0:11434` and use the container's
  gateway address. The platform's endpoint policy accepts loopback, RFC-1918
  private addresses and `host.docker.internal`.
* **Docker Desktop (Mac/Windows):** `http://host.docker.internal:11434/v1`
  works out of the box.
* **Extra hostnames:** if you use a name such as `ollama.lan`, set it in the
  environment (see §8) — unrecognised public hostnames are **rejected by
  design** (fail-closed, no arbitrary remote URLs).

---

## 2. Connect a llama.cpp server *(runtime B, alternative)*

1. Build or install `llama.cpp` and start its OpenAI-compatible server:

   ```bash
   llama-server -m /path/to/qwen3-1.7b-q4_k_m.gguf \
     --port 8080 --host 127.0.0.1
   ```

2. Confirm:

   ```bash
   curl http://127.0.0.1:8080/v1/models
   ```

   Some builds expose `GET /models`; if yours returns 404, that is fine —
   the platform reports **"does not list models — enter the model id
   manually"** and you type the id you passed to `-m` (e.g.
   `qwen3-1.7b-q4_k_m`). Discovery is a convenience, not a requirement.

---

## 3. Register the runtime in the platform (Model Manager)

1. Go to **Settings → AI Models** (`/settings/models`).
2. You should see a provider row (e.g. "Local Ollama"). If none exists, create
   one under **Settings → Providers** (type `ollama` or `llamacpp`, local,
   endpoint `http://127.0.0.1:11434/v1` or `http://127.0.0.1:8080/v1`).
3. On the row, press **Test connection** — expected when the runtime is up:
   *"The runtime answered."* Expected when it is down: a red
   *"The runtime did not answer."* with the connection error. **A green
   connection is not proof the model works** — that is what the next step is.
4. Press **Discover models** — expected: a list with ids, sizes, families.
   Expected if unsupported: the honest "enter the model id manually" hint.
5. Pick a model (click it in the list, or type the exact id) and press
   **Save selected model**.

---

## 4. Genuine inference test (the honest proof)

On the same row, press **Test model**. This sends a real prompt and requires a
real answer.

* **Pass:** green *"The model answered — real inference."* with the reply
  preview, latency, and the model id. The row's status pill becomes
  **Inference verified** and the timestamp is stored
  (`provider_configs.last_inference`).
* **Fail:** red *"The model did not answer."* with the provider's own error
  (connection refused, context too long, …). Status becomes
  **Inference failed** — the detail tells you why.

An HTTP **Test connection** success alone never shows "verified": health ≠
inference. That distinction is enforced in tests
(`tests/test_phase2_ai_intelligence.py`).

---

## 5. First agent, instructions, script, rules

1. **Agents → New agent** — pick one of the five playbooks (lead qualification,
   technical-support callback, appointment scheduling, customer follow-up,
   blank). Voice gender is independent of the template.
2. Open the agent — the **Agent Studio** tabs:
   * **Overview** — name, business facts, purpose, **AI model** (must be set —
     otherwise readiness shows *"No AI model connected"*), response language.
   * **Instructions & personality** — plain fields (role, tone, length, …) and
     an **Advanced (JSON)** editor for the same content.
   * **Script & playbook** — opening, required questions, qualification,
     objections, troubleshooting, follow-up, closing, callback conditions,
     confirmations. One step per line.
   * **Rules** — required behaviours and forbidden actions (owner rules). The
     note on the tab says it plainly: platform security/authorisation rules
     are separate and not editable here.
3. Press **Save** after each section. Reload the page — values persist
   (they are stored on the agent row, not in the browser).

---

## 6. Test real conversations, three languages

Open the **Playground** tab:

1. Confirm the language chip shows the agent's language (`DE` / `SQ` / `EN`)
   and the configuration chip says *Draft* or *Published version*.
2. Send questions in German, Albanian and English, e.g.:
   * DE: „Guten Tag, ich hätte eine Frage zu meiner Bestellung."
   * SQ: „Përshëndetje, kam një pyetje për porosinë time."
   * EN: "Hello, I have a question about my order."
3. Each reply's **Technical details** disclosure shows: provider, model,
   config source (`draft`/`published` + version), latency, tokens (when the
   provider reports them), and **source: Real inference** (never a hidden
   simulation).
4. **Stop** cancels an in-flight generation (the request is aborted, not
   faked). **Retry** re-sends; **New session** clears history.
5. If no model is connected you get exactly:
   **"Your AI model is not connected."** with an **Open AI Models** button —
   never a canned reply, never the scripted stand-in. The scripted provider is
   reachable only from automated tests or an explicitly labelled simulation
   (`allow_simulated`), never from this screen.

**Language rules:** the *response language* the agent speaks is the agent's
own setting (Overview), independent of the dashboard UI language (top-right
switcher). STT and voice languages are Phase 3 — not claimed here.

---

## 7. Draft → test → publish → correct

1. Edit instructions or the script (draft), then test in the playground —
   **Technical details → Configuration: draft**.
2. **Versions → Publish** with a label. The prompt hash is recorded.
3. Switch the playground configuration chip to **Published version** — the
   same question now runs the snapshot (`config_source: published`,
   `config_version: N`). Versions tab shows *draft vs published* hashes
   (identical / differs) and lets you **Restore** an older version into the
   draft.
4. **Correct this answer** under any reply: your correction is saved as a
   **draft example** (nothing is learned automatically). Approve it on the
   **Examples** tab — only then does it appear in the effective prompt
   (**Effective prompt** tab shows the assembled prompt with a source toggle,
   prompt hash, and the count of approved examples included).

---

## 8. Environment variables (examples contain no secrets)

```bash
# API container / API process
DATABASE_URL=sqlite+aiosqlite:////data/app.db     # or your PostgreSQL URL
SECRET_KEY=<generated-once, never commit it>
SECRETS_ENCRYPTION_KEY=<generated-once, never commit it>
API_BASE_URL=http://127.0.0.1:8000                # internal API address

# Extra local endpoint hostnames the policy should accept (comma-separated).
# Use this for names like ollama.lan that resolve to your LAN.
LOCAL_PROVIDER_EXTRA_HOSTS=ollama.lan,rig-01.lan

# Cloud AI stays opt-in. Leave unset/false unless you explicitly want it;
# there is no automatic paid fallback and no paid provider is contacted by
# default. External provider rows are refused while the flag is off.
EXTERNAL_AI_ENABLED=false
```

Never put API keys of paid providers in the repo; if you ever configure one,
store it through the Providers screen (it is encrypted at rest) and keep
`EXTERNAL_AI_ENABLED=false` until you deliberately decide otherwise.

---

## 9. Diagnosing "model not available" (sanitized, by state)

| Status pill | Meaning | What to do |
|---|---|---|
| Not configured | row disabled or never health-checked | enable it, press Test connection |
| Runtime unavailable | last health check failed | is the process running? correct endpoint? Docker: use `host.docker.internal` / gateway IP |
| Connected — no model selected | runtime fine, no id saved | Discover models → pick → Save selected model |
| Connected — inference not yet tested | health ok, no genuine generation yet | press **Test model** |
| Inference verified | a real generation succeeded | done — this is the honest green light |
| Inference failed | generation attempted and failed | read the detail (context length, OOM, wrong id) |

Saved configuration is **never corrupted by an unreachable runtime**: failing
discovery/inference only writes a failure record
(`last_inference.ok=false` with the error text) — your endpoint, model id and
agent configuration stay exactly as you left them.

---

## 10. Confirm no paid provider is in play

```bash
# In the API container / venv:
.venv/bin/python -c "
import os
print('EXTERNAL_AI_ENABLED =', os.getenv('EXTERNAL_AI_ENABLED', 'false'))"
```

* Default is off. While off, creating or calling an external provider is
  refused by the backend itself (*"external AI is disabled…"*), regardless of
  what the UI shows.
* The inference test never falls back to a cloud provider — if your local
  runtime fails, you get the failure, not somebody else's model.

---

## 11. Record the result

When the steps above pass on the owner machine, update
`docs/VERIFICATION_MATRIX.md` (Phase-2 rows: NOT RUN → PASS with date and
model id) and `docs/BLOCKERS.md` (close P2-M1). Until then those rows stay
**NOT RUN** — a green mocked test suite is *implementation* evidence, not
*end-to-end AI* evidence.

**Known-unchanged blockers:** Docker/PostgreSQL/full-stack probes
(P1-D1…D5, incl. the original HTTP 500 / React #441 capture) are Phase-1 items
and remain NOT RUN in the sandbox — see `docs/HANDOVER.md` §3.
