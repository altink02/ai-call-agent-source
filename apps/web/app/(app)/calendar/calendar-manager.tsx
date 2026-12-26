"use client";

import { useState, useTransition } from "react";

import {
  bookAppointmentAction,
  cancelAppointmentAction,
  rescheduleAppointmentAction,
} from "@/app/actions/calendar";
import { type Locale, translator } from "@/lib/dictionaries";
import { formatDateTime } from "@/lib/format";
import type { AppointmentPublic, ContactPublic } from "@/lib/types";

interface Props {
  appointments: AppointmentPublic[];
  slots: string[];
  slotsConfigured: boolean;
  slotsDetail: string;
  timezone: string;
  contacts: ContactPublic[];
  locale: Locale;
  contactNames: Map<string, string>;
}

const STATUS_TONE: Record<string, string> = {
  scheduled: "bg-info-soft text-info",
  confirmed: "bg-ok-soft text-ok",
  rescheduled: "bg-info-soft text-info",
  cancelled: "bg-danger-soft text-danger",
  completed: "bg-surface-overlay text-ink-muted",
  no_show: "bg-warn-soft text-warn",
};

/**
 * Owner scheduling surface (V2 §10): book from configured availability,
 * reschedule, cancel — all through the shared server implementation, so the
 * agent's booking tool and this panel agree on overlaps and idempotency.
 */
