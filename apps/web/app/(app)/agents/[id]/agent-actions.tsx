"use client";

import { useActionState, useState } from "react";

import {
  type AgentFormState,
  deleteAgentAction,
  publishAgentAction,
} from "@/app/actions/agents";
import { Field, FormError, FormSuccess, SubmitButton, inputClass } from "@/components/form-controls";
import { type Locale, translator } from "@/lib/dictionaries";

const INITIAL: AgentFormState = { error: null, fieldErrors: {} };

function useTranslate(locale: Locale) {
  const t = translator(locale);
  return (key: string): string => {
    try {
      return t(key as Parameters<typeof t>[0]);
    } catch {
      return key;
    }
  };
}

/**
 * Publish control.
 *
 * Publishing is a deliberate, separate action from editing, because calls run the **published**
 * version. The label and changelog are recorded on the immutable version, which is what makes the
 * version history useful when someone asks "what changed on Tuesday".
 */
export function PublishForm({
  agentId,
  locale,
  disabled,
}: {
  agentId: string;
  locale: Locale;
  disabled?: boolean;
}) {
  const t = translator(locale);
  const translate = useTranslate(locale);
  const [state, action] = useActionState<AgentFormState, FormData>(publishAgentAction, INITIAL);

  return (
    <form action={action} className="space-y-4">
      <input type="hidden" name="agent_id" value={agentId} />

      <FormError error={state.error} translate={translate} />
      {/* A successful publish returns the same state object, so a clean state with no error after
          a submission is the success signal. */}
      {!state.error && state !== INITIAL ? (
        <FormSuccess message={t("agents.published")} />
      ) : null}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label={t("agents.label")} htmlFor="label">
          <input id="label" name="label" maxLength={80} placeholder="v1" className={inputClass} />
        </Field>
        <Field label={t("agents.changelog")} htmlFor="changelog">
          <input
            id="changelog"
            name="changelog"
            maxLength={4000}
            placeholder={t("form.optional")}
            className={inputClass}
          />
        </Field>
      </div>

      <SubmitButton pendingLabel={t("agents.publishing")}>
        {disabled ? t("agents.publish") : t("agents.publish")}
      </SubmitButton>
    </form>
  );
}

/** Delete control, behind an explicit confirmation step. */
export function DeleteForm({ agentId, locale }: { agentId: string; locale: Locale }) {
  const t = translator(locale);
  const translate = useTranslate(locale);
  const [state, action] = useActionState<AgentFormState, FormData>(deleteAgentAction, INITIAL);
  const [confirming, setConfirming] = useState(false);

  if (!confirming) {
    return (
      <button
        type="button"
        onClick={() => setConfirming(true)}
        className="rounded-lg border border-danger/40 bg-danger-soft px-3 py-1.5 text-xs font-medium text-danger transition-colors hover:bg-danger/20"
      >
        {t("agents.delete")}
      </button>
    );
  }

  return (
    <form action={action} className="space-y-3">
      <input type="hidden" name="agent_id" value={agentId} />
      <FormError error={state.error} translate={translate} />
      <p className="text-xs text-ink-secondary">{t("agents.deleteConfirm")}</p>
      <div className="flex items-center gap-2">
        <SubmitButton variant="danger" pendingLabel={t("agents.delete")}>
          {t("agents.delete")}
        </SubmitButton>
        <button
          type="button"
          onClick={() => setConfirming(false)}
          className="rounded-lg border border-line-strong bg-surface-overlay px-3 py-2 text-sm text-ink-secondary hover:bg-surface-hover"
        >
          {t("action.cancel")}
        </button>
      </div>
    </form>
  );
}
