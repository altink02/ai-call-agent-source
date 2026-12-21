import Link from "next/link";

import {
  Card,
  CardBody,
  CardHeader,
  DataTable,
  EmptyState,
  PageHeader,
  Pill,
  StatCard,
  Grid,
} from "@/components/ui";
import { requireSession } from "@/lib/context";
import { EMPTY } from "@/lib/format";
import {
  MATRIX_COMMAND,
  MATRIX_COMMIT,
  MATRIX_SNAPSHOT_DATE,
  MATRIX_SUMMARY,
  MODULE_EVIDENCE,
  type ModuleStatus,
} from "@/lib/module-verification";

const STATUS_TONE: Record<ModuleStatus, "ok" | "danger" | "warn" | "neutral"> = {
  PASS: "ok",
  FAIL: "danger",
  BLOCKED: "warn",
  NOT_RUN: "neutral",
  SKIPPED: "neutral",
  DISABLED: "neutral",
};

const STATUS_ORDER: ModuleStatus[] = [
  "PASS",
  "FAIL",
  "BLOCKED",
  "NOT_RUN",
  "SKIPPED",
  "DISABLED",
];

/**
 * UI evidence view for the module verification matrix (master prompt §20).
 *
 * Renders the same snapshot as `docs/MODULE_VERIFICATION_MATRIX.md`: every row
 * keeps its status, the command behind it and its blocker — including the
 * BLOCKED WhatsApp gates. Nothing here is computed from live test results, so
 * the page states its snapshot date and the primary command instead of implying
 * real-time verification.
 */
export default async function EvidencePage() {
  const { t, locale } = await requireSession();

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("evidence.title")}
        subtitle={t("evidence.subtitle")}
        action={
          <Link
            href="/system"
            className="rounded-md border border-line-strong px-3 py-1.5 text-sm text-ink-secondary hover:bg-surface-overlay"
          >
            {t("evidence.back")}
          </Link>
        }
      />

      <Card>
        <CardHeader title={t("evidence.generated")} />
        <CardBody>
          <Grid columns={4}>
            {STATUS_ORDER.map((status) => (
              <StatCard
                key={status}
                label={status}
                value={MATRIX_SUMMARY[status].toLocaleString(locale)}
                tone={STATUS_TONE[status]}
              />
            ))}
          </Grid>
          <dl className="mt-4 space-y-1 text-sm text-ink-secondary">
            <div className="flex flex-wrap gap-x-3">
              <dt className="font-medium">{t("evidence.command")}:</dt>
              <dd className="tabular">{MATRIX_COMMAND}</dd>
            </div>
            <div className="flex flex-wrap gap-x-3">
              <dt className="font-medium">{t("evidence.commit")}</dt>
              <dd className="tabular">{MATRIX_COMMIT}</dd>
            </div>
            <div className="flex flex-wrap gap-x-3">
              <dt className="font-medium">{t("evidence.generated")}:</dt>
              <dd className="tabular">{MATRIX_SNAPSHOT_DATE}</dd>
            </div>
          </dl>
        </CardBody>
      </Card>

      <Card>
        <CardHeader title={t("evidence.rows")} />
        <CardBody>
          <DataTable
            rows={MODULE_EVIDENCE}
            getKey={(row) => row.id}
            empty={<EmptyState title={t("state.empty")} />}
            columns={[
              {
                key: "id",
                header: "#",
                cell: (row) => <span className="tabular text-ink-tertiary">{row.id}</span>,
                className: "w-12",
              },
              {
                key: "module",
                header: t("evidence.module"),
                cell: (row) => <span className="text-ink-primary">{row.module}</span>,
              },
              {
                key: "status",
                header: t("label.status"),
                cell: (row) => (
                  <Pill tone={STATUS_TONE[row.status]}>{row.status}</Pill>
                ),
              },
              {
                key: "command",
                header: t("evidence.command"),
                cell: (row) =>
                  row.command ? (
                    <code className="text-xs text-ink-secondary">{row.command}</code>
                  ) : (
                    EMPTY
                  ),
              },
              {
                key: "evidence",
                header: t("evidence.evidence"),
                cell: (row) =>
                  row.evidence ? (
                    <span className="text-xs text-ink-secondary">{row.evidence}</span>
                  ) : (
                    EMPTY
                  ),
              },
              {
                key: "note",
                header: t("evidence.gap"),
                cell: (row) =>
                  row.note ? (
                    <span className="text-xs text-warn">{row.note}</span>
                  ) : (
                    EMPTY
                  ),
              },
            ]}
          />
        </CardBody>
      </Card>
    </div>
  );
}
