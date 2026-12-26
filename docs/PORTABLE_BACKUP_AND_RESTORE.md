# Portable backup and restore (V2.2 Phases C + D)

The owner-facing format and workflow for moving, copying and recovering a
whole instance — or just one agent's intelligence. Everything here is
implemented in `apps/api/app/services/backup.py`, exposed under
`/api/v1/backup` (superadmin-only), and driven from **System → Backups** in
the dashboard.

**Evidence class:** implemented and covered by automated tests
(`tests/test_v22_backup.py`, 21 tests; `backups-console.test.tsx`, 3 tests).
No production-restore has been performed on the owner's live database — the
migration acceptance run (Phase I) is the designated place for that.

---

## 1. Archive format — `aca-backup` version 1

A plain ZIP with a fixed layout:

```
aca-backup-<UTC timestamp>-<label>.zip
├── manifest.json                 # format, versions, checksums, row counts
├── snapshot/app.sqlite           # consistent SQLite snapshot (see §3)
├── files/
│   ├── knowledge/**              # knowledge documents (always included)
│   └── recordings/**             # only when include_recordings=true
└── config/
    ├── model_manifest.json       # configured model identity + paths
    └── voice_manifest.json       # configured TTS/STT identity + paths
```

### manifest.json

| Field | Meaning |
| --- | --- |
| `format` | Always `aca-backup`. Anything else is rejected. |
| `format_version` | `1`. Archives with a **higher** version are rejected as newer-than-this-build. |
| `created_at`, `label` | Provenance. |
| `scope` / `db_engine` | `full` / `sqlite`. Non-SQLite archives are validated but not restorable by this build (§7). |
| `alembic_revision` | Schema revision recorded **inside the snapshot** (`alembic_version` table; `null` for a dev-lite schema created by `create_all`). |
| `alembic_head` | Migration head of the building code at creation time. |
| `snapshot_alembic_revision`, `target_alembic_head` | Re-read and added by `validate`/`preview` — what the archive carries vs. what this instance runs. |
| `row_counts` | Per-table row counts, taken from the snapshot. |
| `files` | Every non-manifest member: `sha256` + `bytes`. Validation re-hashes each one. |
| `includes` | Explicit exclusions, verbatim: `secrets: never_plaintext`, `credentials: ciphertext_only_requires_key`, `model_files: false`, `voice_files: false`, `recordings: <bool>`. |
| `model_manifest`, `voice_manifest` | Logical model/voice identity (§6) — paths are machine-local and remapped on the target. |

### What is deliberately NOT in the archive

* **Secrets in plaintext.** Before an archive is written, both the snapshot
  bytes and the manifest bytes are scanned for every configured secret
  (`SECRET_KEY`, `SECRETS_ENCRYPTION_KEY`, …). A hit aborts creation with
  `BackupSecretLeak` — nothing is written. Provider credentials inside the
  DB travel only as **ciphertext**, which requires the target instance's
  `SECRETS_ENCRYPTION_KEY` to decrypt (see §8).
* **Model/voice files.** They are large, machine-specific and licensed by
  download; the manifests carry identity + path, the files themselves are
  re-pointed, not shipped (see `MODEL_RUNTIME_PROFILES.md`).
* **Knowledge indexes** are not shipped as opaque blobs: documents and
  chunks are in the DB snapshot, so retrieval is rebuildable on the target
  (the vector index rebuilds on first use).
* **Recordings** are excluded unless explicitly requested at creation.

`data/backups/` is in `.gitignore` — archives (which contain the entire
database) can never be committed.

---

## 2. Creating a backup

`POST /api/v1/backup` (superadmin) or **System → Backups → Create**.

1. The live SQLite file is copied with SQLite's own **backup API**
   (`Connection.backup`) — the supported way to snapshot a database that
   has open WAL writers. A raw file copy can capture torn state and is
   never used.
2. The copy is `VACUUM`ed, which purges freelist pages — a secret deleted
   from a text column weeks ago can otherwise linger as raw bytes in freed
   pages and would still trip the leak scan.
3. Row counts, per-file sha256, schema revision and model/voice manifests
   are written into `manifest.json`.
4. Leak scan (snapshot + manifest) → zip written to `data/backups/`.

A concurrent writer test (`TestWalConsistency`) commits multi-row batches
from a separate thread while a backup runs and asserts every batch lands in
the snapshot atomically — all-or-nothing, never a torn batch.

---

## 3. Validating an archive

`POST /api/v1/validate` (multipart upload) or the **Validate** button.
Validation is the gate for everything else and rejects:

| Attack / rot | Rule |
| --- | --- |
| Corrupted archive | Every `files` entry is re-hashed; mismatch → `checksum mismatch`. |
| Truncated / hand-edited | Missing `manifest.json`, unreadable ZIP → rejected. |
| Incompatible | `format != aca-backup`, `format_version > 1` → rejected. |
| Path traversal | Any member with `..`, an absolute path, or a backslash root → rejected **before extraction**. |
| Oversize upload | 2 GiB cap at the proxy. |
| Plaintext secret | Covered at creation; a doctored archive re-verified on restore. |

