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
import { formatInteger, humanise, truncate } from "@/lib/format";
import type { ToolCatalogue, ToolRow } from "@/lib/types";

/**
 * The tool catalogue.
 *
 * The most important thing on this page is the difference between *declared* and *implemented*.
 * The platform advertises all 215 tools to the model, but only a subset has a real implementation;
 * the rest return an explicit "not implemented" result. Showing that split prominently is what
 * stops an operator from promising a customer a capability that does not exist yet.
 *
 * `implemented_only` is passed through to the API rather than filtered here, so the count in the
 * header always describes the same set the table is showing.
 */
export default async function ToolsPage(props: PageProps<"/tools">) {
  const { api, t, locale } = await requireSession();
  const params = await props.searchParams;

  const search = typeof params.search === "string" ? params.search : undefined;
  const implementedOnly = params.implemented === "1";
  const category = typeof params.category === "string" ? params.category : undefined;

  const [catalogue, categories] = await Promise.all([
    load<ToolCatalogue>("/tools", api, {
      search,
      category,
      implemented_only: implementedOnly || undefined,
    }),
    load<{ category: string; count: number; implemented: number }[]>("/tools/categories", api),
  ]);

  const stats = catalogue.ok ? catalogue.data.stats : null;
  const total = stats?.total ?? 0;
  const implemented = stats?.implemented ?? 0;

  return (
    <div className="space-y-6">
      <PageHeader title={t("tools.title")} subtitle={t("tools.subtitle")} />

      {catalogue.ok ? (
        <Grid columns={4}>
          <StatCard label={t("tools.total")} value={formatInteger(total, locale)} />
          <StatCard
            label={t("tools.implemented")}
            value={formatInteger(implemented, locale)}
            tone={implemented === total ? "ok" : "warn"}
            hint={`${formatInteger(total - implemented, locale)} ${t("tools.declared").toLowerCase()}`}
          />
          <StatCard
            label={t("tools.callable")}
            value={formatInteger(stats?.callable ?? 0, locale)}
          />
          <StatCard label={t("label.count")} value={formatInteger(catalogue.data.count, locale)} />
        </Grid>
      ) : null}

      {catalogue.ok ? (
        <HonestyBanner title={t("tools.declared")} reasons={[catalogue.data.note]} tone="warn" />
      ) : null}

      {/* A plain GET form: filtering works without JavaScript and the URL stays shareable. */}
      <Card>
        <CardBody>
          <form method="get" className="flex flex-wrap items-end gap-3">
            <div className="min-w-52 flex-1">
              <label
                className="mb-1.5 block text-xs font-medium text-ink-secondary"
                htmlFor="search"
              >
                {t("tools.search")}
              </label>
              <input
                id="search"
                name="search"
                type="search"
                defaultValue={search ?? ""}
                className="w-full rounded-lg border border-line-strong bg-surface-overlay px-3 py-2 text-sm text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <div>
              <label
                className="mb-1.5 block text-xs font-medium text-ink-secondary"
                htmlFor="category"
              >
                {t("label.category")}
              </label>
              <select
                id="category"
                name="category"
                defaultValue={category ?? ""}
                className="rounded-lg border border-line-strong bg-surface-overlay px-3 py-2 text-sm text-ink-primary focus:border-accent focus:outline-none"
              >
                <option value="">{t("label.none")}</option>
                {categories.ok
                  ? categories.data.map((entry) => (
                      <option key={entry.category} value={entry.category}>
                        {humanise(entry.category)} ({entry.implemented}/{entry.count})
                      </option>
                    ))
                  : null}
              </select>
            </div>

            <label className="flex items-center gap-2 pb-2 text-xs text-ink-secondary">
              <input
                type="checkbox"
                name="implemented"
                value="1"
                defaultChecked={implementedOnly}
                className="size-4 rounded border-line-strong bg-surface-overlay"
              />
              {t("tools.implementedOnly")}
            </label>

            <button
              type="submit"
              className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-surface-base transition-opacity hover:opacity-90"
            >
              {t("tools.search")}
            </button>
          </form>
        </CardBody>
      </Card>

      {!catalogue.ok ? (
        <ErrorPanel
          title={t("state.error")}
          message={catalogue.message}
          status={catalogue.status}
          code={catalogue.code}
        />
      ) : (
        <Card>
          <CardHeader
            title={t("tools.stats")}
            action={
              <Pill tone="neutral">
                {formatInteger(catalogue.data.count, locale)} / {formatInteger(total, locale)}
              </Pill>
            }
          />
          <CardBody className="px-0 py-0">
            <DataTable<ToolRow>
              getKey={(row) => row.name}
              rows={catalogue.data.tools}
              empty={<EmptyState title={t("tools.empty")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "name",
                  header: t("tools.name"),
                  cell: (row) => (
                    <div className="min-w-0">
                      <span className="block font-mono text-xs font-medium text-ink-primary">
                        {row.name}
                      </span>
                      <span className="block text-xs text-ink-muted" title={row.description}>
                        {truncate(row.description, 100)}
                      </span>
                    </div>
                  ),
                },
                {
                  key: "category",
                  header: t("label.category"),
                  cell: (row) => <Pill tone="neutral">{humanise(row.category)}</Pill>,
                },
                {
                  key: "side_effect",
                  header: t("tools.sideEffect"),
                  cell: (row) => (
                    <Pill
                      tone={
                        row.side_effect === "read_only"
                          ? "ok"
                          : row.side_effect === "write"
                            ? "info"
                            : row.side_effect === "external"
                              ? "warn"
                              : row.side_effect === "destructive" ||
                                  row.side_effect === "financial"
                                ? "danger"
                                : "neutral"
                      }
                    >
                      {humanise(row.side_effect)}
                    </Pill>
                  ),
                },
                {
                  key: "implementation",
                  header: t("tools.implementation"),
                  cell: (row) => (
                    <Pill tone={row.implemented ? "ok" : "warn"}>
                      {row.implemented ? t("tools.implemented") : t("tools.declared")}
                    </Pill>
                  ),
                },
                {
                  key: "confirmation",
                  header: t("tools.confirmation"),
                  cell: (row) =>
                    row.requires_confirmation ? <Pill tone="warn">{t("label.yes")}</Pill> : null,
                },
                {
                  key: "permission",
                  header: t("label.permission"),
                  cell: (row) => (
                    <span className="font-mono text-[11px] text-ink-muted">
                      {row.required_permission}
                    </span>
                  ),
                },
                {
                  key: "timeout",
                  header: "Timeout",
                  align: "right",
                  className: "tabular",
                  cell: (row) => `${formatInteger(row.timeout_s, locale)} s`,
                },
              ]}
            />
          </CardBody>
        </Card>
      )}
    </div>
  );
}
