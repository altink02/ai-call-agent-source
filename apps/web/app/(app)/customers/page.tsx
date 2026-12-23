import Link from "next/link";
import type { ReactNode } from "react";

import {
  Card,
  CardBody,
  EmptyState,
  ErrorPanel,
  PageHeader,
  Pill,
} from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import { formatDateTime } from "@/lib/format";
import type {
  CallbackPublic,
  ContactPublic,
  Page,
  SupportTicketPublic,
} from "@/lib/types";

/**
 * Customers (ARENA MASTER PROMPT V2 §3): the hub whose secondary views are
 * Contacts, Tickets, Callbacks and Campaigns.
 *
 * The full management pages keep their legacy URLs (`/contacts`, `/campaigns`)
 * and are linked from here — nothing moves or disappears. Tickets and
 * Callbacks get their dedicated views here, because they previously only
 * existed as sections buried inside the contacts page.
 *
 * Only the active view's data is loaded (server-rendered per `?view=`), so the
 * hub never pays four list round trips to show one table.
 */

type ViewKey = "contacts" | "tickets" | "callbacks" | "campaigns";

const VIEW_KEYS: ViewKey[] = ["contacts", "tickets", "callbacks", "campaigns"];

interface CampaignRow {
  id: string;
  name: string;
  status: string;
  total_contacts: number;
  completed_contacts: number;
  created_at: string;
}

function isView(value: unknown): value is ViewKey {
  return typeof value === "string" && (VIEW_KEYS as string[]).includes(value);
}

const STATUS_TONE: Record<string, "ok" | "warn" | "neutral" | "info" | "danger"> = {
  scheduled: "info",
  confirmed: "ok",
  completed: "neutral",
  cancelled: "danger",
  failed: "danger",
  paused: "warn",
  draft: "neutral",
  running: "info",
  pending: "info",
  open: "warn",
  in_progress: "info",
  resolved: "ok",
};

export default async function CustomersPage(props: PageProps<"/customers">) {
  const params = await props.searchParams;
  const view: ViewKey = isView(params.view) ? params.view : "contacts";
  const { api, t, locale } = await requireSession();

  const tabs = (
    <nav aria-label={t("customers.title")} className="flex flex-wrap gap-1 border-b border-line-subtle">
      {VIEW_KEYS.map((key) => (
        <Link
          key={key}
          href={`/customers?view=${key}`}
          aria-current={view === key ? "page" : undefined}
          className={
            view === key
              ? "-mb-px border-b-2 border-accent px-3.5 py-2 text-sm font-medium text-ink-primary"
              : "-mb-px border-b-2 border-transparent px-3.5 py-2 text-sm text-ink-secondary transition-colors hover:text-ink-primary"
          }
        >
          {t(`customers.tab.${key}` as `customers.tab.${ViewKey}`)}
        </Link>
      ))}
    </nav>
  );

  let body: ReactNode;

  if (view === "contacts") {
    const contacts = await load<Page<ContactPublic>>("/contacts", api, { limit: 25 });
    body = !contacts.ok ? (
      <ErrorPanel title={t("state.error")} message={contacts.message} status={contacts.status} code={contacts.code} />
    ) : contacts.data.items.length === 0 ? (
      <EmptyState title={t("customers.empty.contacts")} hint={t("state.emptyHint")} />
    ) : (
      <ul className="divide-y divide-line-subtle">
        {contacts.data.items.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
            <span className="text-sm text-ink-primary">
              {[row.first_name, row.last_name].filter(Boolean).join(" ") || row.phone}
            </span>
            <span className="flex items-center gap-3 text-xs text-ink-secondary">
              <span className="font-mono">{row.phone}</span>
              <Pill tone="neutral">{row.language}</Pill>
            </span>
          </li>
        ))}
      </ul>
    );
  } else if (view === "tickets") {
    const tickets = await load<Page<SupportTicketPublic>>("/contacts/tickets/list", api, { limit: 25 });
    body = !tickets.ok ? (
      <ErrorPanel title={t("state.error")} message={tickets.message} status={tickets.status} code={tickets.code} />
    ) : tickets.data.items.length === 0 ? (
      <EmptyState title={t("records.emptyTickets")} hint={t("state.emptyHint")} />
    ) : (
      <ul className="divide-y divide-line-subtle">
        {tickets.data.items.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
            <span className="min-w-0">
              <span className="mr-2 font-mono text-xs font-medium text-ink-primary">{row.reference}</span>
              <span className="text-sm text-ink-secondary">{row.subject}</span>
            </span>
            <Pill tone={STATUS_TONE[row.status] ?? "neutral"}>{row.status}</Pill>
          </li>
        ))}
      </ul>
    );
  } else if (view === "callbacks") {
    const callbacks = await load<Page<CallbackPublic>>("/contacts/callbacks/list", api, { limit: 25 });
    body = !callbacks.ok ? (
      <ErrorPanel title={t("state.error")} message={callbacks.message} status={callbacks.status} code={callbacks.code} />
    ) : callbacks.data.items.length === 0 ? (
      <EmptyState title={t("records.emptyCallbacks")} hint={t("state.emptyHint")} />
    ) : (
      <ul className="divide-y divide-line-subtle">
        {callbacks.data.items.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
            <span className="min-w-0">
              <span className="font-mono text-xs text-ink-primary">{row.phone}</span>
              {row.reason ? <span className="ml-2 text-sm text-ink-secondary">{row.reason}</span> : null}
            </span>
            <span className="flex items-center gap-3 text-xs text-ink-secondary">
              {row.scheduled_at ? <span>{formatDateTime(row.scheduled_at, locale)}</span> : null}
              <Pill tone={STATUS_TONE[row.status] ?? "neutral"}>{row.status}</Pill>
            </span>
          </li>
        ))}
      </ul>
    );
  } else {
    const campaigns = await load<Page<CampaignRow>>("/campaigns", api, { limit: 25 });
    body = !campaigns.ok ? (
      <ErrorPanel title={t("state.error")} message={campaigns.message} status={campaigns.status} code={campaigns.code} />
    ) : campaigns.data.items.length === 0 ? (
      <EmptyState title={t("customers.empty.campaigns")} hint={t("campaigns.emptyHint")} />
    ) : (
      <ul className="divide-y divide-line-subtle">
        {campaigns.data.items.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
            <span className="text-sm text-ink-primary">{row.name}</span>
            <span className="flex items-center gap-3 text-xs text-ink-secondary">
              <span>
                {row.completed_contacts}/{row.total_contacts}
              </span>
              <Pill tone={STATUS_TONE[row.status] ?? "neutral"}>{row.status}</Pill>
            </span>
          </li>
        ))}
      </ul>
    );
  }

  const fullPageHref = view === "contacts" ? "/contacts" : view === "campaigns" ? "/campaigns" : null;
  const fullPageLabel =
    view === "contacts"
      ? t("customers.openContacts")
      : view === "campaigns"
        ? t("customers.openCampaigns")
        : null;

  return (
    <div className="space-y-6">
      <PageHeader title={t("customers.title")} subtitle={t("customers.subtitle")} />

      <div className="space-y-4">
        {tabs}
        <p className="text-xs text-ink-secondary">{t(`customers.hint.${view}` as `customers.hint.${ViewKey}`)}</p>

        <Card>
          <CardBody className="px-0 py-0">{body}</CardBody>
        </Card>

        {fullPageHref && fullPageLabel ? (
          <Link
            href={fullPageHref}
            className="inline-block rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink-primary"
          >
            {fullPageLabel} →
          </Link>
        ) : null}
      </div>
    </div>
  );
}
