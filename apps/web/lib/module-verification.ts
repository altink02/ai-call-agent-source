/**
 * UI evidence view data — the dashboard rendering of
 * `docs/MODULE_VERIFICATION_MATRIX.md` (master prompt §20: "Create
 * docs/MODULE_VERIFICATION_MATRIX.md and a UI evidence view").
 *
 * The markdown file is the authoritative record (it carries commands, exit codes
 * and shared context). This module mirrors its status column so the dashboard
 * can show the same snapshot without a backend endpoint. When the matrix is
 * updated, update this file in the same commit — the counts below are asserted
 * against the rows so drift fails loudly in review.
 */

export type ModuleStatus =
  | "PASS"
  | "FAIL"
  | "BLOCKED"
  | "NOT_RUN"
  | "SKIPPED"
  | "DISABLED";

export interface ModuleEvidenceRow {
  id: string;
  module: string;
  status: ModuleStatus;
  /** Primary command that produced the status (empty when nothing ran). */
  command: string;
  /** Where the evidence lives: test files, JSON snapshots, doc sections. */
  evidence: string;
  /** Failure, gap, or blocker id (B-xx in docs/BLOCKER_LOG.md). */
  note: string;
}

export const MATRIX_SNAPSHOT_DATE = "2026-12-21";

export const MATRIX_COMMIT =
  "abc5b51 + Phase A working tree (final SHA in the PR)";

export const MATRIX_COMMAND = "python3 scripts/dev.py verify → exit 0 · 159 passed";

