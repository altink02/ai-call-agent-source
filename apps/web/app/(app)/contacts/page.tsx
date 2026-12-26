import { ContactForm } from "@/components/contact-form";
import { ContactPermissionCell } from "@/components/contact-permission-cell";
import {
  Card,
  CardBody,
  CardHeader,
  DataTable,
  EmptyState,
  ErrorPanel,
  PageHeader,
  Pill,
} from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import { formatDateTime, formatInteger } from "@/lib/format";
import type {
  CallbackPublic,
  ContactPublic,
  DncPublic,
  Page,
  SupportTicketPublic,
} from "@/lib/types";

/**
 * Contacts and the do-not-call list.
 *
 * The DNC list is rendered on the same page as the contacts deliberately. A contact list without
 * the suppression list next to it invites the mistake the suppression list exists to prevent —
 * and compliance is enforced by the API, so an operator needs to see both to understand why a
 * campaign skipped someone.
 */
export default async function ContactsPage() {
  const { api, t, locale } = await requireSession();

  const [contacts, dnc, tickets, callbacks] = await Promise.all([
    load<Page<ContactPublic>>("/contacts", api, { limit: 50 }),
    load<Page<DncPublic>>("/contacts/dnc", api, { limit: 50 }),
    load<Page<SupportTicketPublic>>("/contacts/tickets/list", api, { limit: 50 }),
    load<Page<CallbackPublic>>("/contacts/callbacks/list", api, { limit: 50 }),
  ]);

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("contacts.title")}
        subtitle={t("contacts.subtitle")}
        action={
          contacts.ok ? (
            <Pill tone="neutral">
              {formatInteger(contacts.data.total, locale)} {t("label.total").toLowerCase()}
            </Pill>
          ) : undefined
        }
      />

      <ContactForm locale={locale} initiallyOpen={contacts.ok && contacts.data.total === 0} />

      {!contacts.ok ? (
        <ErrorPanel
          title={t("state.error")}
          message={contacts.message}
          status={contacts.status}
          code={contacts.code}
        />
      ) : (
        <Card>
          <CardBody className="px-0 py-0">
            <DataTable<ContactPublic>
              getKey={(row) => row.id}
              rows={contacts.data.items}
              empty={<EmptyState title={t("contacts.empty")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "name",
                  header: t("contacts.name"),
                  cell: (row) => (
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-ink-primary">
                        {row.first_name} {row.last_name}
                      </span>
                      {row.is_vip ? <Pill tone="info">{t("contacts.vip")}</Pill> : null}
                      {row.is_blocked ? (
                        <Pill tone="danger">{t("contacts.blocked")}</Pill>
                      ) : null}
                    </div>
                  ),
                },
                {
                  key: "company",
                  header: t("contacts.company"),
                  cell: (row) => <span className="text-xs">{row.company}</span>,
                },
                {
                  key: "phone",
                  header: t("contacts.phone"),
                  cell: (row) => (
                    <span className="font-mono text-xs text-ink-secondary">{row.phone}</span>
                  ),
                },
                {
                  key: "language",
                  header: t("label.language"),
                  cell: (row) => <Pill tone="accent">{row.language}</Pill>,
                },
                {
                  key: "calls",
                  header: t("contacts.calls"),
                  align: "right",
                  className: "tabular",
                  cell: (row) => formatInteger(row.call_count, locale),
                },
                {
                  key: "wa_permission",
                  header: t("contacts.perm.column"),
                  cell: (row) => (
                    <ContactPermissionCell
                      locale={locale}
                      contactId={row.id}
                      permission={row.wa_call_permission}
                    />
                  ),
                },
                {
                  key: "last",
                  header: t("contacts.lastContacted"),
                  align: "right",
                  cell: (row) => (
                    <span className="text-xs">{formatDateTime(row.last_contacted_at, locale)}</span>
                  ),
                },
                {
                  key: "created",
                  header: t("label.created"),
                  align: "right",
                  cell: (row) => (
                    <span className="text-xs">{formatDateTime(row.created_at, locale)}</span>
                  ),
                },
              ]}
            />
          </CardBody>
        </Card>
      )}

      <Card>
        <CardHeader
          title={t("contacts.dnc")}
          subtitle={t("contacts.dncSubtitle")}
          action={
            dnc.ok ? (
              <Pill tone={dnc.data.total > 0 ? "ok" : "neutral"}>
                {formatInteger(dnc.data.total, locale)}
              </Pill>
            ) : undefined
          }
        />
        <CardBody className="px-0 py-0">
          {!dnc.ok ? (
            <div className="p-5">
              <ErrorPanel
                title={t("state.error")}
                message={dnc.message}
                status={dnc.status}
                code={dnc.code}
              />
            </div>
          ) : (
            <DataTable<DncPublic>
              getKey={(row) => row.id}
              rows={dnc.data.items}
              empty={<EmptyState title={t("state.empty")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "phone",
                  header: t("contacts.phone"),
                  cell: (row) => (
                    <span className="font-mono text-xs text-ink-secondary">{row.phone}</span>
                  ),
                },
                {
                  key: "reason",
                  header: "Reason",
                  cell: (row) => <span className="text-xs">{row.reason}</span>,
                },
                {
                  key: "source",
                  header: "Source",
                  cell: (row) => <span className="text-xs">{row.source}</span>,
                },
                {
                  key: "created",
                  header: t("label.created"),
                  align: "right",
                  cell: (row) => (
                    <span className="text-xs">{formatDateTime(row.created_at, locale)}</span>
                  ),
                },
              ]}
            />
          )}
        </CardBody>
      </Card>

      {/*
        Phase 3.1 correctness: the records the assistant SPOKE about, rendered
        from the same rows the tools persisted — the owner searches one list for
        the reference they heard. Same page as contacts on purpose (the DNC
        precedent): the record, its status and the suppression list belong
        together where an operator already looks.
      */}
      <Card>
        <CardHeader
          title={t("records.tickets")}
          subtitle={t("records.subtitle")}
          action={
            tickets.ok ? (
              <Pill tone={tickets.data.total > 0 ? "ok" : "neutral"}>
                {formatInteger(tickets.data.total, locale)}
              </Pill>
            ) : undefined
          }
        />
        <CardBody className="px-0 py-0">
          {!tickets.ok ? (
            <div className="p-5">
              <ErrorPanel
                title={t("state.error")}
                message={tickets.message}
                status={tickets.status}
                code={tickets.code}
              />
            </div>
          ) : (
            <DataTable<SupportTicketPublic>
              getKey={(row) => row.id}
              rows={tickets.data.items}
              empty={<EmptyState title={t("records.emptyTickets")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "reference",
                  header: t("records.reference"),
                  cell: (row) => (
                    <span className="font-mono text-xs font-medium text-ink-primary">
                      {row.reference}
                    </span>
                  ),
                },
                {
                  key: "subject",
                  header: t("records.subject"),
                  cell: (row) => <span className="text-xs">{row.subject}</span>,
                },
                {
                  key: "status",
                  header: t("label.status"),
                  cell: (row) => <Pill tone="accent">{row.status}</Pill>,
                },
                {
                  key: "created",
                  header: t("label.created"),
                  align: "right",
                  cell: (row) => (
                    <span className="text-xs">{formatDateTime(row.created_at, locale)}</span>
                  ),
                },
              ]}
            />
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title={t("records.callbacks")}
          subtitle={t("records.subtitle")}
          action={
            callbacks.ok ? (
              <Pill tone={callbacks.data.total > 0 ? "ok" : "neutral"}>
                {formatInteger(callbacks.data.total, locale)}
              </Pill>
            ) : undefined
          }
        />
        <CardBody className="px-0 py-0">
          {!callbacks.ok ? (
            <div className="p-5">
              <ErrorPanel
                title={t("state.error")}
                message={callbacks.message}
                status={callbacks.status}
                code={callbacks.code}
              />
            </div>
          ) : (
            <DataTable<CallbackPublic>
              getKey={(row) => row.id}
              rows={callbacks.data.items}
              empty={<EmptyState title={t("records.emptyCallbacks")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "reference",
                  header: t("records.reference"),
                  cell: (row) => (
                    <span className="font-mono text-xs font-medium text-ink-primary">
                      {row.reference ?? "—"}
                    </span>
                  ),
                },
                {
                  key: "phone",
                  header: t("contacts.phone"),
                  cell: (row) => (
                    <span className="font-mono text-xs text-ink-secondary">{row.phone}</span>
                  ),
                },
                {
                  key: "reason",
                  header: t("records.reason"),
                  cell: (row) => <span className="text-xs">{row.reason ?? "—"}</span>,
                },
                {
                  key: "status",
                  header: t("label.status"),
                  cell: (row) => <Pill tone={row.status === "pending" ? "warn" : "accent"}>{row.status}</Pill>,
                },
                {
                  key: "created",
                  header: t("label.created"),
                  align: "right",
                  cell: (row) => (
                    <span className="text-xs">{formatDateTime(row.created_at, locale)}</span>
                  ),
                },
              ]}
            />
          )}
        </CardBody>
      </Card>
    </div>
  );
}
