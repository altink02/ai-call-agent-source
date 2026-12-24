"use client";

/**
 * Training Studio console (V2.2 Phase G).
 *
 * Honest by construction: the four method cards come from the API's
 * taxonomy (weight fine-tuning renders as "Not available in V2.2" — no
 * fake progress anywhere), dataset actions are Server Actions, and the
 * import box runs a dry validation before anything is appended. Audio
 * items must carry explicit authorization; exports reference recordings,
 * never embed them.
 */

import Link from "next/link";
import { useActionState, useMemo, useState } from "react";

import { Card, CardBody, CardHeader, EmptyState, ErrorPanel, Pill } from "@/components/ui";
import { translator, type Locale, type TranslationKey } from "@/lib/dictionaries";
import {
  appendItemsAction,
  compareRunsAction,
  createDatasetAction,
  exportVersionAction,
  snapshotVersionAction,
  validateImportAction,
  type CompareState,
  type TrainingFormState,
} from "@/app/actions/training";

export interface TaxonomyMethod {
  key: string;
  label: string;
  available: boolean;
  description: string;
  unavailable_reason?: string;
}

export interface TrainingDatasetRow {
  id: string;
  agent_id: string;
  name: string;
  description: string;
  variant: string;
  modality: string;
  split_seed: string;
  eval_ratio: number;
  status: string;
  item_count: number;
  eval_count: number;
  created_at: string | null;
}

interface TrainingDatasetDetail extends TrainingDatasetRow {
  items: {
    id: string;
    kind: string;
    split: string;
    customer_says: string;
    assistant_should_say: string;
    language: string;
    scenario: string;
    audio_authorized: boolean;
    recording_id: string | null;
  }[];
  versions: {
    version: number;
    checksum_sha256: string;
    split: Record<string, number>;
    notes: string;
    created_at: string | null;
  }[];
}

interface EvalRunRow {
  id: string;
  status: string;
  score: number | null;
  passed: number;
  failed: number;
  finished_at: string | null;
}

interface Props {
  locale: Locale;
  agentId: string;
  taxonomy: {
    methods: TaxonomyMethod[];
    variants: { key: string; languages: string[] }[];
    no_training_execution: string;
  };
  datasets: TrainingDatasetRow[];
  detail: TrainingDatasetDetail | null;
  detailError: string | null;
  runs: EvalRunRow[];
  selectedRunIds: { left: string | null; right: string | null };
}

const EMPTY_FORM: TrainingFormState = { error: null, ok: false };
const METHOD_TITLE_KEY: Record<string, TranslationKey | undefined> = {
  prompt_config: "training.methodPrompt",
  knowledge_retrieval: "training.methodKnowledge",
  approved_example_learning: "training.methodExamples",
  weight_fine_tuning: "training.methodFinetune",
};

