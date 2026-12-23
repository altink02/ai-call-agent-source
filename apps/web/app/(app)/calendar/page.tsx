import { HonestyBanner, PageHeader } from "@/components/ui";
import { CalendarManager } from "./calendar-manager";
import { load, requireSession } from "@/lib/context";
import type { AppointmentPublic, ContactPublic, Page } from "@/lib/types";

interface SlotsResponse {
  slots: string[];
  timezone: string;
  configured: boolean;
  detail: string;
}

/**
 * Calendar (V2 §3, §10): availability and owner scheduling.
 *
 * Slots come from the tenant's configured business hours (Settings → Business
 * & Timezone); when they are unconfigured the page says so instead of implying
 * opening hours exist. Owner booking/reschedule/cancel are explicit owner
 * intent through the SAME server implementation the agent's booking tool uses
 * (overlap checks, idempotency, timezone honesty) — customer claims still go
 * through the server-owned confirmation flow and are never bypassed here.
 */

export default async function CalendarPage() {
  const { api, t, locale } = await requireSession();

  const [appointments, contacts, slotsResult] = await Promise.all([
    load<Page<AppointmentPublic>>("/calendar/appointments", api),
    load<Page<ContactPublic>>("/contacts", api, { limit: 100 }),
    load<SlotsResponse>("/calendar/slots", api, { days: 14 }),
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

      {!slotsResult.ok || !slotsResult.data.configured ? (
        <HonestyBanner
          title={t("calendar.availabilityTitle")}
          reasons={[
            slotsResult.ok && slotsResult.data.detail
              ? slotsResult.data.detail
              : t("calendar.availabilityNote"),
          ]}
          tone="warn"
        />
      ) : null}

      <CalendarManager
        appointments={appointments.ok ? appointments.data.items : []}
        slots={slotsResult.ok ? slotsResult.data.slots : []}
        slotsConfigured={slotsResult.ok ? slotsResult.data.configured : false}
        slotsDetail={slotsResult.ok ? slotsResult.data.detail : slotsResult.message}
        timezone={slotsResult.ok ? slotsResult.data.timezone : "UTC"}
        contacts={contacts.ok ? contacts.data.items : []}
        locale={locale}
        contactNames={contactNames}
      />
    </div>
  );
}
