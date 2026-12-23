import Link from "next/link";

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
import { EMPTY, formatDuration, formatInteger, formatMs, formatPercent } from "@/lib/format";
import type { AgentPublic, Page, ReportsOverview } from "@/lib/types";

/**
 * Reports (V2 §5) — a secondary destination linked from Overview, not a sidebar
 * item. Every figure comes from `/reports/overview` computed over stored rows for
 * the selected window; nothing is estimated or demo data. Simulated evaluation
 * runs are shown in their own card and never mixed into live activity.
 *
 * Filters are a plain GET form: date range + agent. It works without JavaScript
 * and the URL is shareable.
 */
export default async function ReportsPage({
  searchParams,
}: {
  searchParams: Promise<{ date_from?: string; date_to?: string; agent_id?: string }>;
}) {
  const { api, t, locale } = await requireSession();
  const params = await searchParams;

  const query: Record<string, string> = {};
  if (params.date_from) query.date_from = params.date_from;
  if (params.date_to) query.date_to = params.date_to;
  if (params.agent_id) query.agent_id = params.agent_id;

  const [reports, agents] = await Promise.all([
    load<ReportsOverview>("/reports/overview", api, query),
    load<Page<AgentPublic>>("/agents", api, { limit: 100 }),
  ]);

  const selectedAgent = agents.ok
    ? agents.data.items.find((agent) => agent.id === params.agent_id)
    : undefined;
  const nothingAtAll =
    reports.ok &&
    reports.data.conversations.total === 0 &&
    reports.data.appointments.total === 0 &&
    reports.data.tools.total === 0 &&
    reports.data.business_actions.total === 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold tracking-tight text-ink-primary">
          {t("reports.title")}
        </h1>
        <Pill tone="neutral">{t("reports.realRowsOnly")}</Pill>
        <Link
          href="/"
          className="text-sm text-accent-soft underline-offset-2 hover:underline"
        >
          {t("reports.backToOverview")}
        </Link>
      </div>

      {!reports.ok ? (
        <ErrorPanel
          title={t("state.error")}
          message={reports.message}
          status={reports.status}
          code={reports.code}
        />
      ) : (
        <>
          {/* Filter bar — plain GET form, works without JavaScript. */}
          <Card>
            <CardBody>
              <form method="GET" action="/reports" className="flex flex-wrap items-end gap-3">
                <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                  {t("reports.dateFrom")}
                  <input
                    type="date"
                    name="date_from"
                    defaultValue={params.date_from ?? ""}
                    className="h-9 rounded-md border border-line bg-surface-raised px-2 text-sm text-ink-primary"
                  />
                </label>
                <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                  {t("reports.dateTo")}
                  <input
                    type="date"
                    name="date_to"
                    defaultValue={params.date_to ?? ""}
                    className="h-9 rounded-md border border-line bg-surface-raised px-2 text-sm text-ink-primary"
                  />
                </label>
                <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                  {t("reports.agent")}
                  <select
                    name="agent_id"
                    defaultValue={params.agent_id ?? ""}
                    className="h-9 rounded-md border border-line bg-surface-raised px-2 text-sm text-ink-primary"
                  >
                    <option value="">{t("reports.allAgents")}</option>
                    {agents.ok
                      ? agents.data.items.map((agent) => (
                          <option key={agent.id} value={agent.id}>
                            {agent.name}
                          </option>
                        ))
                      : null}
                  </select>
                </label>
                <button
                  type="submit"
                  className="h-9 rounded-md bg-accent px-4 text-sm font-medium text-accent-contrast hover:bg-accent-hover"
                >
                  {t("reports.apply")}
                </button>
                <p className="text-xs text-ink-muted">
                  {reports.data.range.is_default
                    ? t("reports.defaultWindow")
                    : `${reports.data.range.from.slice(0, 10)} → ${reports.data.range.to.slice(0, 10)}`}
                  {selectedAgent ? ` · ${selectedAgent.name}` : ""}
                </p>
              </form>
            </CardBody>
          </Card>

          {nothingAtAll ? (
            <HonestyBanner
              title={t("reports.emptyTitle")}
              reasons={[t("reports.emptyHint")]}
              tone="info"
            />
          ) : null}

          {/* Conversations and outcomes */}
          <Grid columns={4}>
            <StatCard
              label={t("reports.conversations")}
              value={formatInteger(reports.data.conversations.total, locale)}
              hint={
                reports.data.conversations.total === 0
                  ? t("reports.noRows")
                  : t("reports.inWindow")
              }
            />
            <StatCard
              label={t("reports.answerRate")}
              value={formatPercent(reports.data.conversations.answer_rate, locale)}
              hint={
                reports.data.conversations.answer_rate === null ? (
                  <span className="text-warn">{t("state.notMeasured")}</span>
                ) : (
                  `${formatInteger(reports.data.conversations.answered, locale)} ${t("reports.answered")}`
                )
              }
            />
            <StatCard
              label={t("reports.avgDuration")}
              value={
                reports.data.conversations.average_duration_seconds === null
                  ? EMPTY
                  : formatDuration(reports.data.conversations.average_duration_seconds, locale)
              }
              hint={`${formatInteger(reports.data.conversations.successful, locale)} ✓ / ${formatInteger(reports.data.conversations.failures, locale)} ✗`}
            />
            <StatCard
              label={t("reports.transfers")}
              value={formatInteger(reports.data.conversations.transfers, locale)}
              hint={`${formatInteger(reports.data.conversations.inbound, locale)} ${t("reports.inbound")} · ${formatInteger(reports.data.conversations.outbound, locale)} ${t("reports.outbound")}`}
            />
          </Grid>

          <Grid columns={2}>
            <Card>
              <CardHeader title={t("reports.outcomes")} />
              <CardBody>
                <DistributionBar
                  entries={Object.entries(reports.data.outcomes)}
                  emptyLabel={t("reports.noOutcomeRows")}
                  locale={locale}
                />
              </CardBody>
            </Card>
            <Card>
              <CardHeader title={t("reports.languages")} />
              <CardBody>
                <DistributionBar
                  entries={Object.entries(reports.data.languages)}
                  emptyLabel={t("reports.noLanguageRows")}
                  locale={locale}
                />
              </CardBody>
            </Card>
          </Grid>

          {/* Appointments, tickets, callbacks */}
          <Grid columns={3}>
            <Card>
              <CardHeader title={t("reports.appointments")} />
              <CardBody className="space-y-2">
                <p className="text-2xl font-semibold text-ink-primary">
                  {formatInteger(reports.data.appointments.total, locale)}
                </p>
                {Object.keys(reports.data.appointments.by_status).length === 0 ? (
                  <p className="text-sm text-ink-muted">{t("reports.noRows")}</p>
                ) : (
                  <ul className="space-y-1">
                    {Object.entries(reports.data.appointments.by_status).map(([status, count]) => (
                      <li key={status} className="flex justify-between text-sm">
                        <span className="text-ink-muted">{status}</span>
                        <span className="text-ink-primary">{formatInteger(count, locale)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </CardBody>
            </Card>
            <Card>
              <CardHeader title={t("reports.tickets")} />
              <CardBody className="space-y-2">
                <p className="text-2xl font-semibold text-ink-primary">
                  {formatInteger(reports.data.tickets.total, locale)}
                </p>
                {reports.data.tickets.total === 0 ? (
                  <p className="text-sm text-ink-muted">{t("reports.noRows")}</p>
                ) : (
                  <ul className="space-y-1">
                    {Object.entries(reports.data.tickets.by_status).map(([status, count]) => (
                      <li key={status} className="flex justify-between text-sm">
                        <span className="text-ink-muted">{status}</span>
                        <span className="text-ink-primary">{formatInteger(count, locale)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </CardBody>
            </Card>
            <Card>
              <CardHeader title={t("reports.callbacks")} />
              <CardBody className="space-y-2">
                <p className="text-2xl font-semibold text-ink-primary">
                  {formatInteger(reports.data.callbacks.total, locale)}
                </p>
                {reports.data.callbacks.total === 0 ? (
                  <p className="text-sm text-ink-muted">{t("reports.noRows")}</p>
                ) : (
                  <ul className="space-y-1">
                    {Object.entries(reports.data.callbacks.by_status).map(([status, count]) => (
                      <li key={status} className="flex justify-between text-sm">
                        <span className="text-ink-muted">{status}</span>
                        <span className="text-ink-primary">{formatInteger(count, locale)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </CardBody>
            </Card>
          </Grid>

          {/* Tools: success / failure / latency */}
          <Card>
            <CardHeader title={t("reports.tools")} />
            <CardBody className="space-y-3">
              <Grid columns={4}>
                <StatCard
                  label={t("reports.toolCalls")}
                  value={formatInteger(reports.data.tools.total, locale)}
                />
                <StatCard
                  label={t("reports.toolSuccess")}
                  value={formatPercent(reports.data.tools.success_rate, locale)}
                  hint={`${formatInteger(reports.data.tools.success, locale)} ✓ / ${formatInteger(reports.data.tools.failure, locale)} ✗`}
                />
                <StatCard
                  label={t("reports.toolLatency")}
                  value={
                    reports.data.tools.average_duration_ms === null
                      ? EMPTY
                      : formatMs(reports.data.tools.average_duration_ms, locale)
                  }
                  hint={t("reports.toolLatencyHint")}
                />
                <StatCard
                  label={t("reports.businessActions")}
                  value={formatInteger(reports.data.business_actions.total, locale)}
                  hint={t("reports.businessActionsHint")}
                />
              </Grid>
              {Object.keys(reports.data.tools.by_name).length === 0 ? (
                <p className="text-sm text-ink-muted">{t("reports.noToolRows")}</p>
              ) : (
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-xs uppercase text-ink-muted">
                      <th className="py-1">{t("reports.toolName")}</th>
                      <th className="py-1">{t("reports.toolCalls")}</th>
                      <th className="py-1">{t("reports.toolSuccess")}</th>
                      <th className="py-1">{t("reports.toolFailures")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(reports.data.tools.by_name).map(([name, stats]) => (
                      <tr key={name} className="border-t border-line">
                        <td className="py-1.5 font-mono text-xs text-ink-primary">{name}</td>
                        <td className="py-1.5">{formatInteger(stats.count, locale)}</td>
                        <td className="py-1.5 text-ok">{formatInteger(stats.success, locale)}</td>
                        <td className="py-1.5 text-danger">{formatInteger(stats.failure, locale)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </CardBody>
          </Card>

          {/* Agent performance */}
          <Card>
            <CardHeader title={t("reports.agentPerformance")} />
            <CardBody>
              {reports.data.agents.length === 0 ? (
                <p className="text-sm text-ink-muted">{t("reports.noAgentRows")}</p>
              ) : (
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-xs uppercase text-ink-muted">
                      <th className="py-1">{t("reports.agent")}</th>
                      <th className="py-1">{t("reports.conversations")}</th>
                      <th className="py-1">{t("reports.toolSuccess")}</th>
                      <th className="py-1">{t("reports.avgDuration")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {reports.data.agents.map((row) => (
                      <tr key={row.agent_id} className="border-t border-line">
                        <td className="py-1.5 text-ink-primary">{row.name}</td>
                        <td className="py-1.5">{formatInteger(row.calls, locale)}</td>
                        <td className="py-1.5">{formatPercent(row.success_rate, locale)}</td>
                        <td className="py-1.5">
                          {row.average_duration_seconds === null
                            ? EMPTY
                            : formatDuration(row.average_duration_seconds, locale)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </CardBody>
          </Card>

          {/* Simulations — separate on purpose: never counted as live activity. */}
          <Card>
            <CardHeader
              title={t("reports.simulations")}
              action={<Pill tone="accent">{t("reports.simulationsSeparate")}</Pill>}
            />
            <CardBody className="space-y-2">
              <Grid columns={4}>
                <StatCard
                  label={t("reports.simRuns")}
                  value={formatInteger(reports.data.simulations.total, locale)}
                />
                <StatCard
                  label={t("reports.simPassed")}
                  value={formatInteger(reports.data.simulations.passed, locale)}
                />
                <StatCard
                  label={t("reports.simFailed")}
                  value={formatInteger(reports.data.simulations.failed, locale)}
                />
                <StatCard
                  label={t("reports.simMixed")}
                  value={EMPTY}
                  hint={t("reports.simMixedHint")}
                />
              </Grid>
              <p className="text-xs text-ink-muted">{reports.data.simulations.note}</p>
            </CardBody>
          </Card>
        </>
      )}
    </div>
  );
}
