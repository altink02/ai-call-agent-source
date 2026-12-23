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

const WEEK_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"] as const;
const WEEK_LABELS: Record<(typeof WEEK_KEYS)[number], string> = {
  mon: "Monday",
  tue: "Tuesday",
  wed: "Wednesday",
  thu: "Thursday",
  fri: "Friday",
  sat: "Saturday",
  sun: "Sunday",
};

type Hours = Record<string, { open: string; close: string } | null>;

export function BusinessForm({ initial }: { initial: BusinessSettings }) {
  const [name, setName] = useState(initial.name);
  const [timezone, setTimezone] = useState(initial.timezone);
  const [locale, setLocale] = useState(initial.default_locale);
  const [hours, setHours] = useState<Hours>(() => {
    const source = initial.business_hours ?? {};
    const seeded: Hours = {};
    for (const key of WEEK_KEYS) seeded[key] = source[key] ?? null;
    return seeded;
  });
  const [holidays, setHolidays] = useState((initial.holidays ?? []).join("\n"));
  const [state, startSave] = useTransition();
  const [message, setMessage] = useState<SettingsActionState>(INITIAL);

  function onSave() {
    setMessage(INITIAL);
    startSave(async () => {
      const cleanedHours: Hours = {};
      for (const key of WEEK_KEYS) {
        cleanedHours[key] = hours[key] ?? null;
      }
      const holidayList = holidays
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean);
      const out = await patchBusinessAction(INITIAL, {
        name: name.trim() || undefined,
        timezone,
        default_locale: locale,
        business_hours: cleanedHours,
        holidays: holidayList,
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

      <div className="space-y-2">
        <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
          Business hours (drive calendar availability — empty day = closed)
        </p>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          {WEEK_KEYS.map((key) => (
            <div
              key={key}
              className="flex items-center gap-2 rounded-md border border-line-subtle bg-surface-overlay px-2 py-1.5"
            >
              <label className="flex w-full items-center gap-1 text-xs text-ink-secondary">
                <input
                  type="checkbox"
                  checked={hours[key] !== null}
                  onChange={(e) =>
                    setHours({
                      ...hours,
                      [key]: e.target.checked ? { open: "09:00", close: "17:00" } : null,
                    })
                  }
                  className="size-3.5 accent-accent"
                />
                <span className="w-8">{WEEK_LABELS[key].slice(0, 3)}</span>
                <input
                  type="time"
                  value={hours[key]?.open ?? ""}
                  disabled={hours[key] === null}
                  onChange={(e) =>
                    setHours({
                      ...hours,
                      [key]: { open: e.target.value, close: hours[key]?.close ?? "17:00" },
                    })
                  }
                  className="w-20 rounded border border-line-strong bg-surface-raised px-1 py-0.5 text-xs disabled:opacity-40"
                />
                <span aria-hidden="true">–</span>
                <input
                  type="time"
                  value={hours[key]?.close ?? ""}
                  disabled={hours[key] === null}
                  onChange={(e) =>
                    setHours({
                      ...hours,
                      [key]: { open: hours[key]?.open ?? "09:00", close: e.target.value },
                    })
                  }
                  className="w-20 rounded border border-line-strong bg-surface-raised px-1 py-0.5 text-xs disabled:opacity-40"
                />
              </label>
            </div>
          ))}
        </div>
        <label className="block text-xs text-ink-muted">
          Holidays (ISO dates, one per line)
          <textarea
            value={holidays}
            onChange={(e) => setHolidays(e.target.value)}
            rows={2}
            placeholder="2026-12-25"
            className="mt-1 w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 font-mono text-sm text-ink-primary focus:outline-none focus:ring-2 focus:ring-accent"
          />
        </label>
        <p className="text-xs text-ink-muted">
          Slots are generated from these hours in the tenant timezone; booked times never
          appear again until cancelled or moved.
        </p>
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
