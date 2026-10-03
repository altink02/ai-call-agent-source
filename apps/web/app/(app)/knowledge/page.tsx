import { Card, CardBody, DataTable, EmptyState, ErrorPanel, PageHeader, Pill } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import { formatDateTime, formatInteger } from "@/lib/format";
import type { KnowledgeBasePublic, Page } from "@/lib/types";

/**
 * Knowledge bases.
 *
 * The chunking columns (`chunk_size` / `chunk_overlap`) are shown because they are the two values
 * that most often explain a retrieval problem: an operator seeing poor answers needs to check
 * whether the chunk size is inappropriate for the documents, and that question should not require
 * opening the API.
 */
export default async function KnowledgePage() {
  const { api, t, locale } = await requireSession();

  const bases = await load<Page<KnowledgeBasePublic>>("/knowledge", api, { limit: 100 });

  return (
    <div>
      <PageHeader
        title={t("knowledge.title")}
        subtitle={t("knowledge.subtitle")}
        action={
          bases.ok ? (
            <Pill tone="neutral">
              {formatInteger(bases.data.total, locale)} {t("label.total").toLowerCase()}
            </Pill>
          ) : undefined
        }
      />

      {!bases.ok ? (
        <ErrorPanel
          title={t("state.error")}
          message={bases.message}
          status={bases.status}
          code={bases.code}
        />
      ) : (
        <Card>
          <CardBody className="px-0 py-0">
            <DataTable<KnowledgeBasePublic>
              getKey={(row) => row.id}
              rows={bases.data.items}
              empty={<EmptyState title={t("knowledge.empty")} hint={t("state.emptyHint")} />}
              columns={[
                {
                  key: "name",
                  header: t("knowledge.name"),
                  cell: (row) => (
                    <div className="min-w-0">
                      <span className="block font-medium text-ink-primary">{row.name}</span>
                      {row.description ? (
                        <span className="block text-xs text-ink-muted">{row.description}</span>
                      ) : null}
                    </div>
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
                  key: "language",
                  header: t("label.language"),
                  cell: (row) => <Pill tone="accent">{row.language}</Pill>,
                },
                {
                  key: "embedding",
                  header: t("knowledge.embedding"),
                  cell: (row) => (
                    <span className="font-mono text-[11px] text-ink-muted">
                      {row.embedding_model_key}
                    </span>
                  ),
                },
                {
                  key: "chunking",
                  header: t("knowledge.chunking"),
                  align: "right",
                  className: "tabular",
                  cell: (row) =>
                    `${formatInteger(row.chunk_size, locale)} / ${formatInteger(row.chunk_overlap, locale)}`,
                },
                {
                  key: "retrieval",
                  header: t("knowledge.retrieval"),
                  cell: (row) => (
                    <div className="flex flex-wrap gap-1">
                      <Pill tone="neutral">{row.retrieval_mode}</Pill>
                      <Pill tone="info">top-{formatInteger(row.top_k, locale)}</Pill>
                      <Pill tone={row.rerank_enabled ? "ok" : "neutral"}>
                        {t("knowledge.rerank")}
                      </Pill>
                    </div>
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
          </CardBody>
        </Card>
      )}
    </div>
  );
}