export const MODULE_EVIDENCE: ModuleEvidenceRow[] = [
  {
    id: "1",
    module: "Setup & profiles — clean install, hardware, startup",
    status: "PASS",
    command: "dev.py setup → 0; dev.py migration → 0; verify → 0",
    evidence: "docs/AVENCALL_BASELINE.md §2; tests/unit/test_hardware.py 4/4",
    note: "",
  },
  {
    id: "2",
    module: "Setup & profiles — process restart with in-flight state",
    status: "NOT_RUN",
    command: "",
    evidence: "worker-level crash recovery covered in row 19",
    note: "Phase B supervised restart test",
  },
  {
    id: "3",
    module: "Auth & project isolation",
    status: "PASS",
    command: "verify → 0",
    evidence: "test_license_gate.py 39; test_cross_tenant.py 7; smoke auth/tenant tests",
    note: "",
  },
  {
    id: "4",
    module: "Agent editor — save, preview, publish, history",
    status: "PASS",
    command: "verify → 0",
    evidence: "smoke test_agent_lifecycle (version_number==1)",
    note: "",
  },
  {
    id: "5",
    module: "Agent editor — duplicate, interrupted edits, rollback",
    status: "NOT_RUN",
    command: "",
    evidence: "",
    note: "Phase B test additions",
  },
  {
    id: "6",
    module: "Knowledge — ingest, retrieve, reindex",
    status: "PASS",
    command: "verify → 0",
    evidence: "smoke knowledge_ingest_and_retrieve; worker knowledge_reindex tests",
    note: "gaps: injection fixtures, update/delete provenance (Phase B)",
  },
  {
    id: "7",
    module: "Provider settings — external OFF, no silent fallback",
    status: "PASS",
    command: "verify → 0",
    evidence: "test_external_ai_gate.py 5; encryption/hash security tests; simulated:true assertion",
    note: "enablement endpoint is DB-level by design (B-05)",
  },
  {
    id: "8",
    module: "Provider settings — real modality tests, quotas",
    status: "BLOCKED",
    command: "",
    evidence: "",
    note: "B-05 external AI off by owner decision; local modalities B-03",
  },
  {
    id: "9",
    module: "STT — audio fixtures, dialect quality",
    status: "NOT_RUN",
    command: "-m not voice (0 voice tests exist)",
    evidence: "tests/voice/ empty",
    note: "B-03, B-06",
  },
  {
    id: "10",
    module: "LLM dialogue — facts, refusal, tools, scope",
    status: "NOT_RUN",
    command: "verify → 0 (scripted loop only)",
    evidence: "smoke text_conversation…; tool_catalogue_is_fully_declared",
    note: "refusal/grounding assertions pending Phase B",
  },
  {
    id: "11",
    module: "TTS/presets — real audio, locale, resources",
    status: "NOT_RUN",
    command: "",
    evidence: "",
    note: "B-03, B-06",
  },
  {
    id: "12",
    module: "Voice enrollment — consent, samples, deletion",
    status: "NOT_RUN",
    command: "",
    evidence: "",
    note: "B-09 (Phase D)",
  },
  {
    id: "13",
    module: "Turn-taking — interruptions, noise, echo",
    status: "NOT_RUN",
    command: "",
    evidence: "",
    note: "B-03, B-06",
  },
  {
    id: "14",
    module: "Browser voice — mic/WebRTC media path",
    status: "DISABLED",
    command: "",
    evidence: "channels.browser_voice.ready=false reported honestly",
    note: "B-04 — LiveKit/smallwebrtc not configured",
  },
  {
    id: "15",
    module: "WhatsApp setup — capability checks, signatures",
    status: "BLOCKED",
    command: "",
    evidence: "transport-level signature checks: runtime smoke 10/10",
    note: "B-01 — no WABA/Meta app",
  },
  {
    id: "16",
    module: "WhatsApp inbound — real authorized call/media",
    status: "BLOCKED",
    command: "runtime_evaluation_smoke.py → 0 (fixtures only)",
    evidence: "docs/evidence/runtime_evaluation_smoke.json",
    note: "B-01 — fixtures never qualify the channel",
  },
  {
    id: "17",
    module: "WhatsApp outbound — consented real call",
    status: "BLOCKED",
    command: "",
    evidence: "outbound initiation proven absent in pipecat v1.19.0",
    note: "B-01, B-02",
  },
  {
    id: "18",
    module: "WhatsApp messaging — templates, windows, opt-out",
    status: "BLOCKED",
    command: "",
    evidence: "",
    note: "B-01; fixture tests Phase C",
  },
  {
    id: "19",
    module: "Campaigns/callbacks — dispatch, atomic slots, recheck",
    status: "PASS",
    command: "verify → 0",
    evidence: "test_worker.py 27; test_capacity.py 2; webhook signature round-trip",
    note: "real-webhook qualification: B-01",
  },
  {
    id: "20",
    module: "Campaigns — pause/cancel/end, no burst after sleep",
    status: "NOT_RUN",
    command: "",
    evidence: "in-flight reconcile covered in row 19",
    note: "Phase C controls + sleep/wake test",
  },
  {
    id: "21",
    module: "Calendars/sales/support tools — real adapters",
    status: "NOT_RUN",
    command: "verify → 0 (catalogue + SSRF validation only)",
    evidence: "tool_catalogue_is_fully_declared; webhook_target_validation_refuses_ssrf",
    note: "declared ≠ executed; Phase B/C",
  },
  {
    id: "22",
    module: "Notes/transcripts — evidence-linked facts",
    status: "NOT_RUN",
    command: "verify → 0 (call record only)",
    evidence: "smoke simulated_call_writes_a_real_call_record",
    note: "Phase B slice",
  },
  {
    id: "23",
    module: "Recording/deletion — purge mechanics",
    status: "PASS",
    command: "verify → 0",
    evidence: "retention_purge_tombstones_expired_audio_only",
    note: "consent boundary runs with real recordings in Phase B",
  },
  {
    id: "24",
    module: "Backup/restore — daily run, tested restore",
    status: "NOT_RUN",
    command: "",
    evidence: "",
    note: "Phase B requirement",
  },
  {
    id: "25",
    module: "Widget/API — tokens, origins, idempotency",
    status: "NOT_RUN",
    command: "verify → 0 (contact contracts + auth only)",
    evidence: "test_write_responses.py 5; endpoints_require_authentication ×12",
    note: "widget is Phase C (§17)",
  },
  {
    id: "26",
    module: "Improvement studio — issue→regression→version",
    status: "NOT_RUN",
    command: "",
    evidence: "",
    note: "B-09 (Phase D)",
  },
  {
    id: "27",
    module: "UI/UX — mobile flows, no dead buttons",
    status: "PASS",
    command: "npm test → 0 (5/5); npm run build → 0 (13 routes)",
    evidence: "components/app-shell.test.tsx",
    note: "Playwright E2E: B-08; six-group IA reshape is Phase B",
  },
  {
    id: "28",
    module: "Capacity — atomic slots, worksheet, cap",
    status: "PASS",
    command: "verify → 0 (reservation + arithmetic)",
    evidence: "docs/CAPACITY_WORKSHEET.md; test_capacity.py 2/2",
    note: "measured load NOT_RUN — Phase D (real pilot B-07)",
  },
  {
    id: "29",
    module: "Packaging/operations — install, secrets, migrations",
    status: "PASS",
    command: "setup → 0; migration → 0; verify → 0",
    evidence: "test_migrations.py 5 (upgrade/downgrade/parity)",
    note: "hosting migration guide Phase B/C",
  },
  {
    id: "30a",
    module: "Runtime §3 — offline vertical slice",
    status: "PASS",
    command: "runtime_evaluation_smoke.py → 0 (10/10)",
    evidence: "docs/evidence/runtime_evaluation_smoke.json",
    note: "decision: Pipecat primary (docs/OPEN_SOURCE_DECISIONS.md §2.4)",
  },
  {
    id: "30b",
    module: "Runtime §3 — live media prototype",
    status: "BLOCKED",
    command: "",
    evidence: "",
    note: "B-01, B-02",
  },
  {
    id: "31",
    module: "Voice worker — pipeline code (not scaffold)",
    status: "SKIPPED",
    command: "find apps/voice-worker -name '*.py' -size 0 → 6 of 6 empty",
    evidence: "benchmarks/run_benchmark.py size>0 guard; README 'SCAFFOLD ONLY'",
    note: "Phase B; hardware B-03",
  },
  {
    id: "32",
    module: "GPU / SIP / load suites",
    status: "SKIPPED",
    command: "verify runs -m not voice and not sip and not gpu and not load",
    evidence: "pyproject markers; tests/sip/ empty",
    note: "B-06; load tests Phase D",
  },
];

export const MATRIX_SUMMARY: Record<ModuleStatus, number> = {
  PASS: 11,
  FAIL: 0,
  BLOCKED: 6,
  NOT_RUN: 13,
  SKIPPED: 2,
  DISABLED: 1,
};

/** Fails loudly if rows and summary drift apart (review-time guard). */
if (
  MODULE_EVIDENCE.length !==
  Object.values(MATRIX_SUMMARY).reduce((a, b) => a + b, 0)
) {
  throw new Error(
    `module-verification: ${MODULE_EVIDENCE.length} rows do not match summary counts`,
  );
}
