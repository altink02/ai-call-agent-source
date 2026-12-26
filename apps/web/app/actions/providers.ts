"use server";

/**
 * Model Manager server actions: connection test, model discovery, genuine
 * inference test, and configuration edits (endpoint / selected model).
 *
 * Design rules inherited from the other action modules:
 * 1. The API owns validation; its message is shown verbatim.
 * 2. Failures return state — never a redirect (the operator keeps their input).
 * 3. Discovery and inference get a longer deadline than the default 8 s: a
 *    first contact with a cold runtime can legitimately take longer, and a
 *    false "unreachable" would be dishonest.
 */

import { revalidatePath } from "next/cache";

import { apiGet, apiPatch, apiPost } from "@/lib/api";
import { getActionContext } from "@/lib/context";

export interface ActionResult {
  error: string | null;
  ok: boolean;
}

const ACTION_OK: ActionResult = { error: null, ok: true };

/** POST /providers/{id}/test — an HTTP health ping. Not proof of inference. */
export async function testProviderConnectionAction(
  providerId: string,
): Promise<ActionResult & { detail?: string; ok_state?: boolean }> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const result = await apiPost<{ ok: boolean; detail: string | null }>(
    `/providers/${providerId}/test`,
    ctx,
    {},
  );
  if (!result.ok) return { error: result.message, ok: false };
  return { ...ACTION_OK, detail: result.data.detail ?? undefined, ok_state: result.data.ok };
}

export interface DiscoveredModel {
  id: string;
  name: string | null;
  size_bytes: number | null;
  family: string | null;
  quantization: string | null;
  source: string;
}

export interface ProviderModelsResult {
  discovery: "ok" | "unsupported" | "failed";
  provider: string;
  endpoint: string;
  detail: string | null;
  models: DiscoveredModel[];
  manual_entry_required: boolean;
}

/** GET /providers/{id}/models — ask the runtime which models it serves. */
export async function discoverModelsAction(
  providerId: string,
): Promise<ActionResult & { result?: ProviderModelsResult }> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const result = await apiGet<ProviderModelsResult>(
    `/providers/${providerId}/models`,
    { ...ctx, timeoutMs: 20000 },
  );
  if (!result.ok) return { error: result.message, ok: false };
  return { ...ACTION_OK, result: result.data };
}

export interface InferenceTestResult {
  ok: boolean;
  provider: string;
  model: string | null;
  reply_preview: string | null;
  latency_ms: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  simulated: boolean;
  detail: string | null;
  recorded: boolean;
}

/**
 * POST /providers/{id}/inference-test — a genuine generation. This is the only
 * honest "Test Model": an HTTP 200 on /test proves the socket is open, not
 * that a model can answer.
 */
export async function inferenceTestAction(
  providerId: string,
  prompt: string,
  model?: string,
): Promise<ActionResult & { result?: InferenceTestResult }> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const response = await apiPost<InferenceTestResult>(
    `/providers/${providerId}/inference-test`,
    { ...ctx, timeoutMs: 60000 },
    { prompt, ...(model ? { model } : {}) },
  );
  if (!response.ok) return { error: response.message, ok: false };
  return { ...ACTION_OK, result: response.data };
}

/** PATCH /providers/{id} — endpoint, selected default model, timeout. */
export async function patchProviderAction(
  providerId: string,
  patch: Record<string, unknown>,
): Promise<ActionResult> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const updated = await apiPatch<unknown>(`/providers/${providerId}`, ctx, patch);
  if (!updated.ok) return { error: updated.message, ok: false };

  revalidatePath("/settings/models");
  revalidatePath("/providers");
  return ACTION_OK;
}