The result carries the full manifest for inspection (format, schema
revision, row counts, includes, file checksums).

---

## 4. Restore workflow (owner)

1. **Preview** — `POST /api/v1/restore/preview` re-validates the upload and
   returns: compatibility verdict, schema notes (e.g. "snapshot schema is
   older — it will be upgraded in an isolated temp database first"), a
   **row-by-row delta** (live count vs. archived count per table) and a
   one-shot **confirmation token** bound to that exact upload's bytes.
2. **Confirm** — the restore button stays disabled until the operator types
   the token back verbatim. `POST /api/v1/restore` re-checks
   `confirmation == token` server-side (constant-time comparison); a wrong
   or missing token fails before any data is touched. Missing, empty and
   whitespace-only tokens — on either side — are rejected explicitly
   before the archive is even opened (minor closeout N3: an empty expected
   token must never "match" an empty confirmation).
3. **Restore** — `restore_backup()` (one restore at a time: a module-level
   lock refuses a second concurrent restore):
   * **engine proof first** — `manifest.db_engine` must be sqlite (or
     absent on pre-v1 archives) AND the snapshot payload must start with
     the SQLite magic; PostgreSQL archives are refused here, inside the
     restore path itself (not only by preview),
   * extracts **only manifest-declared members** into a fresh temp
     directory (traversal/absolute/symlink/duplicate/undeclared rejected
     before extraction),
   * prepares the snapshot **in isolation**: `PRAGMA integrity_check`,
     then `alembic upgrade head` (or `stamp head` for dev-lite schemas)
     against the *snapshot copy* — never the live DB. A snapshot revision
     that cannot be brought to this build's head (older, newer or
     diverged history) is refused outright,
   * **compatibility gate** — after preparation the snapshot's table set
     must equal the instance's: an archive missing an instance table or
     covering only part of the schema is rejected (a restore is a FULL
     replacement; stale target-only rows can never survive next to fresh
     ones). An instance still on a different migration revision is told
     to `alembic upgrade head` first,
   * **stages every storage file** into a same-filesystem
     `.aca-restore-*` directory, re-verifying each sha256 against the
     manifest **immediately before it can be applied**,
   * opens the live DB with `BEGIN IMMEDIATE`, `foreign_keys=OFF`,
     `ATTACH`es the prepared snapshot, deletes and re-inserts **every
     table in one transaction**, re-counts each table against the
     snapshot,
   * **applies the staged files while that transaction is still open**
     (each existing destination first moved aside into the stage dir),
     then commits — a file failure at that point rolls the transaction
     back AND moves every touched file back to its pre-restore content,
   * on success the stage directory (including the saved-aside copies) is
     discarded.
4. **Verify** — the response reports `tables_restored`, `rows_restored`
   and `files_applied` (`replacement: "full"`); row counts equal the
   snapshot by construction of the pre-commit check.

`alembic_version` is never taken from the archive: the target keeps its own
(the schema is already at head by step 3).

### Failure behaviour

* **Pre-write rejections** (bad token, wrong engine, corrupt/incompatible
  archive, undeclared member, target not at head, lock busy) raise before
  the transaction opens — the target is untouched **byte-for-byte**; there
  is nothing to roll back and the API says so honestly.
* **Mid-transaction failures** (a file cannot be moved into place while
  the DB transaction is open) roll the open transaction back and
  compensate every touched file from the save-aside copies — the response
  reports the rollback explicitly. Covered by the injected disk-failure
  test in `tests/test_v22_restore_integrity.py`.
* **Crash window (documented limit)** — a hard process death *between*
  the file application and the commit can leave files newer than the
  database. The next restore first recovers any saved-aside file whose
  destination is missing (`_recover_stale_stages`); otherwise take a fresh
  backup before attempting another restore. This window exists because
  files and SQLite commit cannot share one atomic primitive.

---

## 5. Scoped agent-intelligence export

`POST /api/v1/agent-export {"agent_id": …}` (also available in the UI)
returns a JSON document — not a zip — with:

* the agent row (config, business facts, playbook),
* every published `AgentVersion` snapshot,
* knowledge bindings + their bases, documents and chunks,
* approved `AgentExample`s,

and nothing else: `includes` states `customers: false`,
`recordings: false`, `credentials: false`, `secrets: never_plaintext`
explicitly, and the payload is checked against the configured secrets
before it is returned. IDs are preserved; the importer re-scopes what it
must (documented here, tested in `test_export_contains_agent_intelligence_only`).

---

## 6. Model and voice manifests

`config/model_manifest.json` and `config/voice_manifest.json` record the
**logical** identity of what ran: role (LLM/STT/TTS), provider, model key,
and the **configured** file location on the source machine. Paths are
machine-specific by nature — after a cross-machine move the target
instance's own settings win; the manifests exist so the operator (and the
migration checklist) can see exactly what differed. Full semantics live in
`MODEL_RUNTIME_PROFILES.md` (Phase E).

