"use server";

/**
 * Settings server actions: Business/Privacy and Channels → WhatsApp (V2 §11).
 *
 * Each channel action is its own explicit step — Save, Test connection and
 * Webhook registration never piggy-back on each other, and none of them can
 * send a message, place a call or enable billing. Secret fields are write-only:
 * they travel browser → action → API and are never read back.
 */

import { revalidatePath } from "next/cache";

import { apiGet, apiPatch, apiPost } from "@/lib/api";
import { getActionContext } from "@/lib/context";
import type {
  BusinessSettings,
  WhatsAppChannelView,
  WhatsAppTestResult,
  WhatsAppWebhookResult,
} from "@/lib/types";

export interface SettingsActionState {
  error: string | null;
  ok: boolean;
}

const OK: SettingsActionState = { error: null, ok: true };

function messageOf(result: { ok: boolean; message?: string }): string | null {
  return result.ok ? null : (result.message || "Request failed.");
}

export async function getWhatsAppAction(): Promise<
  { ok: true; channel: WhatsAppChannelView } | { ok: false; error: string }
> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Sign in to continue." };
  const result = await apiGet<WhatsAppChannelView>("/api/v1/settings/channels/whatsapp", ctx);
  if (!result.ok || !result.data) return { ok: false, error: messageOf(result) ?? "Load failed." };
  return { ok: true, channel: result.data };
}

export interface WhatsAppSavePayload {
  phone_number_id?: string;
  display_phone_number?: string;
  graph_version?: string;
  business_country?: string;
  meta_app_id?: string;
  callback_url?: string;
  inbound_enabled?: boolean;
  default_language?: string;
  token?: string;
  app_secret?: string;
  verify_token?: string;
}

export async function saveWhatsAppAction(
  _prev: SettingsActionState,
  payload: WhatsAppSavePayload,
): Promise<SettingsActionState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Sign in to continue.", ok: false };
  // Secrets are omitted when blank so "empty = keep the stored value" holds.
  const body: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(payload)) {
    if (value !== undefined && value !== null && value !== "") body[key] = value;
  }
  const result = await apiPatch<WhatsAppChannelView>(
    "/api/v1/settings/channels/whatsapp",
    ctx,
    body,
  );
  if (!result.ok) return { error: messageOf(result) ?? "Save failed.", ok: false };
  revalidatePath("/settings/channels");
  return OK;
}

export async function testWhatsAppAction(): Promise<
  { ok: true; result: WhatsAppTestResult } | { ok: false; error: string }
> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Sign in to continue." };
  const result = await apiPost<WhatsAppTestResult>(
    "/api/v1/settings/channels/whatsapp/test",
    ctx,
  );
  if (!result.ok || !result.data) return { ok: false, error: messageOf(result) ?? "Test failed." };
  revalidatePath("/settings/channels");
  return { ok: true, result: result.data };
}

export async function registerWhatsAppWebhookAction(): Promise<
  { ok: true; result: WhatsAppWebhookResult } | { ok: false; error: string }
> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Sign in to continue." };
  const result = await apiPost<WhatsAppWebhookResult>(
    "/api/v1/settings/channels/whatsapp/webhook",
    ctx,
  );
  if (!result.ok || !result.data) return { ok: false, error: messageOf(result) ?? "Request failed." };
  revalidatePath("/settings/channels");
  return { ok: true, result: result.data };
}

export async function getBusinessAction(): Promise<
  { ok: true; business: BusinessSettings } | { ok: false; error: string }
> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Sign in to continue." };
  const result = await apiGet<BusinessSettings>("/api/v1/settings/business", ctx);
  if (!result.ok || !result.data) return { ok: false, error: messageOf(result) ?? "Load failed." };
  return { ok: true, business: result.data };
}

export async function patchBusinessAction(
  _prev: SettingsActionState,
  payload: Partial<
    Pick<
      BusinessSettings,
      | "name"
      | "timezone"
      | "default_locale"
      | "recording_enabled"
      | "recording_retention_days"
      | "transcript_retention_days"
      | "disclosure_required"
      | "pii_redaction_enabled"
      | "business_hours"
      | "holidays"
    >
  >,
): Promise<SettingsActionState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Sign in to continue.", ok: false };
  const body: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(payload)) {
    if (value !== undefined && value !== null && value !== "") body[key] = value;
  }
  const result = await apiPatch<BusinessSettings>("/api/v1/settings/business", ctx, body);
  if (!result.ok) return { error: messageOf(result) ?? "Save failed.", ok: false };
  revalidatePath("/settings/business");
  revalidatePath("/settings/privacy");
  return OK;
}