export function CalendarManager({
  appointments,
  slots,
  slotsConfigured,
  slotsDetail,
  timezone,
  contacts,
  locale,
  contactNames,
}: Props) {
  const t = translator(locale);
  const tr = (key: string): string => {
    try {
      return t(key as Parameters<typeof t>[0]);
    } catch {
      return key;
    }
  };

  const [pending, startTransition] = useTransition();
  const [message, setMessage] = useState<{ kind: "error" | "ok"; text: string } | null>(null);
  const [slot, setSlot] = useState("");
  const [manual, setManual] = useState("");
  const [duration, setDuration] = useState(30);
  const [service, setService] = useState("");
  const [notes, setNotes] = useState("");
  const [contactId, setContactId] = useState("");
  const [rescheduleId, setRescheduleId] = useState<string | null>(null);
  const [rescheduleAt, setRescheduleAt] = useState("");

  function book() {
    const start = slot || toLocalIso(manual);
    if (!start) {
      setMessage({ kind: "error", text: tr("calendar.pickTime") });
      return;
    }
    setMessage(null);
    startTransition(async () => {
      const out = await bookAppointmentAction({
        start_at: start,
        duration_minutes: duration,
        service: service.trim() || undefined,
        notes: notes.trim() || undefined,
        contact_id: contactId || undefined,
      });
      if (!out.ok) setMessage({ kind: "error", text: out.error ?? "Failed." });
      else {
        setMessage({ kind: "ok", text: tr("calendar.booked") });
        setSlot("");
        setManual("");
        setNotes("");
      }
    });
  }

  function cancel(id: string) {
    setMessage(null);
    startTransition(async () => {
      const out = await cancelAppointmentAction(id);
      if (!out.ok) setMessage({ kind: "error", text: out.error ?? "Failed." });
      else setMessage({ kind: "ok", text: tr("calendar.cancelled") });
    });
  }

  function reschedule() {
    if (!rescheduleId) return;
    const start = toLocalIso(rescheduleAt);
    if (!start) {
      setMessage({ kind: "error", text: tr("calendar.pickTime") });
      return;
    }
    setMessage(null);
    startTransition(async () => {
      const out = await rescheduleAppointmentAction(rescheduleId, start);
      if (!out.ok) setMessage({ kind: "error", text: out.error ?? "Failed." });
      else {
        setMessage({ kind: "ok", text: tr("calendar.rescheduled") });
        setRescheduleId(null);
        setRescheduleAt("");
      }
    });
  }

  const inputClass =
    "w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 text-sm text-ink-primary focus:outline-none focus:ring-2 focus:ring-accent";

  return (
    <div className="space-y-6">
      {/* ------------------------------------------------------------ booking */}
      <section className="rounded-lg border border-line-subtle bg-surface-raised p-4 space-y-3">
        <h2 className="text-base font-semibold text-ink-primary">{tr("calendar.bookTitle")}</h2>
        {!slotsConfigured ? (
          <p className="rounded-md border border-warn/40 bg-warn-soft p-3 text-sm text-warn">
            {slotsDetail || tr("calendar.noAvailability")}
          </p>
        ) : null}
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label className="text-xs text-ink-muted">
            {tr("calendar.slot")}
            <select
              value={slot}
              onChange={(e) => {
                setSlot(e.target.value);
                setManual("");
              }}
              className={`${inputClass} mt-1`}
            >
              <option value="">{tr("calendar.pickSlot")}</option>
              {slots.map((value) => (
                <option key={value} value={value}>
                  {formatDateTime(value, locale)} ({timezone})
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs text-ink-muted">
            {tr("calendar.manualTime")}
            <input
              type="datetime-local"
              value={manual}
              onChange={(e) => {
                setManual(e.target.value);
                setSlot("");
              }}
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-xs text-ink-muted">
            {tr("calendar.duration")}
            <input
              type="number"
              min={5}
              max={600}
              value={duration}
              onChange={(e) => setDuration(Number(e.target.value))}
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-xs text-ink-muted">
            {tr("calendar.service")}
            <input
              value={service}
              onChange={(e) => setService(e.target.value)}
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-xs text-ink-muted">
            {tr("contacts.name")}
            <select
              value={contactId}
              onChange={(e) => setContactId(e.target.value)}
              className={`${inputClass} mt-1`}
            >
              <option value="">—</option>
              {contacts.map((contact) => (
                <option key={contact.id} value={contact.id}>
                  {[contact.first_name, contact.last_name].filter(Boolean).join(" ") ||
                    contact.phone}
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs text-ink-muted">
            {tr("calendar.notes")}
            <input
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              className={`${inputClass} mt-1`}
            />
          </label>
        </div>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={book}
            disabled={pending}
            className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent/90 disabled:opacity-50"
          >
            {tr("calendar.book")}
          </button>
          <span className="text-xs text-ink-muted">{tr("calendar.bookHint")}</span>
        </div>
        {message ? (
          <p
            role="status"
            className={`text-sm ${message.kind === "ok" ? "text-ok" : "text-danger"}`}
          >
            {message.text}
          </p>
        ) : null}
      </section>

      {/* ------------------------------------------------------------ list */}
      <section className="rounded-lg border border-line-subtle bg-surface-raised overflow-hidden">
        {appointments.length === 0 ? (
          <p className="p-4 text-sm text-ink-muted">{tr("calendar.empty")}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="border-b border-line-subtle">
                  {[calendarWhen(tr), calendarService(tr), calendarContact(tr), calendarDuration(tr), calendarStatusCol(tr), ""].map(
                    (label, index) => (
                      <th
                        key={index}
                        className="px-4 py-2.5 text-left text-xs font-medium text-ink-secondary"
                      >
                        {label}
                      </th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {appointments.map((row) => (
                  <tr key={row.id} className="border-b border-line-subtle last:border-0">
                    <td className="px-4 py-2.5 text-xs text-ink-primary">
                      {formatDateTime(row.start_at, locale)}
                    </td>
                    <td className="px-4 py-2.5 text-xs text-ink-primary">{row.service ?? "—"}</td>
                    <td className="px-4 py-2.5 text-xs text-ink-secondary">
                      {row.contact_id ? (contactNames.get(row.contact_id) ?? "—") : "—"}
                    </td>
                    <td className="px-4 py-2.5 text-xs text-ink-secondary">
                      {row.duration_minutes} {tr("calendar.minutes")}
                    </td>
                    <td className="px-4 py-2.5">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                          STATUS_TONE[row.status] ?? "bg-surface-overlay text-ink-muted"
                        }`}
                      >
                        {row.status}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      <div className="flex justify-end gap-2">
                        {row.status !== "cancelled" && row.status !== "completed" ? (
                          <>
                            <button
                              type="button"
                              onClick={() => {
                                setRescheduleId(rescheduleId === row.id ? null : row.id);
                                setRescheduleAt("");
                              }}
                              className="text-xs font-medium text-accent hover:underline"
                            >
                              {tr("calendar.reschedule")}
                            </button>
                            <button
                              type="button"
                              onClick={() => cancel(row.id)}
                              disabled={pending}
                              className="text-xs font-medium text-danger hover:underline disabled:opacity-50"
                            >
                              {tr("calendar.cancel")}
                            </button>
                          </>
                        ) : (
                          <span className="text-xs text-ink-muted">—</span>
                        )}
                      </div>
                      {rescheduleId === row.id ? (
                        <div className="mt-2 flex justify-end gap-2">
                          <input
                            type="datetime-local"
                            value={rescheduleAt}
                            onChange={(e) => setRescheduleAt(e.target.value)}
                            className="rounded-md border border-line-strong bg-surface-raised px-2 py-1 text-xs"
                          />
                          <button
                            type="button"
                            onClick={reschedule}
                            disabled={pending}
                            className="rounded-md bg-accent px-2 py-1 text-xs font-semibold text-white disabled:opacity-50"
                          >
                            {tr("calendar.save")}
                          </button>
                        </div>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

/** datetime-local value -> ISO string with explicit offset (server refuses naive). */
function toLocalIso(value: string): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toISOString();
}

function calendarWhen(tr: (k: string) => string) {
  return tr("calendar.when");
}
function calendarService(tr: (k: string) => string) {
  return tr("calendar.service");
}
function calendarContact(tr: (k: string) => string) {
  return tr("contacts.name");
}
function calendarDuration(tr: (k: string) => string) {
  return tr("calendar.duration");
}
function calendarStatusCol(tr: (k: string) => string) {
  return tr("label.status");
}
