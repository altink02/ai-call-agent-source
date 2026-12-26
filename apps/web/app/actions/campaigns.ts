"use server";

/**
 * Campaign lifecycle actions: create, start, pause, cancel.
 *
 * Start/pause/cancel are *explicit server actions with a confirmation step in
 * the UI* — a frontend toggle alone must never be the thing that stops a
 * worker (master prompt §13). The API's response message is shown verbatim so
 * preflight refusals (missing transport, permission problems) reach the
 * operator unchanged.
 */

import { revalidatePath } from "next/cache";

import { apiPost } from "@/lib/api";
import { getActionContext } from "@/lib/context";

export interface CampaignFormState {
  error: string | null;
  fieldErrors: Record<string, string>;
  created: boolean;
}

const OK: CampaignFormState = { error: null, fieldErrors: {}, created: false };

function text(formData: FormData, name: string): string {
  const value = formData.get(name);
  return typeof value === "string" ? value.trim() : "";
}

export async function createCampaignAction(
  _previous: CampaignFormState,
  formData: FormData,
): Promise<CampaignFormState> {
  const ctx = await getActionContext();
  if (!ctx) {
    return { error: "Your session has expired. Sign in again.", fieldErrors: {}, created: false };
  }

  const name = text(formData, "name");
  const agentId = text(formData, "agent_id");
  const fieldErrors: Record<string, string> = {};
  if (!name) fieldErrors.name = "form.required";
  if (!agentId) fieldErrors.agent_id = "campaigns.noAgents";

  if (Object.keys(fieldErrors).length > 0) {
    return { error: "form.fixErrors", fieldErrors, created: false };
  }

  // Everything else keeps the API's defaults: 09:00–17:00 weekdays, respect
  // contact timezone, skip DNC, require consent, concurrency 1. New campaigns
  // are created as drafts/paused — starting is a separate, deliberate action.
  const created = await apiPost<{ id: string }>("/campaigns", ctx, {
    name,
    agent_id: agentId,
    description: text(formData, "description"),
  });
  if (!created.ok) {
    return { error: created.message, fieldErrors: {}, created: false };
  }

  revalidatePath("/campaigns");
  return { error: null, fieldErrors: {}, created: true };
}

export type CampaignIntent = "start" | "pause" | "cancel";

export interface CampaignActionState {
  error: string | null;
  /** Message from the API (success or refusal), shown verbatim. */
  message: string | null;
}

/** Shared action for start / pause / cancel; the campaign id travels in the form. */
export async function campaignIntentAction(
  _previous: CampaignActionState,
  formData: FormData,
): Promise<CampaignActionState> {
  const ctx = await getActionContext();
  if (!ctx) {
    return { error: "Your session has expired. Sign in again.", message: null };
  }

  const campaignId = text(formData, "campaign_id");
  const intent = text(formData, "intent") as CampaignIntent;
  if (!campaignId || !["start", "pause", "cancel"].includes(intent)) {
    return { error: "Missing campaign or action.", message: null };
  }

  const result = await apiPost<{ status?: string; message?: string }>(
    `/campaigns/${campaignId}/${intent}`,
    ctx,
    {},
  );
  revalidatePath("/campaigns");
  if (!result.ok) {
    return { error: result.message, message: null };
  }
  return { error: null, message: result.data?.message ?? null };
}
