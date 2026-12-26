"use server";

/**
 * Calendar owner actions (V2 §10): book, reschedule, cancel.
 *
 * Explicit owner intent — distinct from customer claims, so it does not bypass
 * the server-owned confirmation flow (that flow guards CUSTOMER statements).
 * The API owns the rules: idempotent replay, overlap refusal, timezone-honest
 * datetimes. Failures return the API's message verbatim; nothing redirects.
 */

import { revalidatePath } from "next/cache";

import { apiPatch, apiPost } from "@/lib/api";
import { getActionContext } from "@/lib/context";

export interface CalendarActionState {
  error: string | null;
  ok: boolean;
  bookedId?: string;
}

const OK: CalendarActionState = { error: null, ok: true };

function messageOf(result: { ok: boolean; message?: string }): string {
  return result.message || "Request failed.";
}

export async function bookAppointmentAction(payload: {
  start_at: string;
  duration_minutes: number;
  service?: string;
  notes?: string;
  contact_id?: string;
  idempotency_key?: string;
}): Promise<CalendarActionState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Sign in to continue.", ok: false };
  const result = await apiPost<{ id: string }>("/calendar/appointments", ctx, payload);
  if (!result.ok || !result.data) return { error: messageOf(result), ok: false };
  revalidatePath("/calendar");
  return { error: null, ok: true, bookedId: result.data.id };
}

export async function rescheduleAppointmentAction(
  appointmentId: string,
  start_at: string,
): Promise<CalendarActionState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Sign in to continue.", ok: false };
  const result = await apiPatch<{ id: string }>(
    `/calendar/appointments/${appointmentId}`,
    ctx,
    { start_at },
  );
  if (!result.ok) return { error: messageOf(result), ok: false };
  revalidatePath("/calendar");
  return OK;
}

export async function cancelAppointmentAction(
  appointmentId: string,
): Promise<CalendarActionState> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Sign in to continue.", ok: false };
  const result = await apiPost<{ id: string }>(
    `/calendar/appointments/${appointmentId}/cancel`,
    ctx,
  );
  if (!result.ok) return { error: messageOf(result), ok: false };
  revalidatePath("/calendar");
  return OK;
}