export function TrainingConsole(props: Props) {
  const { locale, agentId, taxonomy, datasets, detail, detailError, runs, selectedRunIds } =
    props;
  const t = translator(locale);

  const [createState, createForm, createPending] = useActionState(
    createDatasetAction,
    EMPTY_FORM,
  );
  const [snapState, snapForm, snapPending] = useActionState(
    snapshotVersionAction,
    EMPTY_FORM,
  );
  const [validateState, validateForm, validatePending] = useActionState(
    validateImportAction,
    EMPTY_FORM,
  );
  const [appendState, appendForm, appendPending] = useActionState(
    appendItemsAction,
    EMPTY_FORM,
  );
  const [compareState, setCompareState] = useState<CompareState | null>(null);
  const [comparePending, setComparePending] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const methodKey = (m: TaxonomyMethod): TranslationKey =>
    METHOD_TITLE_KEY[m.key] ?? "training.methodPrompt";

  async function runCompare(formData: FormData) {
    const left = String(formData.get("left") ?? "");
    const right = String(formData.get("right") ?? "");
    setComparePending(true);
    try {
      setCompareState(await compareRunsAction(left, right));
    } finally {
      setComparePending(false);
    }
  }

  async function downloadExport(datasetId: string, version: number) {
    setExportError(null);
    const result = await exportVersionAction(datasetId, version);
    if (result.error || !result.content) {
      setExportError(result.error ?? "Export failed.");
      return;
    }
    const blob = new Blob([result.content], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = result.filename ?? `dataset-v${version}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const report = validateState.report ?? appendState.report ?? null;

  const runOptions = useMemo(
    () =>
      runs.map((r) => ({
        value: r.id,
        label: `${r.finished_at ?? r.status} · ${r.status} · score ${r.score ?? "—"}`,
      })),
    [runs],
  );

  return (
    <div className="space-y-6" data-testid="training-console">
      {/* 1 — honest method taxonomy */}
      <Card>
        <CardHeader title={t("training.methodsHeading")} />
        <CardBody className="space-y-3">
          <div className="grid gap-3 md:grid-cols-2">
            {taxonomy.methods.map((m) => (
              <div
                key={m.key}
                className="rounded-md border border-[var(--border)] p-3 space-y-2"
                data-testid={`method-${m.key}`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">{t(methodKey(m))}</span>
                  <Pill tone={m.available ? "ok" : "danger"}>
                    {m.available ? t("training.available") : t("training.notAvailable")}
                  </Pill>
                </div>
                <p className="text-sm text-[var(--fg-muted)]">{m.description}</p>
                {!m.available && m.unavailable_reason ? (
                  <p className="text-xs text-[var(--fg-muted)]" data-testid="finetune-reason">
                    {m.unavailable_reason}
                  </p>
                ) : null}
              </div>
            ))}
          </div>
          {taxonomy.no_training_execution ? (
            <p className="text-xs text-[var(--fg-muted)]" data-testid="no-training-execution">
              {taxonomy.no_training_execution}
            </p>
          ) : null}
        </CardBody>
      </Card>

      {/* 2 — create */}
      <Card>
        <CardHeader title={t("training.createHeading")} />
        <CardBody>
          <form action={createForm} className="grid gap-3 md:grid-cols-2">
            <input type="hidden" name="agent_id" value={agentId} />
            <label className="space-y-1 text-sm">
              <span>{t("training.name")}</span>
              <input
                name="name"
                required
                className="w-full rounded-md border border-[var(--border)] bg-transparent px-3 py-2"
              />
            </label>
            <label className="space-y-1 text-sm">
              <span>{t("training.variant")}</span>
              <select
                name="variant"
                required
                defaultValue="de"
                className="w-full rounded-md border border-[var(--border)] bg-transparent px-3 py-2"
              >
                {taxonomy.variants.map((v) => (
                  <option key={v.key} value={v.key}>
                    {v.key}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 text-sm">
              <span>{t("training.ratio")}</span>
              <input
                name="eval_ratio"
                type="number"
                min={0.05}
                max={0.9}
                step={0.05}
                defaultValue={0.2}
                className="w-full rounded-md border border-[var(--border)] bg-transparent px-3 py-2"
              />
            </label>
            <label className="space-y-1 text-sm">
              <span>{t("training.seed")}</span>
              <input
                name="split_seed"
                placeholder="auto"
                className="w-full rounded-md border border-[var(--border)] bg-transparent px-3 py-2"
              />
            </label>
            <div className="md:col-span-2 flex items-center gap-3">
              <button
                type="submit"
                disabled={createPending}
                className="rounded-md bg-[var(--accent)] px-4 py-2 text-sm font-medium text-white disabled:opacity-60"
              >
                {t("training.createAction")}
              </button>
              {createState.error ? (
                <ErrorPanel title={t("state.error")} message={createState.error} />
              ) : null}
              {createState.ok && createState.message ? (
                <span className="text-sm text-[var(--fg-muted)]">{createState.message}</span>
              ) : null}
            </div>
          </form>
        </CardBody>
      </Card>

      {/* 3 — datasets */}
      <Card>
        <CardHeader title={t("training.datasetsHeading")} />
        <CardBody className="space-y-4">
          {datasets.length === 0 ? (
            <EmptyState title={t("training.emptyDatasets")} />
          ) : (
            <ul className="divide-y divide-[var(--border)]" data-testid="dataset-list">
              {datasets.map((d) => (
                <li key={d.id} className="flex items-center justify-between gap-3 py-2">
                  <Link
                    href={`/agents/${agentId}/training?dataset=${d.id}`}
                    className="font-medium hover:underline"
                  >
                    {d.name}
                  </Link>
                  <span className="flex items-center gap-2 text-sm text-[var(--fg-muted)]">
                    <Pill>{d.variant}</Pill>
                    <Pill>{d.modality}</Pill>
                    <span data-testid="dataset-counts">
                      {d.item_count} · eval {d.eval_count}
                    </span>
                  </span>
                </li>
              ))}
            </ul>
          )}

          {detailError ? (
            <ErrorPanel title={t("state.error")} message={detailError} />
          ) : null}

          {detail ? (
            <div className="space-y-4" data-testid="dataset-detail">
              <h3 className="text-sm font-semibold">
                {t("training.itemsHeading")} — {detail.name}
              </h3>
              <ul className="space-y-1" data-testid="item-list">
                {detail.items.map((it) => (
                  <li key={it.id} className="flex items-start gap-2 text-sm">
                    <Pill tone={it.split === "eval" ? "warn" : "ok"}>
                      {it.split === "eval" ? t("training.splitEval") : t("training.splitTrain")}
                    </Pill>
                    {it.kind === "audio" ? <Pill tone="info">audio</Pill> : null}
                    <span>
                      <span className="text-[var(--fg-muted)]">→</span>{" "}
                      {it.customer_says || "…"} / {it.assistant_should_say || "…"}
                    </span>
                  </li>
                ))}
              </ul>
              <p className="text-xs text-[var(--fg-muted)]">{t("training.audioNote")}</p>

              {/* snapshot */}
              <form action={snapForm} className="flex flex-wrap items-end gap-3">
                <input type="hidden" name="dataset_id" value={detail.id} />
                <input type="hidden" name="agent_id" value={agentId} />
                <label className="space-y-1 text-sm">
                  <span>{t("training.snapshotHeading")}</span>
                  <input
                    name="notes"
                    className="rounded-md border border-[var(--border)] bg-transparent px-3 py-2"
                  />
                </label>
                <button
                  type="submit"
                  disabled={snapPending}
                  className="rounded-md bg-[var(--accent)] px-4 py-2 text-sm font-medium text-white disabled:opacity-60"
                >
                  {t("training.snapshotAction")}
                </button>
                {snapState.error ? (
                  <ErrorPanel title={t("state.error")} message={snapState.error} />
                ) : null}
                {snapState.ok && snapState.message ? (
                  <span className="text-sm text-[var(--fg-muted)]">{snapState.message}</span>
                ) : null}
              </form>

              {/* versions */}
              <div>
                <h4 className="text-sm font-semibold">{t("training.versionsHeading")}</h4>
                <ul className="mt-1 space-y-1" data-testid="version-list">
                  {detail.versions.map((v) => (
                    <li key={v.version} className="flex items-center gap-3 text-sm">
                      <Pill>v{v.version}</Pill>
                      <code className="text-xs text-[var(--fg-muted)]">
                        {v.checksum_sha256.slice(0, 12)}…
                      </code>
                      <span className="text-xs text-[var(--fg-muted)]">
                        train {v.split.train ?? 0} / eval {v.split.eval ?? 0}
                      </span>
                      <button
                        type="button"
                        onClick={() => void downloadExport(detail.id, v.version)}
                        className="rounded border border-[var(--border)] px-2 py-0.5 text-xs"
                      >
                        {t("training.exportAction")}
                      </button>
                    </li>
                  ))}
                </ul>
                {exportError ? (
                  <p className="mt-1 text-xs text-[var(--danger)]">{exportError}</p>
                ) : null}
              </div>

              {/* import: validate then append */}
              <div className="space-y-2">
                <h4 className="text-sm font-semibold">{t("training.importHeading")}</h4>
                <p className="text-xs text-[var(--fg-muted)]">{t("training.importHint")}</p>
                <div className="grid gap-3 md:grid-cols-2">
                  <form action={validateForm} className="space-y-2">
                    <input type="hidden" name="dataset_id" value={detail.id} />
                    <textarea
                      name="items"
                      rows={5}
                      required
                      placeholder='[{"kind":"text","customer_says":"…","assistant_should_say":"…"}]'
                      className="w-full rounded-md border border-[var(--border)] bg-transparent px-3 py-2 font-mono text-xs"
                    />
                    <button
                      type="submit"
                      disabled={validatePending}
                      className="rounded-md border border-[var(--border)] px-3 py-1.5 text-sm disabled:opacity-60"
                    >
                      {t("training.validateAction")}
                    </button>
                  </form>
                  <form action={appendForm} className="space-y-2">
                    <input type="hidden" name="dataset_id" value={detail.id} />
                    <input type="hidden" name="agent_id" value={agentId} />
                    <textarea
                      name="items"
                      rows={5}
                      required
                      placeholder='[{"kind":"text","customer_says":"…","assistant_should_say":"…"}]'
                      className="w-full rounded-md border border-[var(--border)] bg-transparent px-3 py-2 font-mono text-xs"
                    />
                    <button
                      type="submit"
                      disabled={appendPending}
                      className="rounded-md bg-[var(--accent)] px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                    >
                      {t("training.appendAction")}
                    </button>
                    {appendState.ok && appendState.message ? (
                      <span className="text-xs text-[var(--fg-muted)]">{appendState.message}</span>
                    ) : null}
                    {!appendState.ok && appendState.error ? (
                      <span className="text-xs text-[var(--danger)]">{appendState.error}</span>
                    ) : null}
                  </form>
                </div>
                {report ? (
                  <div className="rounded-md border border-[var(--border)] p-2 text-xs" data-testid="import-report">
                    <span>valid {report.counts.valid}</span> ·{" "}
                    <span>invalid {report.counts.invalid}</span> ·{" "}
                    <span>dupes {report.counts.duplicates}</span>
                    {report.invalid.slice(0, 5).map((i) => (
                      <div key={i.index} className="text-[var(--danger)]">
                        #{i.index}: {i.reason}
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            </div>
          ) : null}
        </CardBody>
      </Card>

      {/* 4 — compare */}
      <Card>
        <CardHeader title={t("training.compareHeading")} />
        <CardBody className="space-y-3">
          <form action={runCompare} className="flex flex-wrap items-end gap-3">
            <label className="space-y-1 text-sm">
              <span>Left</span>
              <select
                name="left"
                required
                defaultValue={selectedRunIds.left ?? ""}
                className="rounded-md border border-[var(--border)] bg-transparent px-3 py-2"
              >
                <option value="" disabled>
                  —
                </option>
                {runOptions.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 text-sm">
              <span>Right</span>
              <select
                name="right"
                required
                defaultValue={selectedRunIds.right ?? ""}
                className="rounded-md border border-[var(--border)] bg-transparent px-3 py-2"
              >
                <option value="" disabled>
                  —
                </option>
                {runOptions.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="submit"
              disabled={comparePending}
              className="rounded-md bg-[var(--accent)] px-4 py-2 text-sm font-medium text-white disabled:opacity-60"
            >
              {t("training.compareAction")}
            </button>
          </form>
          {compareState?.error ? (
            <ErrorPanel title={t("state.error")} message={compareState.error} />
          ) : null}
          {compareState?.comparison ? (
            <div className="space-y-2 text-sm" data-testid="compare-result">
              <div className="flex gap-4">
                <Pill>left mean {compareState.comparison.comparison.left_mean ?? "—"}</Pill>
                <Pill>right mean {compareState.comparison.comparison.right_mean ?? "—"}</Pill>
                <Pill>{compareState.comparison.comparison.case_count} cases</Pill>
              </div>
              <div className="grid gap-2 md:grid-cols-3">
                <div>
                  <strong>{t("training.compareRegressions")}</strong>
                  <ul data-testid="regressions">
                    {compareState.comparison.comparison.regressions.map((c) => (
                      <li key={c} className="text-[var(--danger)]">
                        {c}
                      </li>
                    ))}
                    {compareState.comparison.comparison.regressions.length === 0 ? (
                      <li className="text-[var(--fg-muted)]">—</li>
                    ) : null}
                  </ul>
                </div>
                <div>
                  <strong>{t("training.compareImprovements")}</strong>
                  <ul>
                    {compareState.comparison.comparison.improvements.map((c) => (
                      <li key={c}>{c}</li>
                    ))}
                    {compareState.comparison.comparison.improvements.length === 0 ? (
                      <li className="text-[var(--fg-muted)]">—</li>
                    ) : null}
                  </ul>
                </div>
                <div>
                  <strong>{t("training.compareUnchanged")}</strong>
                  <ul>
                    {compareState.comparison.comparison.unchanged.map((c) => (
                      <li key={c} className="text-[var(--fg-muted)]">
                        {c}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
              <p className="text-xs text-[var(--fg-muted)]">{compareState.comparison.note}</p>
            </div>
          ) : null}
        </CardBody>
      </Card>
    </div>
  );
}
