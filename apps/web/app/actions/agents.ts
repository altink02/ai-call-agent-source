"use server";

/**
 * Agent lifecycle Server Actions: create, publish, delete.
 *
 * Design rules, all of which follow from this being a *write* path rather than a read path:
 *
 * 1. **Validation is server-side, and the API's message is shown verbatim.** The browser also has
 *    `required` and `pattern` attributes, but those are a convenience, not the check. The API owns
 *    the rules — password strength, phone length, template validity — and paraphrasing its
 *    messages would lose the specific detail (for example the accepted national phone lengths).
 * 2. **A failure returns state; it never redirects.** A redirect from inside a form submission
 *    throws away everything the operator typed. Only success navigates.
 * 3. **A missing session returns a message, not a redirect.** Same reason.
 * 4. **Publish is explicit and separate from save.** Calls use the *published* version, so a
 *    configuration change must never silently take effect on live traffic. The UI says so.
 */

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import { apiDelete, apiGet, apiPatch, apiPost } from "@/lib/api";
import { getActionContext } from "@/lib/context";
import type { AgentDetail, AgentVersionDetail, AgentVersionPublic } from "@/lib/types";

export interface AgentFormState {
  error: string | null;
  /** Field-level messages, keyed by form field name. */
  fieldErrors: Record<string, string>;
}

const OK: AgentFormState = { error: null, fieldErrors: {} };

/** The languages the platform is built for, in the order an operator is most likely to want them. */
const SUPPORTED = ["de", "sq", "en"] as const;

function text(formData: FormData, name: string): string {
  const value = formData.get(name);
  return typeof value === "string" ? value.trim() : "";
}

function number(formData: FormData, name: string, fallback: number): number {
  const raw = text(formData, name);
  if (!raw) return fallback;
  const parsed = Number(raw);
  return Number.isFinite(parsed) ? parsed : fallback;
}

export async function createAgentAction(
  _previous: AgentFormState,
  formData: FormData,
): Promise<AgentFormState> {
  const ctx = await getActionContext();
  if (!ctx) {
    return { error: "Your session has expired. Sign in again.", fieldErrors: {} };
  }

  const name = text(formData, "name");
  const fieldErrors: Record<string, string> = {};
  if (!name) fieldErrors.name = "form.required";
  if (name.length > 200) fieldErrors.name = "agents.name is limited to 200 characters.";

  // The API requires at least one supported language, and the default must be among them —
  // otherwise the agent would greet in a language it claims not to speak.
  const languages: string[] = SUPPORTED.filter((code) => formData.get(`lang_${code}`) === "on");
  const requestedDefault = text(formData, "default_language");
  // Only accept a default the form could actually have offered; anything else falls back to the
  // first selected language rather than being passed through to the API to be rejected.
  const defaultLanguage = languages.includes(requestedDefault)
    ? requestedDefault
    : (languages[0] ?? "de");
  if (languages.length === 0) {
    fieldErrors.languages = "Select at least one language.";
  } else if (!languages.includes(defaultLanguage)) {
    fieldErrors.default_language = "The default language must be one of the selected languages.";
  }

  if (Object.keys(fieldErrors).length > 0) {
    return { error: "form.fixErrors", fieldErrors };
  }

  const payload = {
    name,
    description: text(formData, "description"),
    template: text(formData, "template") || "custom_blank",
    direction: text(formData, "direction") || "inbound",
    default_language: defaultLanguage,
    supported_languages: languages,
    language_priority: languages,
    language_switch_enabled: formData.get("language_switch_enabled") === "on",
    address_form: text(formData, "address_form") || "Sie",
    albanian_variant: text(formData, "albanian_variant") || "auto",
    timezone: text(formData, "timezone") || "Europe/Berlin",
    // Left empty on purpose: the API's template engine fills the greeting, system prompt and
    // suggested tools from the chosen template. Sending "" is what lets that happen.
    greeting: text(formData, "greeting"),
    max_call_seconds: number(formData, "max_call_seconds", 600),
    recording_mode: text(formData, "recording_mode") || "off",
    disclosure_required: formData.get("disclosure_required") === "on",
  };

  const created = await apiPost<AgentDetail>("/agents", ctx, payload);
  if (!created.ok) {
    return { error: created.message, fieldErrors: {} };
  }

  revalidatePath("/agents");
  // Only success navigates.
  redirect(`/agents/${created.data.id}?created=1`);
}

export async function publishAgentAction(
  _previous: AgentFormState,
  formData: FormData,
): Promise<AgentFormState> {
  const ctx = await getActionContext();
  if (!ctx) {
    return { error: "Your session has expired. Sign in again.", fieldErrors: {} };
  }

  const agentId = text(formData, "agent_id");
  if (!agentId) return { error: "Missing agent id.", fieldErrors: {} };

  const published = await apiPost<AgentVersionPublic>(`/agents/${agentId}/publish`, ctx, {
    label: text(formData, "label"),
    changelog: text(formData, "changelog"),
  });

  if (!published.ok) {
    return { error: published.message, fieldErrors: {} };
  }

  revalidatePath("/agents");
  revalidatePath(`/agents/${agentId}`);
  return OK;
}

