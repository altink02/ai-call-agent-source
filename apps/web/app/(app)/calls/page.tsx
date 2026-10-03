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
import {
  EMPTY,
  formatDateTime,
  formatDuration,
  formatInteger,
  formatMs,
  humanise,
} from "@/lib/format";
import type { CallPublic, LatencyReport, Page } from "@/lib/types";

/**
 * Call history and measured latency.
 *
 * The latency panel is the reason this page exists. It shows what the platform actually measured,
 * including the fact that it measured nothing — `samples === 0` renders an explicit statement
 * rather than an empty table, because an empty table reads as "zero latency" to a tired operator.
 */
export default async function CallsPage() {
  const { api, t, locale } = await requireSession();

  const [calls, latency] = await Promise.all([
    load<Page<CallPublic>>("/calls", api, { limit: 50 }),
    load<LatencyReport>("/calls/metrics/latency", api, { window_hours: 24 }),
  ]);

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("calls.title")}
        subtitle={t("calls.subtitle")}
        action={
          calls.ok ? (
            <Pill tone="neutral">
              {formatInteger(calls.data.total, locale)} {t("label.total").toLowerCase()}
            </Pill>
          ) : undefined
        }
      />

      <Card>
        <CardHeader
          title={t("calls.latency")}
          subtitle={t("calls.latencySubtitle")}
          action={
            latency.ok ? (
              <Pill tone={latency.data.samples > 0 ? "ok" : "warn"}>
                {formatInteger(latency.data.samples, locale)} {t("label.samples").toLowerCase()}
              </Pill>
            ) : undefined
          }
        />
        <CardBody>
          {!latency.ok ? (
            <ErrorPanel
              title={t("state.error")}
              message={latency.message}
              status={latency.status}
              code={latency.code}
            />
          ) : latency.data.samples === 0 ? (
            <EmptyState
              title={t("calls.noSamples")}
              hint={
                latency.data.notes.length > 0
                  ? latency.data.notes.join(" ")
                  : t("honesty.noVoice")
              }
            />
          ) : (
            <div className="space-y-5">
              {latency.data.end_to_end ? (
                <Grid columns={4}>
                  <StatCard
                    label={`p50 · ${t("calls.endToEnd")}`}
                    value={formatMs(latency.data.end_to_end.p50, locale)}
                  />
                  <StatCard
                    label={`p90 · ${t("calls.endToEnd")}`}
                    value={formatMs(latency.data.end_to_end.p90, locale)}
                  />
                  <StatCard
                    label={`p95 · ${t("calls.endToEnd")}`}
                    value={formatMs(latency.data.end_to_end.p95, locale)}
                  />
                  <StatCard
                    label={`p99 · ${t("calls.endToEnd")}`}
                    value={formatMs(latency.data.end_to_end.p99, locale)}
                  />
                </Grid>
              ) : null}

              <DataTable
                getKey={(row) => row.stage}
                rows={latency.data.stages}
                empty={<EmptyState title={t("calls.noSamples")} />}
                columns={[
                  {
                    key: "stage",
                    header: t("label.stage"),
                    cell: (row) => <span className="font-medium text-ink-primary">{row.stage}</span>,
                  },
                  {
                    key: "samples",
                    header: t("label.samples"),
                    align: "right",
                    className: "tabular",
                    cell: (row) => formatInteger(row.samples, locale),
                  },
                  {
                    key: "p50",
                    header: "p50",
                    align: "right",
                    className: "tabular",
                    cell: (row) => formatMs(row.p50, locale),
                  },
                  {
                    key: "p90",
                    header: "p90",
                    align: "right",
                    className: "tabular",
                    cell: (row) => formatMs(row.p90, locale),
                  },
                  {
                    key: "p95",
                    header: "p95",
                    align: "right",
                    className: "tabular",
                    cell: (row) => formatMs(row.p95, locale),
                  },
                  {
                    key: "p99",
                    header: "p99",
                    align: "right",
                    className: "tabular",
                    cell: (row) => formatMs(row.p99, locale),
                  },
                  {
                    key: "mean",
                    header: t("label.mean"),
                    align: "right",
                    className: "tabular",
                    cell: (row) => formatMs(row.mean, locale),
                  },
                  {
                    key: "max",
                    header: t("label.max"),
                    align: "right",
                    className: "tabular",
                    cell: (row) => formatMs(row.max, locale),
                  },
                ]}
              />

              {latency.data.notes.length > 0 ? (
                <HonestyBanner title={t("label.details")} reasons={latency.data.notes} tone="info" />
              ) : null}
            </div>
          )}
        </CardBody>
      </Card>

      {!calls.ok ? (
        <ErrorPanel
          title={t("state.error")}
          message={calls.message}
          status={calls.status}
          code={calls.code}
        />
      ) : (
        <Card>
          <CardHeader title={t("calls.title")} />
          <CardBody className="px-0 py-0">
            <DataTable<CallPublic>
              getKey={(row) => row.id}
              rows={calls.data.items}
              empty={<EmptyState title={t("state.empty")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "direction",
                  header: t("label.direction"),
                  cell: (row) => <Pill tone="neutral">{humanise(row.direction)}</Pill>,
                },
                {
                  key: "state",
                  header: t("calls.state"),
                  cell: (row) => (
                    <Pill
                      tone={
                        row.state === "completed"
                          ? "ok"
                          : row.state === "failed"
                            ? "danger"
                            : "info"
                      }
                    >
                      {humanise(row.state)}
                    </Pill>
                  ),
                },
                {
                  key: "from_to",
                  header: `${t("calls.from")} / ${t("calls.to")}`,
                  cell: (row) => (
                    <span className="font-mono text-[11px] text-ink-muted">
                      {row.from_number ?? EMPTY} → {row.to_number ?? EMPTY}
                    </span>
                  ),
                },
                {
                  key: "language",
                  header: t("label.language"),
                  cell: (row) =>
                    row.language ? <Pill tone="accent">{row.language}</Pill> : null,
                },
                {
                  key: "duration",
                  header: t("label.duration"),
                  align: "right",
                  className: "tabular",
                  cell: (row) => formatDuration(row.duration_seconds, locale),
                },
                {
                  key: "outcome",
                  header: t("label.outcome"),
                  cell: (row) =>
                    row.outcome ? (
                      <Pill tone={row.success ? "ok" : "neutral"}>{humanise(row.outcome)}</Pill>
                    ) : null,
                },
                {
                  key: "compliance",
                  header: "Compliance",
                  cell: (row) => (
                    <div className="flex flex-wrap gap-1">
                      <Pill tone={row.disclosure_played ? "ok" : "danger"} title="Disclosure">
                        D
                      </Pill>
                      <Pill
                        tone={row.recording_notice_played ? "ok" : "neutral"}
                        title="Recording notice"
                      >
                        R
                      </Pill>
                      <Pill tone={row.consent_recorded ? "ok" : "neutral"} title="Consent">
                        C
                      </Pill>
                      <Pill tone={row.pii_redacted ? "ok" : "warn"} title="PII redaction">
                        P
                      </Pill>
                    </div>
                  ),
                },
                {
                  key: "cost",
                  header: t("label.cost"),
                  align: "right",
                  className: "tabular",
                  cell: (row) => formatInteger(row.external_cost_cents, locale),
                },
                {
                  key: "started",
                  header: t("calls.started"),
                  align: "right",
                  cell: (row) => (
                    <span className="text-xs">{formatDateTime(row.started_at, locale)}</span>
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
