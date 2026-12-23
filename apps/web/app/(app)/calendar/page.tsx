import {
  Card,
  CardBody,
  EmptyState,
  ErrorPanel,
  HonestyBanner,
  PageHeader,
  Pill,
} from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import { formatDateTime } from "@/lib/format";
import type { AppointmentPublic, ContactPublic, Page } from "@/lib/types";

/**
 * Calendar (ARENA MASTER PROMPT V2 §3, §10): availability and appointments.
 *
 * The appointment list is real data from the agent's booking tool. Availability
 * configuration (services, weekly hours, holidays) does not exist yet, and this
 * page says so instead of implying that opening hours are bookable slots.
 * Bookings are never created here — they go through the agent's confirmed
 * conversation flow, so this view cannot bypass the server-owned confirmation.
 */

const STATUS_TONE: Record<string, "ok" | "warn" | "neutral" | "info" | "danger"> = {
  scheduled: "info",
  confirmed: "ok",
  rescheduled: "info",
  cancelled: "danger",
  completed: "neutral",
  no_show: "warn",
};

export default async function CalendarPage() {
  const { api, t, locale } = await requireSession();

  const [appointments, contacts] = await Promise.all([
    load<Page<AppointmentPublic>>("/calendar/appointments", api),
    load<Page<ContactPublic>>("/contacts", api, { limit: 100 }),
  ]);

  const contactNames = new Map<string, string>();
  if (contacts.ok) {
    for (const row of contacts.data.items) {
      contactNames.set(row.id, [row.first_name, row.last_name].filter(Boolean).join(" ") || row.phone);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader title={t("calendar.title")} subtitle={t("calendar.subtitle")} />

      <HonestyBanner
        title={t("calendar.availabilityTitle")}
        reasons={[t("calendar.availabilityNote")]}
        tone="warn"
      />

      <Card>
        <CardBody className="px-0 py-0">
          {!appointments.ok ? (
            <div className="p-4">
              <ErrorPanel
                title={t("state.error")}
                message={appointments.message}
                status={appointments.status}
                code={appointments.code}
              />
            </div>
          ) : appointments.data.items.length === 0 ? (
            <div className="p-4">
              <EmptyState title={t("calendar.empty")} hint={t("calendar.emptyHint")} />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-sm">
                <thead>
                  <tr className="border-b border-line-subtle">
                    <th className="px-4 py-2.5 text-left text-xs font-medium text-ink-secondary">
                      {t("calendar.when")}
                    </th>
                    <th className="px-4 py-2.5 text-left text-xs font-medium text-ink-secondary">
                      {t("calendar.service")}
                    </th>
                    <th className="px-4 py-2.5 text-left text-xs font-medium text-ink-secondary">
                      {t("contacts.name")}
                    </th>
                    <th className="px-4 py-2.5 text-left text-xs font-medium text-ink-secondary">
                      {t("calendar.duration")}
                    </th>
                    <th className="px-4 py-2.5 text-left text-xs font-medium text-ink-secondary">
                      {t("label.status")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {appointments.data.items.map((row) => (
                    <tr key={row.id} className="border-b border-line-subtle last:border-0">
                      <td className="px-4 py-2.5 text-xs text-ink-primary">
                        {formatDateTime(row.start_at, locale)}
                      </td>
                      <td className="px-4 py-2.5 text-xs text-ink-primary">
                        {row.service ?? "—"}
                      </td>
                      <td className="px-4 py-2.5 text-xs text-ink-secondary">
                        {row.contact_id
                          ? (contactNames.get(row.contact_id) ?? "—")
                          : "—"}
                      </td>
                      <td className="px-4 py-2.5 text-xs text-ink-secondary">
                        {row.duration_minutes} {t("calendar.minutes")}
                      </td>
                      <td className="px-4 py-2.5">
                        <Pill tone={STATUS_TONE[row.status] ?? "neutral"}>{row.status}</Pill>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardBody>
      </Card>
    </div>
  );
}