export async function deleteAgentAction(
  _previous: AgentFormState,
  formData: FormData,
): Promise<AgentFormState> {
  const ctx = await getActionContext();
  if (!ctx) {
    return { error: "Your session has expired. Sign in again.", fieldErrors: {} };
  }

  const agentId = text(formData, "agent_id");
  if (!agentId) return { error: "Missing agent id.", fieldErrors: {} };

  const removed = await apiDelete<unknown>(`/agents/${agentId}`, ctx);
  if (!removed.ok) {
    return { error: removed.message, fieldErrors: {} };
  }

  revalidatePath("/agents");
  redirect("/agents");
}


// --------------------------------------------------------------------------------------
// Phase 2 — Agent Studio writes: structured config + examples
// --------------------------------------------------------------------------------------

export interface ActionResult {
  error: string | null;
  /** True when the API accepted the change. */
  ok: boolean;
}

const ACTION_OK: ActionResult = { error: null, ok: true };

/**
 * Patch arbitrary agent configuration (name, language, model, instructions,
 * playbook, rules). The API validates and owns the rules; this action only
 * transports them and reports the API's message verbatim on failure.
 *
 * JSON-shaped fields (instructions/playbook/agent_rules) arrive already parsed
 * — the client's editor validates before it ever gets here.
 */
export async function patchAgentAction(
  agentId: string,
  patch: Record<string, unknown>,
): Promise<ActionResult> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  if (!agentId) return { error: "Missing agent id.", ok: false };

  const updated = await apiPatch<AgentDetail>(`/agents/${agentId}`, ctx, patch);
  if (!updated.ok) return { error: updated.message, ok: false };

  revalidatePath(`/agents/${agentId}`);
  revalidatePath("/agents");
  return ACTION_OK;
}

export interface ExamplePayload {
  customer_says: string;
  assistant_should_say: string;
  action_hint?: string;
  why?: string;
  language: string;
  scenario?: string;
  status?: "draft" | "approved" | "disabled";
  origin?: "manual" | "correction";
  source_message?: string;
  source_reply?: string;
}

export async function createExampleAction(
  agentId: string,
  payload: ExamplePayload,
): Promise<ActionResult & { id?: string }> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const created = await apiPost<{ id: string }>(`/agents/${agentId}/examples`, ctx, payload);
  if (!created.ok) return { error: created.message, ok: false };

  revalidatePath(`/agents/${agentId}`);
  return { ...ACTION_OK, id: created.data.id };
}

export async function patchExampleAction(
  agentId: string,
  exampleId: string,
  patch: Record<string, unknown>,
): Promise<ActionResult> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const updated = await apiPatch<unknown>(
    `/agents/${agentId}/examples/${exampleId}`,
    ctx,
    patch,
  );
  if (!updated.ok) return { error: updated.message, ok: false };

  revalidatePath(`/agents/${agentId}`);
  return ACTION_OK;
}

export async function deleteExampleAction(
  agentId: string,
  exampleId: string,
): Promise<ActionResult> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const removed = await apiDelete<unknown>(
    `/agents/${agentId}/examples/${exampleId}`,
    ctx,
  );
  if (!removed.ok) return { error: removed.message, ok: false };

  revalidatePath(`/agents/${agentId}`);
  return ACTION_OK;
}


/** POST /agents/{id}/rollback — restore a prior version into the draft. */
export interface VersionConfigResult {
  ok: boolean;
  error?: string;
  config?: Record<string, unknown>;
  version_number?: number;
}

/** Read one version's stored configuration — used by the draft-vs-published
 * comparison. A read path: no revalidate, no redirect, errors as state. */
export async function getAgentVersionAction(
  agentId: string,
  versionId: string,
): Promise<VersionConfigResult> {
  const ctx = await getActionContext();
  if (!ctx) return { ok: false, error: "Your session has expired. Sign in again." };

  const result = await apiGet<AgentVersionDetail>(
    `/agents/${agentId}/versions/${versionId}`,
    ctx,
  );
  if (!result.ok) return { ok: false, error: result.message };
  return {
    ok: true,
    config: result.data.config ?? {},
    version_number: result.data.version_number,
  };
}

export async function rollbackAgentAction(
  agentId: string,
  versionId: string,
): Promise<ActionResult> {
  const ctx = await getActionContext();
  if (!ctx) return { error: "Your session has expired. Sign in again.", ok: false };

  const restored = await apiPost<AgentDetail>(`/agents/${agentId}/rollback`, ctx, {
    version_id: versionId,
  });
  if (!restored.ok) return { error: restored.message, ok: false };

  revalidatePath(`/agents/${agentId}`);
  revalidatePath("/agents");
  return ACTION_OK;
}
