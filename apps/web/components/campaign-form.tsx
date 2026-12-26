"use client";

import { useActionState, useState } from "react";

import {
  type CampaignFormState,
  createCampaignAction,
} from "@/app/actions/campaigns";
import { Field, FormError, FormSuccess, SubmitButton, inputClass } from "@/components/form-controls";
import { type Locale, translator } from "@/lib/dictionaries";

export interface CampaignAgentOption {
  id: string;
  name: string;
}

/**
 * Create-campaign form. Conservative defaults are the API's: weekday
 * 09:00–17:00 window, contact timezone respected, DNC skipped, consent
 * required, concurrency 1 — and the campaign is created *not running*.
 * Starting is a separate deliberate action with its own confirmation.
 */
export function CampaignForm({
  locale,
  agents,
}: {
  locale: Locale;
  agents: CampaignAgentOption[];
}) {
  const t = translator(locale);
  const [open, setOpen] = useState(false);
  const [state, action] = useActionState<CampaignFormState, FormData>(createCampaignAction, {
    error: null,
    fieldErrors: {},
    created: false,
  });

  const translate = (key: string): string => {
    try {
      return t(key as Parameters<typeof t>[0]);
    } catch {
      return key;
    }
  };

  if (agents.length === 0) {
    return <p className="text-sm text-ink-secondary">{t("campaigns.noAgents")}</p>;
  }

  if (!open) {
    return (
      <div className="flex items-center justify-end gap-3">
        {state.created ? <FormSuccess message={t("campaigns.created")} /> : null}
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-surface-base transition-opacity hover:opacity-90"
        >
          + {t("campaigns.new")}
        </button>
      </div>
    );
  }

  return (
    <form action={action} className="rounded-xl border border-line-subtle bg-surface-raised p-4">
      <div className="mb-3 flex items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-ink-primary">{t("campaigns.formTitle")}</h2>
        <button
          type="button"
          onClick={() => setOpen(false)}
          className="text-xs text-ink-muted hover:text-ink-secondary"
        >
          ✕
        </button>
      </div>

      <FormError error={state.error} translate={translate} />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field
          label={t("campaigns.name")}
          htmlFor="campaign_name"
          error={state.fieldErrors.name ? translate(state.fieldErrors.name) : null}
        >
          <input
            id="campaign_name"
            name="name"
            required
            maxLength={200}
            autoFocus
            className={inputClass}
          />
        </Field>
        <Field
          label={t("campaigns.agent")}
          htmlFor="campaign_agent"
          error={state.fieldErrors.agent_id ? translate(state.fieldErrors.agent_id) : null}
        >
          <select id="campaign_agent" name="agent_id" className={inputClass} required>
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
              </option>
            ))}
          </select>
        </Field>
      </div>

      <div className="mt-4">
        <SubmitButton pendingLabel="…">{t("campaigns.create")}</SubmitButton>
      </div>
    </form>
  );
}
