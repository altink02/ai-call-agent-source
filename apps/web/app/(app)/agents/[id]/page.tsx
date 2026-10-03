import { DeleteForm, PublishForm } from "@/app/(app)/agents/[id]/agent-actions";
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
  Pill,
  ShortId,
  StatCard,
} from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import { EMPTY, formatDateTime, formatDuration, formatInteger, humanise } from "@/lib/format";
import type { AgentDetail, AgentVersionPublic } from "@/lib/types";

/**
 * Agent detail: the configuration, the publish control, and the version history.
 *
 * The version history is the reason this page exists as its own route. Publishing snapshots the
 * configuration; calls run the published version, not the working copy. Without showing the
 * versions, an operator editing an agent has no way to tell whether their change is live.
 */
export default async function AgentDetailPage(props: PageProps<"/agents/[id]">) {
  const params = await props.params;
  const searchParams = await props.searchParams;
  const { api, t, locale } = await requireSession();

  const [agent, versions] = await Promise.all([
    load<AgentDetail>(`/agents/${params.id}`, api),
    load<AgentVersionPublic[]>(`/agents/${params.id}/versions`, api),
  ]);

  if (!agent.ok) {
    return (
      <div className="space-y-4">
        <LinkButton href="/agents">{t("action.back")}</LinkButton>
        <ErrorPanel
          title={t("state.error")}
          message={agent.message}
          status={agent.status}
          code={agent.code}
        />
      </div>
    );
  }

  const data = agent.data;
  const isPublished = data.current_version_id !== null;
  const justCreated = searchParams.created === "1";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <LinkButton href="/agents">{t("action.back")}</LinkButton>
        <h1 className="text-xl font-semibold tracking-tight text-ink-primary">{data.name}</h1>
        <Pill tone={isPublished ? "ok" : "warn"}>
          {isPublished ? t("agents.published") : t("agents.notPublished")}
        </Pill>
        <Pill tone="neutral">{humanise(data.direction)}</Pill>
        <Pill tone="accent">{data.template}</Pill>
      </div>

      {justCreated ? (
        <HonestyBanner
          title={t("form.created")}
          reasons={[t("agents.publishHint")]}
          tone="info"
        />
      ) : null}

      {!isPublished ? (
        <HonestyBanner title={t("agents.notPublished")} reasons={[t("agents.unpublishedWarning")]} tone="warn" />
      ) : null}

      <Grid columns={4}>
        <StatCard
          label={t("agents.defaultLanguage")}
          value={data.default_language.toUpperCase()}
          hint={data.supported_languages.join(" · ")}
        />
        <StatCard
          label={t("agents.version")}
          value={
            versions.ok && versions.data.length > 0
              ? formatInteger(Math.max(...versions.data.map((v) => v.version_number)), locale)
              : EMPTY
          }
          hint={`${formatInteger(versions.ok ? versions.data.length : 0, locale)} ${t("agents.versions").toLowerCase()}`}
        />
        <StatCard
          label={t("agents.maxCallSeconds")}
          value={formatDuration(data.max_call_seconds, locale)}
        />
        <StatCard
          label={t("agents.lastTested")}
          value={
            data.last_tested_at ? (
              formatDateTime(data.last_tested_at, locale)
            ) : (
              <span className="text-base text-warn">{t("agents.neverTested")}</span>
            )
          }
        />
      </Grid>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title={t("agents.publish")} subtitle={t("agents.publishHint")} />
          <CardBody>
            <PublishForm agentId={data.id} locale={locale} />
          </CardBody>
        </Card>

        <Card>
          <CardHeader title={t("agents.settings")} />
          <CardBody>
            <dl className="text-sm">
              <Row label={t("label.created")}>{formatDateTime(data.created_at, locale)}</Row>
              <Row label={t("label.updated")}>{formatDateTime(data.updated_at, locale)}</Row>
              <Row label={t("agents.timezone")}>{data.timezone}</Row>
              <Row label={t("agents.addressForm")}>{data.address_form}</Row>
              <Row label={t("agents.albanianVariant")}>{data.albanian_variant}</Row>
              <Row label={t("agents.languageSwitch")}>
                <Pill tone={data.language_switch_enabled ? "ok" : "neutral"}>
                  {data.language_switch_enabled ? t("label.yes") : t("label.no")}
                </Pill>
              </Row>
              <Row label={t("agents.disclosureRequired")}>
                <Pill tone={data.disclosure_required ? "ok" : "danger"}>
                  {data.disclosure_required ? t("label.yes") : t("label.no")}
                </Pill>
              </Row>
              <Row label={t("agents.recordingMode")}>{humanise(data.recording_mode)}</Row>
              <Row label={t("agents.temperature")}>
                <span className="tabular">{data.temperature}</span>
              </Row>
              <Row label={t("agents.responseStyle")}>{data.response_style}</Row>
              <Row label={t("agents.models")}>
                <span className="font-mono text-[11px]">
                  {data.llm_model_key ?? EMPTY} / {data.stt_model_key ?? EMPTY} /{" "}
                  {data.tts_model_key ?? EMPTY}
                </span>
              </Row>
              <Row label="ID">
                <ShortId value={data.id} />
              </Row>
            </dl>
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardHeader
          title={t("agents.greeting")}
          action={
            data.disclosure_required ? <Pill tone="info">AI disclosure</Pill> : undefined
          }
        />
        <CardBody>
          <p className="text-sm leading-relaxed whitespace-pre-wrap text-ink-secondary">
            {data.greeting || <span className="text-ink-muted">{t("label.none")}</span>}
          </p>
          {data.disclosure_text ? (
            <div className="mt-4 rounded-lg border border-line-subtle bg-surface-overlay px-3 py-2.5">
              <p className="text-[10px] font-semibold tracking-wide text-ink-muted uppercase">
                Disclosure
              </p>
              <p className="mt-1 text-xs leading-relaxed text-ink-secondary">
                {data.disclosure_text}
              </p>
            </div>
          ) : null}
        </CardBody>
      </Card>

      <Card>
        <CardHeader title={t("agents.prompt")} />
        <CardBody>
          <pre className="max-h-96 overflow-auto rounded-lg border border-line-subtle bg-surface-overlay p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-ink-secondary">
            {data.system_prompt || t("label.none")}
          </pre>
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title={t("agents.versions")}
          action={
            versions.ok ? (
              <Pill tone="neutral">{formatInteger(versions.data.length, locale)}</Pill>
            ) : undefined
          }
        />
        <CardBody className="px-0 py-0">
          {!versions.ok ? (
            <div className="p-5">
              <ErrorPanel
                title={t("state.error")}
                message={versions.message}
                status={versions.status}
                code={versions.code}
              />
            </div>
          ) : (
            <DataTable<AgentVersionPublic>
              getKey={(row) => row.id}
              rows={[...versions.data].sort((a, b) => b.version_number - a.version_number)}
              empty={<EmptyState title={t("agents.noVersions")} hint={t("agents.publishHint")} />}
              columns={[
                {
                  key: "version",
                  header: t("agents.version"),
                  cell: (row) => (
                    <span className="tabular font-medium text-ink-primary">
                      v{row.version_number}
                    </span>
                  ),
                },
                {
                  key: "label",
                  header: t("agents.label"),
                  cell: (row) => (row.label ? <Pill tone="accent">{row.label}</Pill> : null),
                },
                {
                  key: "live",
                  header: t("label.status"),
                  cell: (row) =>
                    row.is_published ? (
                      <Pill tone="ok">live</Pill>
                    ) : (
                      <Pill tone="neutral">superseded</Pill>
                    ),
                },
                {
                  key: "changelog",
                  header: t("agents.changelog"),
                  cell: (row) => <span className="text-xs">{row.changelog}</span>,
                },
                {
                  key: "hash",
                  header: t("agents.promptHash"),
                  cell: (row) => (
                    <span className="font-mono text-[11px] text-ink-muted" title={row.prompt_hash}>
                      {row.prompt_hash.slice(0, 10)}
                    </span>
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
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader title={t("agents.delete")} />
        <CardBody>
          <DeleteForm agentId={data.id} locale={locale} />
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
