import Link from "next/link";

import { Card, CardBody, DataTable, EmptyState, ErrorPanel, LinkButton, PageHeader, Pill } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import { EMPTY, formatDateTime, formatInteger, humanise, truncate } from "@/lib/format";
import type { AgentPublic, Page, TemplateInfo } from "@/lib/types";

/**
 * Agent list.
 *
 * Agents are shown as a table rather than cards because an operator comparing five agents is
 * comparing the same six attributes across them, which is what a table is for.
 */
export default async function AgentsPage() {
  const { api, t, locale } = await requireSession();

  const [agents, templates] = await Promise.all([
    load<Page<AgentPublic>>("/agents", api, { limit: 100 }),
    load<TemplateInfo[]>("/agents/templates", api),
  ]);

  return (
    <div>
      <PageHeader
        title={t("agents.title")}
        subtitle={t("agents.subtitle")}
        action={
          <div className="flex items-center gap-2">
            {agents.ok ? (
              <Pill tone="neutral">
                {formatInteger(agents.data.total, locale)} {t("label.total").toLowerCase()}
              </Pill>
            ) : null}
            <LinkButton href="/knowledge">{t("nav.knowledge")}</LinkButton>
            <LinkButton href="/agents/new">+ {t("agents.new")}</LinkButton>
          </div>
        }
      />

      {!agents.ok ? (
        <ErrorPanel
          title={t("state.error")}
          message={agents.message}
          status={agents.status}
          code={agents.code}
        />
      ) : (
        <Card>
          <CardBody className="px-0 py-0">
            <DataTable<AgentPublic>
              getKey={(row) => row.id}
              rows={agents.data.items}
              empty={
                <EmptyState
                  title={t("agents.empty")}
                  hint={t("agents.emptyHint")}
                  action={<LinkButton href="/agents/new">+ {t("agents.new")}</LinkButton>}
                />
              }
              columns={[
                {
                  key: "name",
                  header: t("agents.name"),
                  cell: (row) => (
                    <Link href={`/agents/${row.id}`} className="block min-w-0 hover:underline">
                      <span className="block font-medium text-ink-primary">{row.name}</span>
                      {row.description ? (
                        <span className="block text-xs text-ink-muted" title={row.description}>
                          {truncate(row.description, 90)}
                        </span>
                      ) : null}
                    </Link>
                  ),
                },
                {
                  key: "status",
                  header: t("label.status"),
                  cell: (row) => (
                    <div className="flex flex-col gap-1">
                      <Pill tone={row.status === "active" ? "ok" : "neutral"}>
                        {humanise(row.status)}
                      </Pill>
                      <Pill tone={row.published_at ? "accent" : "warn"}>
                        {row.published_at ? t("agents.published") : t("agents.notPublished")}
                      </Pill>
                    </div>
                  ),
                },
                {
                  key: "template",
                  header: t("agents.template"),
                  cell: (row) => <span className="text-xs">{humanise(row.template)}</span>,
                },
                {
                  key: "direction",
                  header: t("label.direction"),
                  cell: (row) => <span className="text-xs">{humanise(row.direction)}</span>,
                },
                {
                  key: "languages",
                  header: t("label.languages"),
                  cell: (row) => (
                    <div className="flex flex-wrap gap-1">
                      <Pill tone="accent">{row.default_language}</Pill>
                      {row.supported_languages
                        .filter((code) => code !== row.default_language)
                        .map((code) => (
                          <Pill key={code}>{code}</Pill>
                        ))}
                    </div>
                  ),
                },
                {
                  key: "models",
                  header: t("agents.models"),
                  cell: (row) => (
                    <div className="space-y-0.5 font-mono text-[11px] text-ink-muted">
                      <div>llm: {row.llm_model_key ?? EMPTY}</div>
                      <div>stt: {row.stt_model_key ?? EMPTY}</div>
                      <div>tts: {row.tts_model_key ?? EMPTY}</div>
                    </div>
                  ),
                },
                {
                  key: "max_call",
                  header: t("calls.talkTime"),
                  align: "right",
                  className: "tabular",
                  cell: (row) => formatInteger(row.max_call_seconds, locale),
                },
                {
                  key: "updated",
                  header: t("label.updated"),
                  align: "right",
                  cell: (row) => (
                    <span className="text-xs">{formatDateTime(row.updated_at, locale)}</span>
                  ),
                },
              ]}
            />
          </CardBody>
        </Card>
      )}

      {templates.ok && templates.data.length > 0 ? (
        <Card className="mt-6">
          <CardBody>
            <p className="mb-3 text-[10px] font-semibold tracking-wider text-ink-muted uppercase">
              {t("agents.template")} — {formatInteger(templates.data.length, locale)}
            </p>
            <div className="flex flex-wrap gap-1.5">
              {templates.data.map((template) => (
                <Pill
                  key={template.key}
                  tone="neutral"
                  title={template.description}
                >
                  {template.name}
                </Pill>
              ))}
            </div>
          </CardBody>
        </Card>
      ) : null}
    </div>
  );
}
