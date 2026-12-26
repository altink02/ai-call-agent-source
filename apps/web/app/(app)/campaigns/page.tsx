import { CampaignActions } from "@/components/campaign-actions";
import { CampaignForm } from "@/components/campaign-form";
import {
  Card,
  CardBody,
  DataTable,
  EmptyState,
  ErrorPanel,
  HonestyBanner,
  PageHeader,
  Pill,
} from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import { formatDateTime, formatInteger } from "@/lib/format";
import type { CapabilitiesResponse, Page } from "@/lib/types";

/**
 * Campaigns: create, inspect and control outbound campaigns.
 *
 * Each row shows the numbers an operator actually asks about — selected,
 * completed, failed — and the controls that dispatch or stop work. Starting
 * requires a confirmation and a server round trip; there is no local-only
 * toggle that could pretend a campaign stopped.
 */
interface CampaignRow {
  id: string;
  agent_id: string;
  name: string;
  description: string;
  status: string;
  calling_window: { start?: string; end?: string }[];
  allowed_weekdays: number[];
  total_contacts: number;
  completed_contacts: number;
  failed_contacts: number;
  max_concurrency: number;
  created_at: string;
}

interface AgentOption {
  id: string;
  name: string;
  status?: string;
}

const STATUS_TONE: Record<string, "ok" | "warn" | "danger" | "neutral" | "accent"> = {
  running: "ok",
  paused: "warn",
  draft: "neutral",
  scheduled: "accent",
  completed: "neutral",
  cancelled: "danger",
};

export default async function CampaignsPage() {
  const { api, t, locale } = await requireSession();

  const [campaigns, agents, capabilities] = await Promise.all([
    load<Page<CampaignRow>>("/campaigns", api, { limit: 50 }),
    load<Page<AgentOption>>("/agents", api, { limit: 100 }),
    load<CapabilitiesResponse>("/system/capabilities", api),
  ]);

  // Transport honesty: a campaign that cannot dial must say so *here*, with
  // Meta's exact missing prerequisite, not silently queue forever.
  const whatsapp = capabilities.ok ? capabilities.data.channels?.whatsapp : undefined;
  const transportNotReady = capabilities.ok && whatsapp && !whatsapp.ready;

  // Published agents first: a campaign against an unpublished agent cannot run.
  const agentOptions = agents.ok
    ? [...agents.data.items].sort((a, b) =>
        a.status === b.status ? 0 : a.status === "published" ? -1 : 1,
      )
    : [];

  const windowLabel = (row: CampaignRow): string => {
    const first = row.calling_window?.[0];
    if (!first?.start || !first?.end) return "—";
    return `${first.start}–${first.end}`;
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("campaigns.title")}
        subtitle={t("campaigns.subtitle")}
        action={
          campaigns.ok ? (
            <Pill tone="neutral">
              {formatInteger(campaigns.data.total, locale)} {t("label.total").toLowerCase()}
            </Pill>
          ) : undefined
        }
      />

      {transportNotReady ? (
        <HonestyBanner
          title={t("campaigns.transportBlocked")}
          reasons={[whatsapp?.detail ?? ""]}
          tone="warn"
        />
      ) : null}

      <CampaignForm locale={locale} agents={agentOptions} />

      {!campaigns.ok ? (
        <ErrorPanel
          title={t("state.error")}
          message={campaigns.message}
          status={campaigns.status}
          code={campaigns.code}
        />
      ) : (
        <Card>
          <CardBody className="px-0 py-0">
            <DataTable<CampaignRow>
              getKey={(row) => row.id}
              rows={campaigns.data.items}
              empty={
                <EmptyState
                  title={t("campaigns.empty")}
                  hint={t("campaigns.emptyHint")}
                />
              }
              columns={[
                {
                  key: "name",
                  header: t("campaigns.name"),
                  cell: (row) => (
                    <div>
                      <span className="font-medium text-ink-primary">{row.name}</span>
                      {row.description ? (
                        <p className="mt-0.5 max-w-md truncate text-xs text-ink-muted">
                          {row.description}
                        </p>
                      ) : null}
                    </div>
                  ),
                },
                {
                  key: "status",
                  header: t("campaigns.status"),
                  cell: (row) => (
                    <Pill tone={STATUS_TONE[row.status] ?? "neutral"}>{row.status}</Pill>
                  ),
                },
                {
                  key: "progress",
                  header: t("campaigns.progress"),
                  cell: (row) => (
                    <span className="tabular text-xs text-ink-secondary">
                      {formatInteger(row.completed_contacts, locale)} /{" "}
                      {formatInteger(row.total_contacts, locale)} ·{" "}
                      {formatInteger(row.failed_contacts, locale)} ✗
                    </span>
                  ),
                },
                {
                  key: "window",
                  header: t("campaigns.window"),
                  cell: (row) => (
                    <span className="tabular text-xs text-ink-secondary">
                      {windowLabel(row)}
                    </span>
                  ),
                },
                {
                  key: "created",
                  header: t("label.created"),
                  cell: (row) => (
                    <span className="text-xs text-ink-muted">
                      {formatDateTime(row.created_at, locale)}
                    </span>
                  ),
                },
                {
                  key: "actions",
                  header: t("campaigns.actions"),
                  cell: (row) => (
                    <CampaignActions locale={locale} campaignId={row.id} status={row.status} />
                  ),
                },
              ]}
            />
          </CardBody>
        </Card>
      )}
    </div>
  );
}
