"use server";

/**
 * Client Simulations server actions (V2 §6-C).
 *
 * Scenario saves are inert data; runs are explicit, bounded, and default to
 * tool_mode=none so a batch cannot create tickets or bookings unless the
 * owner flips the side-effect switch for that run. Nothing here claims a
 * result the harness did not actually produce.
 */

import { apiDelete, apiGet, apiPost } from "@/lib/api";
import { getActionContext } from "@/lib/context";

export interface ScenarioCase {
  id: string;
  suite_id: string | null;
  key: string;
  title: string;
  language: string;
  tags: string[];
  script: string[];
  expectations: Record<string, unknown>;
  requires_hardware: boolean;
  created_at: string;
}

export interface RunResultRow {
  id?: string;
  case_key: string;
  status: "running" | "passed" | "failed" | "skipped" | "error";
  score: number | null;
  criteria: Record<string, unknown>;
  transcript: Array<{ speaker: string; text: string }>;
  tool_calls: Array<{ name: string; ok: boolean; error?: string | null }>;
  failure_layer?: string | null;
  failure_reason?: string | null;
  skip_reason?: string | null;
  duration_ms?: number;
}

export interface RunSummary {
  id: string;
  status: string;
  simulated: boolean;
  total_cases: number;
  passed: number;
  failed: number;
  skipped: number;
  score: number | null;
  environment: Record<string, unknown>;
  results?: RunResultRow[];
}

export interface SimState {
  error: string | null;
}

function msg(result: { ok: boolean; message?: string }): string | null {
  return result.ok ? null : (result.message || "Request failed.");
}

export async function ensureSuiteAndListCases(): Promise<
  { ok: true; cases: ScenarioCase[] } | { ok: false; error: string }
> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Sign in to continue." };

  const ensured = await apiPost<{ id: string }>("/evaluations/suites/ensure", ctx);
  if (!ensured.ok || !ensured.data) {
    return { ok: false, error: msg(ensured) ?? "Could not prepare the scenario suite." };
  }
  const listed = await apiGet<{ items?: ScenarioCase[]; results?: ScenarioCase[] }>(
    `/evaluations/suites/${ensured.data.id}/cases`,
    ctx,
    { limit: 200 },
  );
  if (!listed.ok || !listed.data) {
    return { ok: false, error: msg(listed) ?? "Could not list scenarios." };
  }
  return { ok: true, cases: listed.data.items ?? listed.data.results ?? [] };
}

export async function saveScenarioAction(payload: {
  title: string;
  language: string;
  script: string[];
  expectations: Record<string, unknown>;
  tags?: string[];
}): Promise<SimState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Sign in to continue." };
  const result = await apiPost<ScenarioCase>("/evaluations/cases", ctx, payload);
  return { error: result.ok ? null : (msg(result) ?? "Save failed.") };
}

export async function deleteScenarioAction(caseId: string): Promise<SimState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Sign in to continue." };
  const result = await apiDelete(`/evaluations/cases/${caseId}`, ctx);
  return { error: result.ok ? null : (msg(result) ?? "Delete failed.") };
}

export async function startRunAction(payload: {
  agent_id: string;
  languages?: string[];
  max_cases?: number;
  tool_mode?: "none" | "real";
}): Promise<{ ok: true; run: RunSummary } | { ok: false; error: string }> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Sign in to continue." };
  // A bounded simulation batch runs real model turns synchronously and can
  // legitimately exceed the default 8 s API read deadline (17–35 s observed
  // on the owner CPU). Use a generous deadline so the UI shows the real result
  // instead of an "API did not respond within 8000 ms" false failure.
  const result = await apiPost<RunSummary>(
    "/evaluations/runs",
    { ...ctx, timeoutMs: 180000 },
    {
      tool_mode: "none",
      ...payload,
    },
  );
  if (!result.ok || !result.data) {
    return { ok: false, error: msg(result) ?? "Run failed." };
  }
  const detail = await apiGet<RunSummary>(`/evaluations/runs/${result.data.id}`, ctx);
  return { ok: true, run: detail.ok && detail.data ? detail.data : result.data };
}

// ------------------------------------------------------------------------------------
// Adaptive scenario presets (V2 §7)
// ------------------------------------------------------------------------------------

export interface AdaptivePreset {
  id: string;
  name: string;
  persona: string;
  scenario: string;
  goal: string;
  language: string;
  builtin: boolean;
}

export async function listAdaptivePresetsAction(): Promise<
  { ok: true; presets: AdaptivePreset[] } | { ok: false; error: string }
> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Sign in to continue." };
  const result = await apiGet<AdaptivePreset[]>("/evaluations/adaptive/presets", ctx);
  if (!result.ok || !result.data) {
    return { ok: false, error: msg(result) ?? "Could not load presets." };
  }
  return { ok: true, presets: result.data };
}

export async function saveAdaptivePresetAction(payload: {
  name: string;
  persona: string;
  scenario: string;
  goal: string;
  language: string;
}): Promise<{ ok: true; preset: AdaptivePreset } | { ok: false; error: string }> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Sign in to continue." };
  const result = await apiPost<AdaptivePreset>(
    "/evaluations/adaptive/presets",
    ctx,
    payload,
  );
  if (!result.ok || !result.data) {
    return { ok: false, error: msg(result) ?? "Could not save the preset." };
  }
  return { ok: true, preset: result.data };
}

export async function deleteAdaptivePresetAction(
  presetId: string,
): Promise<{ ok: true } | { ok: false; error: string }> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Sign in to continue." };
  const result = await apiDelete(`/evaluations/adaptive/presets/${presetId}`, ctx);
  if (!result.ok) {
    return { ok: false, error: msg(result) ?? "Could not delete the preset." };
  }
  return { ok: true };
}
