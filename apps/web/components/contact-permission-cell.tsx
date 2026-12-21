"use client";

import { useActionState } from "react";

import {
  type PermissionRequestState,
  requestCallPermissionAction,
} from "@/app/actions/contacts";
import { Pill } from "@/components/ui";
import { type Locale, translator } from "@/lib/dictionaries";
import type { WaCallPermissionSnapshot } from "@/lib/types";

/**
 * One contact's WhatsApp call-permission state plus the request action.
 *
 * The pill is the dispatch gate made visible: campaigns and manual dialling
 * refuse without a valid grant, so the operator needs to see *why* here. The
 * request button enforces Meta's throttle server-side and shows the API's
 * message verbatim (including refusals like "already sent in the last 24h").
 */
export function ContactPermissionCell({
  locale,
  contactId,
  permission,
}: {
  locale: Locale;
  contactId: string;
  permission: WaCallPermissionSnapshot | null;
}) {
  const t = translator(locale);
  const [state, action, pending] = useActionState<PermissionRequestState, FormData>(
    requestCallPermissionAction,
    { error: null, message: null },
  );

  const translate = (key: string): string => {
    try {
      return t(key as Parameters<typeof t>[0]);
    } catch {
      return key;
    }
  };

  const effective = !permission
    ? "none"
    : permission.valid
      ? "granted"
      : permission.status === "granted"
        ? "expired"
        : permission.status;

  const tone =
    effective === "granted"
      ? "ok"
      : effective === "pending"
        ? "warn"
        : effective === "expired" || effective === "revoked"
          ? "danger"
          : "neutral";

  const canRequest =
    effective === "none" || effective === "expired" || effective === "rejected";

  return (
    <div className="flex flex-col items-start gap-1">
      <Pill tone={tone}>{translate(`contacts.perm.${effective}`)}</Pill>
      {canRequest ? (
        <form action={action}>
          <input type="hidden" name="contact_id" value={contactId} />
          <button
            type="submit"
            disabled={pending}
            className="text-[11px] font-medium text-accent hover:underline disabled:opacity-50"
          >
            {pending ? "…" : t("contacts.perm.request")}
          </button>
        </form>
      ) : null}
      {state.error ? (
        <span role="alert" className="max-w-40 text-[10px] leading-tight text-danger">
          {translate(state.error)}
        </span>
      ) : null}
      {state.message ? (
        <span role="status" className="max-w-40 text-[10px] leading-tight text-ink-muted">
          {state.message}
        </span>
      ) : null}
    </div>
  );
}
