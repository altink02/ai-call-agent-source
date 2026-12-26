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
  PageHeader,
  Pill,
  StatCard,
} from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import { EMPTY, formatInteger, formatMs, humanise } from "@/lib/format";
import type {
  LicenseAuditResponse,
  ModelWithFit,
  Page,
  ProviderConfigPublic,
} from "@/lib/types";

/**
 * Providers, the model catalogue and the licence audit.
 *
 * This is the page that makes the platform's commercial constraints legible. Three distinctions are
 * kept visually separate because conflating them would mislead a buyer:
 *
 *   1. **Rejected** — refused by the licence gate in every mode. Cannot be enabled at all.
 *   2. **Blocked commercially** — usable today, but `COMMERCIAL_MODE` would refuse it. A model
 *      that works fine in development and becomes a legal problem on the day you sell is exactly
 *      the trap this column exists to expose.
 *   3. **Does not fit** — a licence-clean model that this machine cannot run. Not a legal problem,
 *      a capacity one.
 */
export default async function ProvidersPage() {
  const { api, t, locale } = await requireSession();

  const [providers, models, audit] = await Promise.all([
    load<Page<ProviderConfigPublic>>("/providers", api, { limit: 100 }),
    load<Page<ModelWithFit>>("/providers/models", api, { limit: 200 }),
    load<LicenseAuditResponse>("/providers/models/licence-audit", api),
  ]);

  return (
    <div className="space-y-6">
      <PageHeader title={t("providers.title")} subtitle={t("providers.subtitle")} />

      {/* Phase 2: connecting a runtime and proving inference lives in AI Models. */}
      <Link
        href="/settings/models"
        className="inline-flex items-center gap-2 rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
      >
        {t("settings.models")} →
      </Link>

      {/* The licence audit comes first: it is the constraint everything else has to satisfy. */}
      <Card>
        <CardHeader
          title={t("providers.licenceAudit")}
          action={
            audit.ok ? (
              <div className="flex flex-wrap gap-1.5">
                <Pill tone={audit.data.commercial_mode ? "warn" : "ok"}>
                  {t("providers.commercialMode")}:{" "}
                  {audit.data.commercial_mode ? t("label.yes") : t("label.no")}
                </Pill>
                <Pill tone={audit.data.development_mode ? "info" : "neutral"}>
                  {t("providers.developmentMode")}:{" "}
                  {audit.data.development_mode ? t("label.yes") : t("label.no")}
                </Pill>
              </div>
            ) : undefined
          }
        />
        <CardBody>
          {!audit.ok ? (
            <ErrorPanel
              title={t("state.error")}
              message={audit.message}
              status={audit.status}
              code={audit.code}
            />
          ) : (
            <div className="space-y-5">
              <Grid columns={4}>
                <StatCard
                  label={t("providers.knownModels")}
                  value={formatInteger(audit.data.known_models, locale)}
                />
                <StatCard
                  label={t("providers.rejected")}
                  value={formatInteger(audit.data.rejected.length, locale)}
                  tone={audit.data.rejected.length > 0 ? "danger" : "ok"}
                />
                <StatCard
                  label={t("providers.highRisk")}
                  value={formatInteger(audit.data.high_risk.length, locale)}
                  tone={audit.data.high_risk.length > 0 ? "warn" : "ok"}
                />
                <StatCard
                  label={t("providers.attribution")}
                  value={formatInteger(audit.data.attribution_required.length, locale)}
                  tone={audit.data.attribution_required.length > 0 ? "warn" : "ok"}
                />
              </Grid>

              <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                <div>
                  <p className="mb-2 text-[10px] font-semibold tracking-wider text-danger uppercase">
                    {t("providers.rejected")}
                  </p>
                  <p className="mb-2 text-xs text-ink-muted">{t("providers.rejectedHint")}</p>
                  {audit.data.rejected.length === 0 ? (
                    <p className="text-xs text-ink-muted">{t("label.none")}</p>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {audit.data.rejected.map((model) => (
                        <Pill key={model} tone="danger">
                          {model}
                        </Pill>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <p className="mb-2 text-[10px] font-semibold tracking-wider text-warn uppercase">
                    {t("providers.attribution")}
                  </p>
                  <p className="mb-2 text-xs text-ink-muted">
                    These models are usable but require a visible attribution notice in the product.
                  </p>
                  {audit.data.attribution_required.length === 0 ? (
                    <p className="text-xs text-ink-muted">{t("label.none")}</p>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {audit.data.attribution_required.map((model) => (
                        <Pill key={model} tone="warn">
                          {model}
                        </Pill>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              {audit.data.warnings.length > 0 ? (
                <HonestyBanner
                  title={t("system.warnings")}
                  reasons={audit.data.warnings}
                  tone="warn"
                />
              ) : null}
            </div>
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title={t("providers.configured")}
          subtitle={
            providers.ok && providers.data.items.every((p) => p.is_local)
              ? t("providers.localOnly")
              : undefined
          }
          action={
            providers.ok ? (
              <Pill tone="neutral">{formatInteger(providers.data.total, locale)}</Pill>
            ) : undefined
          }
        />
        <CardBody className="px-0 py-0">
          {!providers.ok ? (
            <div className="p-5">
              <ErrorPanel
                title={t("state.error")}
                message={providers.message}
                status={providers.status}
                code={providers.code}
              />
            </div>
          ) : (
            <DataTable<ProviderConfigPublic>
              getKey={(row) => row.id}
              rows={providers.data.items}
              empty={<EmptyState title={t("providers.empty")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "name",
                  header: t("providers.configured"),
                  cell: (row) => (
                    <div>
                      <span className="block font-medium text-ink-primary">
                        {row.display_name}
                      </span>
                      <span className="block font-mono text-[11px] text-ink-muted">
                        {row.provider_type}
                      </span>
                    </div>
                  ),
                },
                {
                  key: "kind",
                  header: t("label.category"),
                  cell: (row) => <Pill tone="neutral">{row.kind}</Pill>,
                },
                {
                  key: "locality",
                  header: t("label.local"),
                  cell: (row) => (
                    <Pill tone={row.is_local ? "ok" : "warn"}>
                      {row.is_local ? t("label.local") : t("label.external")}
                    </Pill>
                  ),
                },
                {
                  key: "enabled",
                  header: t("label.status"),
                  cell: (row) => (
                    <Pill tone={row.enabled ? "ok" : "neutral"}>
                      {row.enabled ? t("label.yes") : t("label.no")}
                    </Pill>
                  ),
                },
                {
                  key: "model",
                  header: t("providers.models"),
                  cell: (row) => (
                    <span className="font-mono text-[11px] text-ink-muted">
                      {row.default_model ?? EMPTY}
                    </span>
                  ),
                },
                {
                  key: "health",
                  header: t("providers.health"),
                  cell: (row) => (
                    <div className="flex flex-col gap-1">
                      <Pill
                        tone={
                          row.last_health_state === "healthy"
                            ? "ok"
                            : row.last_health_state === "unhealthy"
                              ? "danger"
                              : "neutral"
                        }
                        title={row.last_health_detail ?? undefined}
                      >
                        {humanise(row.last_health_state)}
                      </Pill>
                      <span className="tabular text-[11px] text-ink-muted">
                        {formatMs(row.last_latency_ms, locale)}
                      </span>
                    </div>
                  ),
                },
                {
                  key: "credential",
                  header: t("providers.credential"),
                  cell: (row) =>
                    row.is_local ? (
                      <span className="text-xs text-ink-muted">n/a</span>
                    ) : (
                      <Pill tone={row.has_credential ? "ok" : "danger"}>
                        {row.credential_hint || (row.has_credential ? "set" : "missing")}
                      </Pill>
                    ),
                },
                {
                  key: "fallback",
                  header: t("providers.fallback"),
                  align: "right",
                  className: "tabular",
                  cell: (row) => (row.is_fallback ? formatInteger(row.fallback_order, locale) : EMPTY),
                },
              ]}
            />
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title={t("providers.models")}
          subtitle={t("providers.subtitle")}
          action={
            models.ok ? (
              <Pill tone="neutral">
                {formatInteger(models.data.total, locale)} {t("label.total").toLowerCase()}
              </Pill>
            ) : undefined
          }
        />
        <CardBody className="px-0 py-0">
          {!models.ok ? (
            <div className="p-5">
              <ErrorPanel
                title={t("state.error")}
                message={models.message}
                status={models.status}
                code={models.code}
              />
            </div>
          ) : (
            <DataTable<ModelWithFit>
              getKey={(row) => row.id}
              rows={models.data.items}
              empty={<EmptyState title={t("state.empty")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "name",
                  header: t("providers.models"),
                  cell: (row) => (
                    <div className="min-w-0">
                      <span className="block font-medium text-ink-primary">
                        {row.display_name}
                      </span>
                      <span className="block font-mono text-[11px] text-ink-muted">
                        {row.model_key}
                      </span>
                    </div>
                  ),
                },
                {
                  key: "kind",
                  header: t("label.category"),
                  cell: (row) => <Pill tone="neutral">{row.kind}</Pill>,
                },
                {
                  key: "languages",
                  header: t("label.languages"),
                  cell: (row) => (
                    <div className="flex flex-wrap gap-1">
                      {row.languages.map((code) => (
                        <Pill key={code} tone="accent">
                          {code}
                        </Pill>
                      ))}
                    </div>
                  ),
                },
                {
                  key: "licence",
                  header: t("providers.license"),
                  cell: (row) => (
                    <div className="space-y-0.5">
                      <div className="font-mono text-[11px] text-ink-secondary">
                        {row.code_license}
                      </div>
                      {row.weights_license ? (
                        <div className="font-mono text-[11px] text-ink-muted">
                          w: {row.weights_license}
                        </div>
                      ) : null}
                      <Pill
                        tone={
                          row.license_risk === "none"
                            ? "ok"
                            : row.license_risk === "low"
                              ? "ok"
                              : row.license_risk === "medium"
                                ? "warn"
                                : "danger"
                        }
                        title={row.license_notes ?? undefined}
                      >
                        {row.license_risk}
                      </Pill>
                    </div>
                  ),
                },
                {
                  key: "commercial",
                  header: t("providers.commercialMode"),
                  cell: (row) =>
                    row.blocked_commercially ? (
                      <Pill tone="danger" title={row.blocked_reason ?? undefined}>
                        {t("label.no")}
                      </Pill>
                    ) : (
                      <Pill tone={row.commercial_allowed ? "ok" : "neutral"}>
                        {row.commercial_allowed ? t("label.yes") : t("label.no")}
                      </Pill>
                    ),
                },
                {
                  key: "attribution",
                  header: t("providers.attribution"),
                  cell: (row) =>
                    row.attribution_required ? <Pill tone="warn">required</Pill> : null,
                },
                {
                  key: "fit",
                  header: t("providers.fitsHardware"),
                  cell: (row) => (
                    <div className="space-y-0.5">
                      <Pill tone={row.fits_hardware ? "ok" : "danger"}>
                        {row.fits_hardware ? t("providers.fitsHardware") : t("providers.doesNotFit")}
                      </Pill>
                      <div className="text-[11px] text-ink-muted" title={row.fit_reason}>
                        {row.fit_reason}
                      </div>
                    </div>
                  ),
                },
                {
                  key: "installed",
                  header: t("providers.installed"),
                  cell: (row) => (
                    <div className="flex flex-col gap-1">
                      <Pill tone={row.is_installed ? "ok" : "neutral"}>
                        {row.is_installed ? t("providers.installed") : t("providers.notInstalled")}
                      </Pill>
                      {row.is_default ? <Pill tone="accent">default</Pill> : null}
                    </div>
                  ),
                },
                {
                  key: "ram",
                  header: "RAM",
                  align: "right",
                  className: "tabular",
                  cell: (row) =>
                    `${formatInteger(row.min_ram_gb, locale)} GB`,
                },
                {
                  key: "bench",
                  header: "Bench",
                  align: "right",
                  className: "tabular",
                  cell: (row) => formatMs(row.benchmark_latency_ms, locale),
                },
              ]}
            />
          )}
        </CardBody>
      </Card>
    </div>
  );
}
