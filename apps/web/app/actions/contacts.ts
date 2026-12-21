"use server";

/**
 * Contact creation (the contacts page previously had no create affordance at
 * all — the API supported it, the UI never offered it).
 *
 * Same rules as the agent actions: the API owns validation and its message is
 * shown verbatim; failures return state (never redirect, so nothing typed is
 * lost); only success revalidates the list.
 */

import { revalidatePath } from "next/cache";

import { apiPost } from "@/lib/api";
import { getActionContext } from "@/lib/context";

export interface ContactFormState {
  error: string | null;
  fieldErrors: Record<string, string>;
  /** True exactly once after a successful create — lets the form reset. */
  created: boolean;
}

const OK: ContactFormState = { error: null, fieldErrors: {}, created: false };

function text(formData: FormData, name: string): string {
  const value = formData.get(name);
  return typeof value === "string" ? value.trim() : "";
}

export async function createContactAction(
  _previous: ContactFormState,
  formData: FormData,
): Promise<ContactFormState> {
  const ctx = await getActionContext();
  if (!ctx) {
    return { error: "Your session has expired. Sign in again.", fieldErrors: {}, created: false };
  }

  const phone = text(formData, "phone");
  const fieldErrors: Record<string, string> = {};
  if (!phone) fieldErrors.phone = "form.required";

  if (Object.keys(fieldErrors).length > 0) {
    return { error: "form.fixErrors", fieldErrors, created: false };
  }

  const payload = {
    first_name: text(formData, "first_name"),
    last_name: text(formData, "last_name"),
    phone,
    language: text(formData, "language") || "de",
    company: text(formData, "company") || null,
    email: text(formData, "email") || null,
    notes: text(formData, "notes"),
  };

  const created = await apiPost<{ id: string }>("/contacts", ctx, payload);
  if (!created.ok) {
    return { error: created.message, fieldErrors: {}, created: false };
  }

  revalidatePath("/contacts");
  return { error: null, fieldErrors: {}, created: true };
}

export interface PermissionRequestState {
  error: string | null;
  /** API message shown verbatim (success or refusal — throttles included). */
  message: string | null;
}

/** Send Meta's call-permission request to one contact (operator-initiated only). */
export async function requestCallPermissionAction(
  _previous: PermissionRequestState,
  formData: FormData,
): Promise<PermissionRequestState> {
  const ctx = await getActionContext();
  if (!ctx) {
    return { error: "Your session has expired. Sign in again.", message: null };
  }
  const contactId = String(formData.get("contact_id") ?? "").trim();
  if (!contactId) {
    return { error: "Missing contact.", message: null };
  }
  const result = await apiPost<{ status?: string; message_id?: string }>(
    `/contacts/${contactId}/call-permission`,
    ctx,
    {},
  );
  // Revalidate so the pill reflects PENDING immediately.
  revalidatePath("/contacts");
  if (!result.ok) {
    return { error: result.message, message: null };
  }
  return {
    error: null,
    message: result.data?.message_id
      ? `request sent (${result.data.message_id})`
      : "request sent",
  };
}
