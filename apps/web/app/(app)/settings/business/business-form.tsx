"use client";

import { useState, useTransition } from "react";

import { patchBusinessAction, type SettingsActionState } from "@/app/actions/settings";
import type { BusinessSettings } from "@/lib/types";

const INITIAL: SettingsActionState = { error: null, ok: false };

/** A short, honest list — the IANA zones this deployment is expected to use. */
const TIMEZONES = [
  "Europe/Belgrade",
  "Europe/Berlin",
  "Europe/Vienna",
  "Europe/Zurich",
  "Europe/London",
  "America/New_York",
  "Asia/Dubai",
];

export function BusinessForm({ initial }: { initial: BusinessSettings }) {
  const [name, setName] = useState(initial.name);
  const [timezone, setTimezone] = useState(initial.timezone);
  const [locale, setLocale] = useState(initial.default_locale);
  const [state, startSave] = useTransition();
  const [message, setMessage] = useState<SettingsActionState>(INITIAL);

  function onSave() {
    setMessage(INITIAL);
    startSave(async () => {
      const out = await patchBusinessAction(INITIAL, {
        name: name.trim() || undefined,
        timezone,
        default_locale: locale,
      });
      setMessage(out);
    });
  }

  const known = TIMEZONES.includes(timezone);

  return (
    <div className="space-y-4">
      <div className="grid gap-3 md:grid-cols-3">
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-ink-muted">
            Organisation name
          </label>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 text-sm text-ink-primary focus:outline-none focus:ring-2 focus:ring-accent"
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-ink-muted">
            Timezone
          </label>
          <input
            list="tz-options"
            value={timezone}
            onChange={(e) => setTimezone(e.target.value)}
            placeholder="Europe/Belgrade"
            className="w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 text-sm text-ink-primary focus:outline-none focus:ring-2 focus:ring-accent"
          />
          <datalist id="tz-options">
            {TIMEZONES.map((tz) => (
              <option key={tz} value={tz} />
            ))}
          </datalist>
          {!known ? (
            <p className="mt-1 text-xs text-ink-muted">
              Custom IANA zone — the server validates it on save.
            </p>
          ) : null}
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-ink-muted">
            Default language
          </label>
          <select
            value={locale}
            onChange={(e) => setLocale(e.target.value)}
            className="w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 text-sm text-ink-primary focus:outline-none focus:ring-2 focus:ring-accent"
          >
            <option value="en">English (US)</option>
            <option value="de">German</option>
            <option value="sq">Albanian</option>
          </select>
        </div>
      </div>

      {message.error ? <p className="text-sm text-danger">{message.error}</p> : null}
      {message.ok ? (
        <p className="text-sm text-ok" role="status">
          Business settings saved.
        </p>
      ) : null}

      <button
        type="button"
        onClick={onSave}
        disabled={state}
        className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent/90 disabled:opacity-50"
      >
        {state ? "Saving…" : "Save business settings"}
      </button>
    </div>
  );
}
