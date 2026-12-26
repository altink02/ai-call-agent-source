import Link from "next/link";

import {
  Card,
  CardBody,
  CardHeader,
  DataTable,
  EmptyState,
  ErrorPanel,
  Grid,
  HonestyBanner,
  LinkButton,
  PageHeader,
  Pill,
  StatCard,
} from "@/components/ui";
import { apiBaseUrl } from "@/lib/api";
import { load, requireSession } from "@/lib/context";
import {
  EMPTY,
  formatBytes,
  formatDateTime,
  formatInteger,
  formatNumber,
  humanise,
} from "@/lib/format";
import type { AuditLogPublic, HardwareResponse, Page, TenantPublic } from "@/lib/types";

interface MemberRow {
  id?: string;
  user_id?: string;
  email?: string;
  full_name?: string;
  role?: string;
  is_active?: boolean;
  is_default?: boolean;
  last_login_at?: string | null;
}

interface FeatureFlag {
  key?: string;
  name?: string;
  enabled?: boolean;
  description?: string;
  [k: string]: unknown;
}

/**
 * System: runtime state, organisation settings, members and the audit trail.
 *
 * The audit log is shown last and in full because it is the record that answers "who changed this
 * and when" — the question an operator asks after something has gone wrong, not before.
 */
export default async function SystemPage() {
  const { api, t, locale, me } = await requireSession();

  const [hardware, tenant, audit, members, flags] = await Promise.all([
    load<HardwareResponse>("/system/hardware", api),
    load<TenantPublic>("/system/tenant", api),
    load<Page<AuditLogPublic>>("/system/audit", api, { limit: 40 }),
    load<Page<MemberRow>>("/system/users", api, { limit: 50 }),
    load<FeatureFlag[]>("/system/feature-flags", api),
  ]);

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("system.title")}
        subtitle={t("system.subtitle")}
        action={
          <div className="flex flex-wrap items-center gap-2">
            <LinkButton href="/system/backups">{t("backups.openLabel")}</LinkButton>
            <Link
              href="/system/evidence"
              className="rounded-md border border-line-strong px-3 py-1.5 text-sm text-ink-secondary hover:bg-surface-overlay"
            >
              {t("evidence.open")}
            </Link>
          </div>
        }
      />

      <Card>
        <CardHeader
          title={t("system.apiBase")}
          action={<Pill tone="accent">{apiBaseUrl}</Pill>}
        />
        <CardBody>
          <Grid columns={4}>
            <StatCard
              label={t("label.status")}
              value={me ? t("label.healthy") : t("state.error")}
              tone={me ? "ok" : "danger"}
            />
            <StatCard
              label={t("system.roles")}
              value={me?.role ? humanise(me.role) : EMPTY}
            />
            <StatCard
              label={t("label.permission")}
              value={formatInteger(me?.permissions.length ?? 0, locale)}
            />
            <StatCard
              label={t("system.users")}
              value={members.ok ? formatInteger(members.data.total, locale) : EMPTY}
            />
          </Grid>
        </CardBody>
      </Card>

      {hardware.ok && hardware.data.warnings.length > 0 ? (
        <HonestyBanner title={t("system.warnings")} reasons={hardware.data.warnings} tone="warn" />
      ) : null}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title={t("system.hardware")} />
          <CardBody>
            {!hardware.ok ? (
              <ErrorPanel
                title={t("state.error")}
                message={hardware.message}
                status={hardware.status}
                code={hardware.code}
              />
            ) : (
              <dl className="text-sm">
                <Row label={t("label.profile")}>
                  <Pill tone="accent">{hardware.data.profile}</Pill>
                </Row>
                <Row label="OS">
                  {hardware.data.os_name} {hardware.data.os_version} ({hardware.data.arch})
                </Row>
                <Row label={t("overview.cpu")}>{hardware.data.cpu_name || EMPTY}</Row>
                <Row label={t("overview.cores")}>
                  <span className="tabular">
                    {formatInteger(hardware.data.cpu_cores, locale)}
                  </span>
                  {!hardware.data.cpu_cores_exact ? (
                    <Pill tone="warn" title={t("honesty.inexactCores")}>
                      ~
                    </Pill>
                  ) : null}
                </Row>
                <Row label={t("overview.threads")}>
                  <span className="tabular">
                    {formatInteger(hardware.data.cpu_threads, locale)}
                  </span>
                </Row>
                <Row label={t("overview.ram")}>
                  <span className="tabular">
                    {formatNumber(hardware.data.ram_available_gb, locale, {
                      maximumFractionDigits: 1,
                    })}{" "}
                    / {formatNumber(hardware.data.ram_total_gb, locale, { maximumFractionDigits: 1 })}{" "}
                    GB
                  </span>
                </Row>
                <Row label={t("overview.disk")}>
                  <span className="tabular">
                    {formatBytes(hardware.data.disk_free_gb * 1024 ** 3, locale)} /{" "}
                    {formatBytes(hardware.data.disk_total_gb * 1024 ** 3, locale)}
                  </span>
                </Row>
                <Row label={t("overview.concurrent")}>
                  <span className="tabular">
                    {formatInteger(hardware.data.recommended_concurrent_calls, locale)}
                  </span>
                </Row>
              </dl>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title={t("system.tenant")} />
          <CardBody>
            {!tenant.ok ? (
              <ErrorPanel
                title={t("state.error")}
                message={tenant.message}
                status={tenant.status}
                code={tenant.code}
              />
            ) : (
              <dl className="text-sm">
                <Row label={t("contacts.name")}>{tenant.data.name}</Row>
                <Row label="Slug">
                  <span className="font-mono text-xs">{tenant.data.slug}</span>
                </Row>
                <Row label={t("label.status")}>
                  <Pill tone={tenant.data.status === "active" ? "ok" : "warn"}>
                    {humanise(tenant.data.status)}
                  </Pill>
                </Row>
                <Row label={t("setup.country")}>{tenant.data.country_code}</Row>
                <Row label="Timezone">{tenant.data.timezone}</Row>
                <Row label={t("label.language")}>{tenant.data.default_locale}</Row>
                <Row label="Recording">
                  <Pill tone={tenant.data.recording_enabled ? "ok" : "neutral"}>
                    {tenant.data.recording_enabled ? t("label.yes") : t("label.no")}
                  </Pill>
                </Row>
                <Row label="Disclosure">
                  <Pill tone={tenant.data.disclosure_required ? "ok" : "danger"}>
                    {tenant.data.disclosure_required ? t("label.yes") : t("label.no")}
                  </Pill>
                </Row>
                <Row label="Max agents">
                  <span className="tabular">{formatInteger(tenant.data.max_agents, locale)}</span>
                </Row>
                <Row label="Max concurrent">
                  <span className="tabular">
                    {formatInteger(tenant.data.max_concurrent_calls, locale)}
                  </span>
                </Row>
                <Row label="Monthly minutes">
                  <span className="tabular">
                    {formatInteger(tenant.data.monthly_minutes_quota, locale)}
                  </span>
                </Row>
                <Row label={t("label.created")}>
                  {formatDateTime(tenant.data.created_at, locale)}
                </Row>
              </dl>
            )}
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardHeader
          title={t("system.featureFlags")}
          action={
            flags.ok ? <Pill tone="neutral">{formatInteger(flags.data.length, locale)}</Pill> : undefined
          }
        />
        <CardBody>
          {!flags.ok ? (
            <ErrorPanel
              title={t("state.error")}
              message={flags.message}
              status={flags.status}
              code={flags.code}
            />
          ) : flags.data.length === 0 ? (
            <EmptyState title={t("state.empty")} hint={t("state.emptyHint")} />
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {flags.data.map((flag, index) => {
                const key = String(flag.key ?? flag.name ?? index);
                return (
                  <Pill
                    key={key}
                    tone={flag.enabled ? "ok" : "neutral"}
                    title={flag.description}
                  >
                    {humanise(key)}
                  </Pill>
                );
              })}
            </div>
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title={t("system.users")}
          action={
            members.ok ? (
              <Pill tone="neutral">{formatInteger(members.data.total, locale)}</Pill>
            ) : undefined
          }
        />
        <CardBody className="px-0 py-0">
          {!members.ok ? (
            <div className="p-5">
              <ErrorPanel
                title={t("state.error")}
                message={members.message}
                status={members.status}
                code={members.code}
              />
            </div>
          ) : (
            <DataTable<MemberRow>
              getKey={(row) => String(row.id ?? row.user_id ?? row.email ?? "member")}
              rows={members.data.items}
              empty={<EmptyState title={t("state.empty")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "name",
                  header: t("setup.fullName"),
                  cell: (row) => (
                    <span className="font-medium text-ink-primary">
                      {row.full_name ?? EMPTY}
                    </span>
                  ),
                },
                {
                  key: "email",
                  header: t("login.email"),
                  cell: (row) => (
                    <span className="font-mono text-xs text-ink-secondary">{row.email}</span>
                  ),
                },
                {
                  key: "role",
                  header: t("system.roles"),
                  cell: (row) =>
                    row.role ? <Pill tone="accent">{humanise(row.role)}</Pill> : null,
                },
                {
                  key: "active",
                  header: t("label.status"),
                  cell: (row) => (
                    <Pill tone={row.is_active === false ? "danger" : "ok"}>
                      {row.is_active === false ? t("label.no") : t("label.yes")}
                    </Pill>
                  ),
                },
                {
                  key: "last_login",
                  header: "Last login",
                  align: "right",
                  cell: (row) => (
                    <span className="text-xs">{formatDateTime(row.last_login_at, locale)}</span>
                  ),
                },
              ]}
            />
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title={t("system.audit")}
          action={
            audit.ok ? (
              <Pill tone="neutral">{formatInteger(audit.data.total, locale)}</Pill>
            ) : undefined
          }
        />
        <CardBody className="px-0 py-0">
          {!audit.ok ? (
            <div className="p-5">
              <ErrorPanel
                title={t("state.error")}
                message={audit.message}
                status={audit.status}
                code={audit.code}
              />
            </div>
          ) : (
            <DataTable<AuditLogPublic>
              getKey={(row) => row.id}
              rows={audit.data.items}
              empty={<EmptyState title={t("state.empty")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "when",
                  header: t("system.auditWhen"),
                  cell: (row) => (
                    <span className="tabular text-xs">{formatDateTime(row.created_at, locale)}</span>
                  ),
                },
                {
                  key: "action",
                  header: t("system.auditAction"),
                  cell: (row) => (
                    <span className="font-mono text-xs text-ink-primary">{row.action}</span>
                  ),
                },
                {
                  key: "resource",
                  header: t("system.auditResource"),
                  cell: (row) => (
                    <span className="text-xs">
                      {row.resource_type}
                      {row.resource_id ? (
                        <span className="font-mono text-ink-muted"> {row.resource_id.slice(0, 8)}</span>
                      ) : null}
                    </span>
                  ),
                },
                {
                  key: "actor",
                  header: t("system.auditActor"),
                  cell: (row) => (
                    <div className="text-xs">
                      <span className="block text-ink-secondary">{row.actor_email ?? EMPTY}</span>
                      <span className="block text-ink-muted">{row.actor_type}</span>
                    </div>
                  ),
                },
                {
                  key: "description",
                  header: t("label.details"),
                  cell: (row) => (
                    <span className="text-xs text-ink-secondary" title={row.description}>
                      {row.description}
                    </span>
                  ),
                },
                {
                  key: "result",
                  header: t("system.auditResult"),
                  cell: (row) => (
                    <Pill tone={row.success ? "ok" : "danger"}>
                      {row.success ? t("system.auditSuccess") : t("system.auditFailure")}
                    </Pill>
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

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-line-subtle/60 py-1.5 last:border-0">
      <dt className="text-xs text-ink-muted">{label}</dt>
      <dd className="flex items-center gap-2 text-right text-sm text-ink-primary">{children}</dd>
    </div>
  );
}
