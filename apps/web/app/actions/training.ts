"use server";

/**
 * Training Studio Server Actions (V2.2 Phase G).
 *
 * Same rules as the agent actions: the API owns validation and its message
 * is shown verbatim; failures return state instead of redirecting; a
 * missing session returns a message. Nothing here runs training — the API
 * has no such endpoint and this file does not pretend otherwise.
 */

import { revalidatePath } from "next/cache";

import { apiGet, apiPost } from "@/lib/api";
import { getActionContext } from "@/lib/context";

export interface TrainingFormState {
  error: string | null;
  ok: boolean;
  message?: string;
  report?: {
    counts: { submitted: number; valid: number; invalid: number; duplicates: number };
    invalid: { index: number; reason: string }[];
    duplicates: { index: number; duplicate_of: string }[];
    audio_missing_authorization: number[];
  };
}

const OK: TrainingFormState = { error: null, ok: true };

function text(formData: FormData, name: string): string {
  const value = formData.get(name);
  return typeof value === "string" ? value.trim() : "";
}

export async function createDatasetAction(
  _previous: TrainingFormState,
  formData: FormData,
): Promise<TrainingFormState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const name = text(formData, "name");
  const variant = text(formData, "variant");
  const agentId = text(formData, "agent_id");
  if (!name || !variant || !agentId) {
    return { error: "Name, language variant and agent are required.", ok: false };
  }
  const created = await apiPost<{ id: string }>(
    "/training/datasets",
    ctx,
    {
      agent_id: agentId,
      name,
      variant,
      modality: text(formData, "modality") || "text",
      description: text(formData, "description"),
      eval_ratio: Number(text(formData, "eval_ratio") || "0.2"),
      split_seed: text(formData, "split_seed") || undefined,
    },
  );
  if (!created.ok) {
    return { error: created.message || "Could not create the dataset.", ok: false };
  }
  revalidatePath(`/agents/${agentId}/training`);
  return { ...OK, message: "Dataset created from approved examples." };
}

export async function snapshotVersionAction(
  _previous: TrainingFormState,
  formData: FormData,
): Promise<TrainingFormState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const datasetId = text(formData, "dataset_id");
  const agentId = text(formData, "agent_id");
  if (!datasetId || !agentId) return { error: "Dataset is required.", ok: false };

  const created = await apiPost<{ version: number; checksum_sha256: string }>(
    `/training/datasets/${datasetId}/versions`,
    ctx,
    { notes: text(formData, "notes") },
  );
  if (!created.ok) {
    return { error: created.message || "Could not snapshot the dataset.", ok: false };
  }
  revalidatePath(`/agents/${agentId}/training`);
  return { ...OK, message: `Version ${created.data.version} saved (${created.data.checksum_sha256.slice(0, 12)}…).` };
}

export async function validateImportAction(
  _previous: TrainingFormState,
  formData: FormData,
): Promise<TrainingFormState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const datasetId = text(formData, "dataset_id");
  if (!datasetId) return { error: "Dataset is required.", ok: false };

  let items: unknown;
  try {
    items = JSON.parse(text(formData, "items"));
  } catch {
    return { error: "The items field must be valid JSON.", ok: false };
  }
  const report = await apiPost<TrainingFormState["report"]>(
    `/training/datasets/${datasetId}/validate`,
    ctx,
    { items },
  );
  if (!report.ok) {
    return { error: report.message || "Validation failed.", ok: false };
  }
  return { ...OK, report: report.data };
}

export async function appendItemsAction(
  _previous: TrainingFormState,
  formData: FormData,
): Promise<TrainingFormState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const datasetId = text(formData, "dataset_id");
  const agentId = text(formData, "agent_id");
  if (!datasetId || !agentId) return { error: "Dataset is required.", ok: false };

  let items: unknown;
  try {
    items = JSON.parse(text(formData, "items"));
  } catch {
    return { error: "The items field must be valid JSON.", ok: false };
  }
  const appended = await apiPost<{ appended: number; report: TrainingFormState["report"] }>(
    `/training/datasets/${datasetId}/items`,
    ctx,
    { items },
  );
  if (!appended.ok) {
    return { error: appended.message || "Could not append items.", ok: false };
  }
  revalidatePath(`/agents/${agentId}/training`);
  const data = appended.data;
  return {
    ...OK,
    message:
      data.appended === 0
        ? "Nothing appended — every submitted item was rejected."
        : `Appended ${data.appended} item(s).`,
    report: data.report,
  };
}

export interface ExportResult {
  error: string | null;
  /** The export document as JSON text, ready for a Blob download. */
  content?: string;
  filename?: string;
}

/** Fetch one immutable version's export server-side so the browser token
 * never touches the download path; the console turns this into a Blob. */
export async function exportVersionAction(
  datasetId: string,
  version: number,
): Promise<ExportResult> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again." };
  const doc = await apiGet<Record<string, unknown>>(
    `/training/datasets/${datasetId}/versions/${version}/export`,
    ctx,
  );
  if (!doc.ok) {
    return { error: doc.message || "Export failed." };
  }
  return {
    error: null,
    content: JSON.stringify(doc.data, null, 2),
    filename: `dataset-v${version}.json`,
  };
}

export interface CompareState {
  error: string | null;
  comparison?: {
    left: { run_id: string; score: number | null; passed: number; failed: number };
    right: { run_id: string; score: number | null; passed: number; failed: number };
    comparison: {
      left_mean: number | null;
      right_mean: number | null;
      case_count: number;
      regressions: string[];
      improvements: string[];
      unchanged: string[];
      new_in_right: string[];
      missing_from_right: string[];
    };
    note: string;
  };
}

/** Objective comparison of two evaluation runs (server-side fetch keeps the
 * token out of the browser). */
export async function compareRunsAction(
  left: string,
  right: string,
): Promise<CompareState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again." };
  if (!left || !right) return { error: "Pick two runs to compare." };
  const result = await apiGet<CompareState["comparison"]>(
    "/training/compare",
    ctx,
    { left, right },
  );
  if (!result.ok) return { error: result.message || "Comparison failed." };
  return { error: null, comparison: result.data };
}
