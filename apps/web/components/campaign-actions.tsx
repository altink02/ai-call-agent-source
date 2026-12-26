"use client";

import { useActionState } from "react";

import {
  type CampaignActionState,
  campaignIntentAction,
} from "@/app/actions/campaigns";
import { FormError } from "@/components/form-controls";
import { type Locale, translator } from "@/lib/dictionaries";

/**
 * Start / Pause / Cancel for one campaign.
 *
 * One form, three submit buttons carrying `name="intent"` — FormData reports
 * which button was pressed, so a single server action handles all three. Each
 * button confirms in the browser first: these actions dispatch or stop real
 * outbound work, and a stray click must not do either silently. The API's
 * response (including preflight refusals) is shown verbatim underneath.
 */
export function CampaignActions({
  locale,
  campaignId,
  status,
}: {
  locale: Locale;
  campaignId: string;
  status: string;
}) {
  const t = translator(locale);
  const [state, action] = useActionState<CampaignActionState, FormData>(
    campaignIntentAction,
    { error: null, message: null },
  );

  const terminal = status === "completed" || status === "cancelled";
  const running = status === "running";
  const startable = !terminal && !running;

  const translate = (key: string): string => {
    try {
      return t(key as Parameters<typeof t>[0]);
    } catch {
      return key;
    }
  };

  const confirmFor = (intent: string): string | undefined => {
    if (intent === "start") return t("campaigns.confirmStart");
    if (intent === "pause") return t("campaigns.confirmPause");
    if (intent === "cancel") return t("campaigns.confirmCancel");
    return undefined;
  };

  const buttonClass =
    "rounded-md border border-line-strong bg-surface-overlay px-2.5 py-1 text-[11px] font-medium text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink-primary disabled:opacity-40";

  return (
    <div className="space-y-2">
      <form
        action={action}
        className="flex flex-wrap items-center gap-2"
        aria-label={t("campaigns.actions")}
      >
        <input type="hidden" name="campaign_id" value={campaignId} />
        {startable ? (
          <button
            type="submit"
            name="intent"
            value="start"
            className={buttonClass}
            onClick={(event) => {
              const message = confirmFor("start");
              if (message && !window.confirm(message)) event.preventDefault();
            }}
          >
            {t("campaigns.start")}
          </button>
        ) : null}
        {running ? (
          <button
            type="submit"
            name="intent"
            value="pause"
            className={buttonClass}
            onClick={(event) => {
              const message = confirmFor("pause");
              if (message && !window.confirm(message)) event.preventDefault();
            }}
          >
            {t("campaigns.pause")}
          </button>
        ) : null}
        {!terminal ? (
          <button
            type="submit"
            name="intent"
            value="cancel"
            className={`${buttonClass} border-danger/40 text-danger hover:bg-danger-soft`}
            onClick={(event) => {
              const message = confirmFor("cancel");
              if (message && !window.confirm(message)) event.preventDefault();
            }}
          >
            {t("campaigns.cancel")}
          </button>
        ) : null}
      </form>
      <FormError error={state.error} translate={translate} />
      {state.message ? (
        <p role="status" className="text-[11px] text-ok">
          {state.message}
        </p>
      ) : null}
    </div>
  );
}