---

## 7. PostgreSQL (production) and cross-engine moves

Format v1 restores are **SQLite-only**. The production stack
(`infra/docker/docker-compose.yml`) runs PostgreSQL + pgvector; for that
deployment the native mechanisms are the correct answer and are what the
upgrade/backup schedule in `CLOUD_DEPLOYMENT.md` (Phase F) will document:

* `pg_dump -Fc` → `pg_restore` for DB + roles,
* volume mounts for `files/` (knowledge + recordings),
* model volumes mounted read-only,

with the same rule this format follows: **never copy a live database file
while writers are attached** — dump from the running service, restore into
a stopped one. A SQLite archive validated by this build reports
`db_engine: sqlite`; a `pg_dump` archive is not accepted by `/restore`
(there is no silent cross-engine path — an explicit, tested migration
procedure is Phase I's job).

---

## 8. Secrets across machines

The archive never contains plaintext secrets. Two things must therefore
travel separately, out-of-band:

1. `SECRET_KEY` (sessions) — set on the target before first login.
2. `SECRETS_ENCRYPTION_KEY` (Fernet) — **without it, provider credentials
   in the restored DB stay encrypted and unreadable.** Rotate credentials
   on the target instead of shipping the key if the source machine is
   being decommissioned.

Both belong in the target's `.env`, never in chat, tickets or Git.

---

## 9. Security properties (tested)

| Property | Test |
| --- | --- |
| Superadmin-only API (create/list/download/validate/preview/restore/export) | route dependency `SuperadminPrincipal` + API tests |
| Path traversal / absolute / `..` members rejected | `test_path_traversal_member_is_rejected` |
| Corrupt bytes rejected (sha256) | `test_corrupt_checksum_is_rejected` |
| Missing manifest rejected | `test_missing_manifest_is_rejected` |
| Future `format_version` rejected | `test_future_format_version_is_rejected` |
| Non-ZIP rejected | `test_not_a_zip_is_rejected` |
| Secret in a DB column aborts creation | `test_secret_in_a_db_column_aborts_creation` |
| Archive bytes contain no configured secret | `test_archive_bytes_never_contain_environment_secrets` |
| Wrong confirmation token never reaches the DB | `test_restore_requires_the_exact_confirmation_token` |
| Pre-write failure leaves live data untouched | `test_restore_from_incompatible_schema_rolls_back` |
| Mid-transaction file failure → DB rollback + file compensation | `test_file_apply_failure_rolls_back_db_and_compensates_files` |
| Undeclared / duplicate / symlink / absolute members rejected | `TestArchiveIntegrity` (`test_v22_restore_integrity.py`) |
| Checksum re-verified immediately before apply | `test_checksum_is_reverified_immediately_before_apply` |
| Declared engine + SQLite byte-proof enforced inside `restore_backup` | `TestEngineValidation` |
| Full-replacement policy (target-only tables rejected, never kept) | `TestReplacementPolicy` |
| Real non-superadmin session refused on restore/preview/validate | `TestRestoreAuthorization` (second-organisation owner + anonymous) |
| Concurrent restore refused (single-run lock) | `test_concurrent_restore_is_refused` |
| Chunked scans — snapshots/secrets/uploads never loaded whole | `_assert_no_secret_leak_file`, `_sha256_zip_member`, `_stream_sha256` |
| Snapshot atomic under a live writer | `test_snapshot_is_atomic_while_writer_commits` |
| Upload size cap (2 GiB) | `_store_upload` in the route |

---

## 10. Owner checklist (same-machine restore)

1. System → Backups → **Create backup** (tick recordings only if you need
   them — the archive gets big).
2. **Download** the zip off the machine (it contains everything).
3. To recover: **Validate** the zip → **Preview restore** → read the row
   deltas → type the token → **Restore now**.
4. Confirm the success line (`tables_restored`, `files_applied`).

Cross-machine migration (path remapping, scenario equivalence, failure +
rollback rehearsal) is the Phase I acceptance workflow and is documented
there when it runs.

## 11. Known limits (honest)

* Restore is SQLite-only in v1 (§7) — PostgreSQL uses `pg_dump`/`pg_restore`.
* Archives are single-tenant snapshots of the whole instance; there is no
  per-tenant subset restore.
* The pre-commit verification compares **row counts** per table, not a
  full content hash of every cell (checksums cover the archive; counts
  cover the applied copy).
* Scheduled backups exist (`scripts/scheduled_backup.py` + cron examples
  in `DEPLOYMENT.md` §5 and `CLOUD_DEPLOYMENT.md` §11) but they run only
  where an operator installs the cron entry — the platform cannot install
  it for you.
* The crash window between file application and commit (§4) is
  fundamental to combining file moves with a SQLite transaction; it is
  narrowed by save-aside + recovery, not eliminated.
* Automated tests ≠ production proof: the first restore onto the owner's
  real data happens only in the Phase I acceptance run, on a copy.
