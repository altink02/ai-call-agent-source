import Link from "next/link";

import { OpenAgentTest } from "@/components/open-agent-test";
import {
  Card,
  CardBody,
  CardHeader,
  DistributionBar,
  ErrorPanel,
  Grid,
  HonestyBanner,
  Pill,
  StatCard,
} from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import { EMPTY, formatCents, formatDuration, formatInteger, formatMs, formatNumber, formatPercent } from "@/lib/format";
import type {
  AgentPublic,
  CapabilitiesResponse,
  DashboardSummary,
  HardwareResponse,
  HealthResponse,
  Page,
} from "@/lib/types";

/**
 * Overview: the page an operator opens first.
 *
 * Five endpoints are fetched in parallel. Each one is allowed to fail
 * independently — if the hardware probe fails the health panel still renders,
 * because they answer different questions and coupling them would turn one
 * failure into a blank page.
 */
export default async function OverviewPage() {
  const { api, t, locale } = await requireSession();

  const [summary, health, hardware, capabilities, agents, callbacks, tickets] =
    await Promise.all([
      load<DashboardSummary>("/system/dashboard", api),
      load<HealthResponse>("/system/health", api),
      load<HardwareResponse>("/system/hardware", api),
      load<CapabilitiesResponse>("/system/capabilities", api),
      load<Page<AgentPublic>>("/agents", api, { limit: 100 }),
      load<Page<unknown>>("/contacts/callbacks/list", api, { limit: 1 }),
      load<Page<unknown>>("/contacts/tickets/list", api, { limit: 1 }),
    ]);

  // The shortcut targets the agent the owner last worked on (V2 §3/§5).
  const shortcutAgents = agents.ok
    ? [...agents.data.items]
        .sort((a, b) =>
          a.status === b.status ? 0 : a.status === "published" ? -1 : 1,
        )
        .map((agent) => ({ id: agent.id, name: agent.name, status: agent.status }))
    : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold tracking-tight text-ink-primary">
          {t("overview.title")}
        </h1>
        {health.ok ? (
          <Pill tone={health.data.status === "ok" ? "ok" : "warn"}>
            {health.data.status === "ok" ? t("label.healthy") : t("label.degraded")}
          </Pill>
        ) : null}
        {health.ok ? <Pill tone="neutral">v{health.data.version}</Pill> : null}
        {health.ok ? <Pill tone="neutral">{health.data.environment}</Pill> : null}
        {hardware.ok ? <Pill tone="accent">{hardware.data.profile}</Pill> : null}
        <Link
          href="/reports"
          className="ml-auto rounded-md border border-line px-3 py-1.5 text-sm font-medium text-ink-primary hover:bg-surface-raised"
        >
          {t("reports.title")} →
        </Link>
      </div>

      {/* Degradation is reported before any metric, because it changes how every metric reads. */}
      {capabilities.ok ? (
        <HonestyBanner
          title={t("honesty.degraded")}
          reasons={capabilities.data.degraded_reasons}
          tone="warn"
        />
      ) : null}

      {hardware.ok && !hardware.data.cpu_cores_exact ? (
        <HonestyBanner
          title={t("overview.hardware")}
          reasons={[t("honesty.inexactCores")]}
          tone="info"
        />
      ) : null}

      {!summary.ok ? (
        <ErrorPanel
          title={t("state.error")}
          message={summary.message}
          status={summary.status}
          code={summary.code}
        />
      ) : (
        <>
          {!summary.data.data_available ? (
            <HonestyBanner
              title={t("state.noData")}
              reasons={[t("overview.noCalls"), t("honesty.noVoice")]}
              tone="info"
            />
          ) : null}

          <Grid columns={4}>
            <StatCard
              label={t("overview.callsToday")}
              value={formatInteger(summary.data.calls_today, locale)}
              hint={`${formatInteger(summary.data.calls_yesterday, locale)} ${t("overview.callsYesterday")}`}
            />
            <StatCard
              label={t("overview.answerRate")}
              value={formatPercent(summary.data.answer_rate, locale)}
              hint={
                summary.data.answer_rate === null ? (
                  <span className="text-warn">{t("state.notMeasured")}</span>
                ) : undefined
              }
            />
            <StatCard
              label={t("overview.avgDuration")}
              value={formatDuration(summary.data.average_duration_seconds, locale)}
              hint={
                summary.data.average_duration_seconds === null ? (
                  <span className="text-warn">{t("state.notMeasured")}</span>
                ) : undefined
              }
            />
            <StatCard
              label={t("overview.liveCalls")}
              value={formatInteger(summary.data.live_calls, locale)}
              tone={summary.data.live_calls > 0 ? "ok" : "neutral"}
              hint={`${formatInteger(summary.data.active_agents, locale)} ${t("overview.activeAgents").toLowerCase()}`}
            />
            <StatCard
              label={t("overview.avgLatency")}
              value={formatMs(summary.data.average_latency_ms, locale)}
              hint={
                summary.data.average_latency_ms === null ? (
                  <span className="text-warn">{t("state.notMeasured")}</span>
                ) : undefined
              }
            />
            <StatCard
              label={t("overview.externalCost")}
              value={formatCents(summary.data.external_cost_cents, locale)}
              tone={summary.data.external_cost_cents > 0 ? "warn" : "ok"}
              hint={summary.data.external_cost_cents === 0 ? t("providers.localOnly") : undefined}
            />
            <StatCard
              label={t("overview.localCompute")}
              value={formatDuration(summary.data.local_compute_seconds, locale)}
            />
            <StatCard
              label={t("label.outcome")}
              value={formatInteger(summary.data.successful_outcomes, locale)}
              hint={`${formatInteger(summary.data.failures, locale)} ${t("label.no").toLowerCase()} · ${formatInteger(summary.data.transfers, locale)} transfers`}
            />
          </Grid>

          {/*
            One shortcut into the canonical workspace (V2 §3): Home itself has
            NO chat/audio implementation — typed and spoken testing live inside
            Agents → [agent] → Voice & Test. The old homepage demo card was
            relocated there as Chat & Listen.
          */}
          <Card>
            <CardHeader
              title={t("home.openAgentTest")}
              subtitle={t("home.openAgentTestHint")}
            />
            <CardBody className="flex flex-wrap items-center justify-between gap-4">
              <OpenAgentTest agents={shortcutAgents} label={t("home.openAgentTest")} />
              <div className="flex flex-wrap items-center gap-4 text-xs text-ink-secondary">
                <span>
                  {t("home.pendingCallbacks")}:{" "}
                  <strong className="text-ink-primary">
                    {callbacks.ok ? formatInteger(callbacks.data.total, locale) : "—"}
                  </strong>
                </span>
                <span>
                  {t("home.openTickets")}:{" "}
                  <strong className="text-ink-primary">
                    {tickets.ok ? formatInteger(tickets.data.total, locale) : "—"}
                  </strong>
                </span>
                <Link href="/customers?view=callbacks" className="text-accent hover:underline">
                  {t("home.unresolved")} →
                </Link>
              </div>
            </CardBody>
          </Card>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader title={t("overview.languageMix")} />
              <CardBody>
                <DistributionBar
                  entries={Object.entries(summary.data.language_distribution).sort(
                    (a, b) => b[1] - a[1],
                  )}
                  locale={locale}
                  emptyLabel={t("state.noData")}
                />
              </CardBody>
            </Card>

            <Card>
              <CardHeader title={t("overview.outcomes")} />
              <CardBody>
                <DistributionBar
                  entries={Object.entries(summary.data.outcome_distribution).sort(
                    (a, b) => b[1] - a[1],
                  )}
                  locale={locale}
                  emptyLabel={t("state.noData")}
                />
              </CardBody>
            </Card>
          </div>
        </>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title={t("overview.health")} />
          <CardBody>
            {!health.ok ? (
              <ErrorPanel
                title={t("state.error")}
                message={health.message}
                status={health.status}
                code={health.code}
              />
            ) : (
              <>
                {health.data.degraded_reasons.length > 0 ? (
                  <div className="mb-4">
                    <HonestyBanner
                      title={t("honesty.degraded")}
                      reasons={health.data.degraded_reasons}
                      tone="warn"
                    />
                  </div>
                ) : null}
                <ul className="space-y-1.5">
                  {health.data.components.map((component) => (
                    <li
                      key={component.name}
                      className="flex items-start gap-3 border-b border-line-subtle/60 py-1.5 last:border-0"
                    >
                      <span
                        aria-hidden
                        className={`mt-1.5 size-2 shrink-0 rounded-full ${component.ok ? "bg-ok" : "bg-danger"}`}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block text-sm text-ink-primary">{component.name}</span>
                        {component.detail ? (
                          <span className="block text-xs text-ink-muted">{component.detail}</span>
                        ) : null}
                      </span>
                      <span className="tabular shrink-0 text-xs text-ink-muted">
                        {formatMs(component.latency_ms, locale)}
                      </span>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title={t("overview.hardware")} />
          <CardBody>
            {!hardware.ok ? (
              <ErrorPanel
                title={t("state.error")}
                message={hardware.message}
                status={hardware.status}
                code={hardware.code}
              />
            ) : (
              <>
                <p className="mb-4 text-xs leading-relaxed text-ink-secondary">
                  {hardware.data.summary}
                </p>
                <dl className="text-sm">
                  <Row label={t("overview.cpu")}>
                    <span title={hardware.data.cpu_name}>
                      {hardware.data.cpu_name || EMPTY}
                    </span>
                  </Row>
                  <Row label={`${t("overview.cores")} / ${t("overview.threads")}`}>
                    <span className="tabular">
                      {formatInteger(hardware.data.cpu_cores, locale)} /{" "}
                      {formatInteger(hardware.data.cpu_threads, locale)}
                    </span>
                    {!hardware.data.cpu_cores_exact ? (
                      <Pill tone="warn" title={t("honesty.inexactCores")}>
                        ~
                      </Pill>
                    ) : null}
                  </Row>
                  <Row label={t("overview.ram")}>
                    <span className="tabular">
                      {formatNumber(hardware.data.ram_available_gb, locale, {
                        maximumFractionDigits: 1,
                      })}{" "}
                      /{" "}
                      {formatNumber(hardware.data.ram_total_gb, locale, {
                        maximumFractionDigits: 1,
                      })}{" "}
                      GB
                    </span>
                  </Row>
                  <Row label={t("overview.disk")}>
                    <span className="tabular">
                      {formatNumber(hardware.data.disk_free_gb, locale, {
                        maximumFractionDigits: 1,
                      })}{" "}
                      GB
                    </span>
                  </Row>
                  <Row label={t("overview.concurrent")}>
                    <span className="tabular">
                      {formatInteger(hardware.data.recommended_concurrent_calls, locale)}
                    </span>
                  </Row>
                </dl>

                {hardware.data.warnings.length > 0 ? (
                  <div className="mt-4">
                    <HonestyBanner
                      title={t("system.warnings")}
                      reasons={hardware.data.warnings}
                      tone="warn"
                    />
                  </div>
                ) : null}
              </>
            )}
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardHeader
          title={t("overview.capabilities")}
          subtitle={
            capabilities.ok
              ? `${t("overview.externalCost")}: ${
                  capabilities.data.external_ai_configured ? t("label.yes") : t("label.no")
                } · LiveKit: ${capabilities.data.livekit_enabled ? t("label.yes") : t("label.no")} · SIP: ${
                  capabilities.data.sip_enabled ? t("label.yes") : t("label.no")
                }`
              : undefined
          }
        />
        <CardBody>
          {!capabilities.ok ? (
            <ErrorPanel
              title={t("state.error")}
              message={capabilities.message}
              status={capabilities.status}
              code={capabilities.code}
            />
          ) : (
            <div className="space-y-5">
              <div>
                <p className="mb-2 text-[10px] font-semibold tracking-wider text-ink-muted uppercase">
                  {t("overview.features")}
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(capabilities.data.features)
                    .sort(([a], [b]) => a.localeCompare(b))
                    .map(([feature, enabled]) => (
                      <Pill
                        key={feature}
                        tone={enabled ? "ok" : "neutral"}
                        title={enabled ? t("label.yes") : t("label.no")}
                      >
                        {feature}
                      </Pill>
                    ))}
                </div>
              </div>

              <div>
                <p className="mb-2 text-[10px] font-semibold tracking-wider text-ink-muted uppercase">
                  {t("overview.installedModels")}
                </p>
                {capabilities.data.local_models_installed.length === 0 ? (
                  <p className="text-xs text-ink-muted">{t("label.none")}</p>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {capabilities.data.local_models_installed.map((model) => (
                      <Pill key={model} tone="info">
                        {model}
                      </Pill>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <p className="mb-2 text-[10px] font-semibold tracking-wider text-ink-muted uppercase">
                  {t("nav.providers")}
                </p>
                <dl className="space-y-2">
                  {Object.entries(capabilities.data.providers).map(([kind, names]) => (
                    <div key={kind} className="flex flex-wrap items-baseline gap-2">
                      <dt className="w-28 shrink-0 text-xs text-ink-muted">{kind}</dt>
                      <dd className="flex flex-wrap gap-1.5">
                        {names.length === 0 ? (
                          <span className="text-xs text-ink-muted">{t("label.none")}</span>
                        ) : (
                          names.map((name) => (
                            <Pill key={name} tone="accent">
                              {name}
                            </Pill>
                          ))
                        )}
                      </dd>
                    </div>
                  ))}
                </dl>
              </div>
            </div>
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
