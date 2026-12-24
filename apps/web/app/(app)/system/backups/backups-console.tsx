"use client";

/**
 * Owner backup & restore console (V2.2 Phase D).
 *
 * Everything here drives real endpoints through the same-origin
 * `/api/backups/*` proxy — no token in the browser, no invented data. The
 * restore button stays disabled until the exact confirmation token from the
 * preview is typed, and every failure is shown verbatim from the API.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { Card, CardBody, CardHeader, EmptyState, ErrorPanel, Pill } from "@/components/ui";
import { translator, type Locale } from "@/lib/dictionaries";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { AgentPublic } from "@/lib/types";

interface FileMeta {
  sha256: string;
  bytes: number;
}

interface BackupManifest {
  format?: string;
  format_version?: number;
  label?: string;
  created_at?: string;
  alembic_revision?: string | null;
  alembic_head?: string | null;
  snapshot_alembic_revision?: string | null;
  target_alembic_head?: string | null;
  row_counts?: Record<string, number>;
  files?: Record<string, FileMeta>;
  includes?: Record<string, unknown>;
}

interface ArchiveItem {
  name: string;
  bytes: number;
  created_at: number;
}

interface ValidateResult {
  ok: boolean;
  manifest?: BackupManifest;
  error?: string;
}

interface PreviewResult {
  manifest: BackupManifest;
  compatible: boolean;
  notes: string[];
  row_deltas: Record<string, { backup: number | null; current: number | null }>;
  confirmation_token: string;
}

interface RestoreResult {
  ok: boolean;
  tables_restored?: number;
  files_applied?: number;
  error?: string;
}

interface CreateResult {
  name: string;
  bytes: number;
  manifest: BackupManifest;
}

type Busy = "create" | "validate" | "preview" | "restore" | "export" | null;

async function callApi<T>(
  path: string,
  init?: RequestInit,
): Promise<{ ok: true; data: T } | { ok: false; message: string }> {
  let res: Response;
  try {
    res = await fetch(path, init);
  } catch {
    return { ok: false, message: "The API is not reachable. Is the local stack running?" };
  }
  let payload: unknown = null;
  try {
    payload = await res.json();
  } catch {
    payload = null;
  }
  const body = payload as
    | { error?: { message?: string }; detail?: { message?: string } }
    | null;
  if (!res.ok) {
    return {
      ok: false,
      message:
        body?.error?.message ??
        body?.detail?.message ??
        `Request failed (HTTP ${res.status}).`,
    };
  }
  return { ok: true, data: payload as T };
}

function manifestIncludes(manifest: BackupManifest): string {
  const includes = manifest.includes ?? {};
  return Object.entries(includes)
    .map(([key, value]) => `${key}=${String(value)}`)
    .join(" · ");
}

function ManifestView({
  manifest,
  locale,
  t,
}: {
  manifest: BackupManifest;
  locale: Locale;
  t: ReturnType<typeof translator>;
}) {
  const rows = Object.entries(manifest.row_counts ?? {})
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 15);
  const files = Object.entries(manifest.files ?? {}).slice(0, 15);
  const schema = manifest.snapshot_alembic_revision ?? manifest.alembic_revision ?? null;
  const head = manifest.target_alembic_head ?? manifest.alembic_head ?? null;

  return (
    <div className="space-y-3 rounded-lg border border-line-subtle bg-surface-overlay p-3">
      <div className="flex flex-wrap gap-2 text-xs">
        <Pill tone="accent">
          {t("backups.fmt")}: {manifest.format ?? "?"} v{manifest.format_version ?? "?"}
        </Pill>
        <Pill>
          {t("backups.schema")}: {schema ?? "—"}
        </Pill>
        <Pill>
          {t("backups.head")}: {head ?? "—"}
        </Pill>
        {manifest.created_at ? (
          <Pill>{formatDateTime(manifest.created_at, locale)}</Pill>
        ) : null}
      </div>
      {manifestIncludes(manifest) ? (
        <p className="text-xs text-ink-muted">
          <span className="font-medium text-ink-secondary">{t("backups.includes")}:</span>{" "}
          {manifestIncludes(manifest)}
        </p>
      ) : null}
      {rows.length > 0 ? (
        <div>
          <p className="mb-1 text-xs font-medium text-ink-secondary">
            {t("backups.rowCounts")}
          </p>
          <div className="grid grid-cols-2 gap-x-4 gap-y-0.5 font-mono text-[11px] text-ink-muted sm:grid-cols-3">
            {rows.map(([table, count]) => (
              <div key={table} className="truncate" title={table}>
                {table}: {count}
              </div>
            ))}
          </div>
          <p className="mt-1 text-[11px] text-ink-muted">{t("backups.rowsHint")}</p>
        </div>
      ) : null}
      {files.length > 0 ? (
        <div>
          <p className="mb-1 text-xs font-medium text-ink-secondary">
            {t("backups.filesSection")}
          </p>
          <div className="space-y-0.5 font-mono text-[11px] text-ink-muted">
            {files.map(([name, meta]) => (
              <div key={name} className="truncate" title={`${name} ${meta.sha256}`}>
                {name} · {meta.bytes} B · {meta.sha256.slice(0, 12)}…
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}

export function BackupsConsole({
  locale,
  isSuperadmin,
  agents,
}: {
  locale: Locale;
  isSuperadmin: boolean;
  agents: AgentPublic[];
}) {
  const t = translator(locale);
  const [busy, setBusy] = useState<Busy>(null);
  const [error, setError] = useState<string | null>(null);

  // create
  const [label, setLabel] = useState("");
  const [includeRecordings, setIncludeRecordings] = useState(false);
  const [created, setCreated] = useState<CreateResult | null>(null);

  // archive list
  const [archives, setArchives] = useState<ArchiveItem[]>([]);
  const [listLoaded, setListLoaded] = useState(false);

  // validate / restore
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [validated, setValidated] = useState<ValidateResult | null>(null);
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [token, setToken] = useState("");
  const [restoreResult, setRestoreResult] = useState<RestoreResult | null>(null);

  // agent export
  const [agentId, setAgentId] = useState("");

  const refreshArchives = useCallback(async () => {
    const result = await callApi<{ items: ArchiveItem[] }>("/api/backups");
    if (result.ok) {
      setArchives(result.data.items ?? []);
      setListLoaded(true);
    } else {
      setError(result.message);
    }
  }, []);

  useEffect(() => {
    if (isSuperadmin) void refreshArchives();
  }, [isSuperadmin, refreshArchives]);

  if (!isSuperadmin) {
    return (
      <Card>
        <CardBody>
          <EmptyState title={t("backups.notOwner")} />
        </CardBody>
      </Card>
    );
  }

  const run = async (kind: Busy, fn: () => Promise<void>) => {
    setBusy(kind);
    setError(null);
    try {
      await fn();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(null);
    }
  };

  const onCreate = () =>
    run("create", async () => {
      const result = await callApi<CreateResult>("/api/backups", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ include_recordings: includeRecordings, label }),
      });
      if (!result.ok) {
        setError(result.message);
        return;
      }
      setCreated(result.data);
      await refreshArchives();
    });

  const onValidate = () => {
    if (!file) return;
    return run("validate", async () => {
      const fd = new FormData();
      fd.append("file", file);
      const result = await callApi<ValidateResult>("/api/backups/validate", {
        method: "POST",
        body: fd,
      });
      if (!result.ok) {
        setError(result.message);
        return;
      }
      setValidated(result.data);
      setPreview(null);
      setRestoreResult(null);
      setToken("");
    });
  };

  const onPreview = () => {
    if (!file) return;
    return run("preview", async () => {
      const fd = new FormData();
      fd.append("file", file);
      const result = await callApi<PreviewResult>("/api/backups/restore/preview", {
        method: "POST",
        body: fd,
      });
      if (!result.ok) {
        setError(result.message);
        return;
      }
      setPreview(result.data);
      setValidated(null);
      setRestoreResult(null);
      setToken("");
    });
  };

  const onRestore = () => {
    if (!file || !preview || token !== preview.confirmation_token) return;
    return run("restore", async () => {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("confirmation", token);
      const result = await callApi<RestoreResult>("/api/backups/restore", {
        method: "POST",
        body: fd,
      });
      if (!result.ok) {
        setRestoreResult({ ok: false, error: result.message });
        setError(result.message);
        return;
      }
      setRestoreResult(result.data);
      setPreview(null);
      setToken("");
      await refreshArchives();
    });
  };

  const onExport = () => {
    if (!agentId) return;
    return run("export", async () => {
      const result = await callApi<Record<string, unknown>>("/api/backups/agent-export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ agent_id: agentId }),
      });
      if (!result.ok) {
        setError(result.message);
        return;
      }
      const blob = new Blob([JSON.stringify(result.data, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `agent-export-${agentId}.json`;
      a.click();
      URL.revokeObjectURL(url);
    });
  };

  const primaryButton =
    "rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50";
  const secondaryButton =
    "rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50";
  const inputClass =
    "rounded-md border border-line-subtle bg-surface px-2 py-1.5 text-sm text-ink-primary focus:border-accent focus:outline-none";

  const deltas = Object.entries(preview?.row_deltas ?? {});

  return (
    <div className="space-y-6">
      {error ? (
        <ErrorPanel title={t("backups.restoreFailed")} message={error} />
      ) : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title={t("backups.createSection")} />
          <CardBody className="space-y-3">
            <label className="block text-xs font-medium text-ink-secondary">
              {t("backups.createLabel")}
              <input
                className={`${inputClass} mt-1 w-full`}
                value={label}
                maxLength={40}
                onChange={(e) => setLabel(e.target.value)}
              />
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-secondary">
              <input
                type="checkbox"
                checked={includeRecordings}
                onChange={(e) => setIncludeRecordings(e.target.checked)}
              />
              {t("backups.createRecordings")}
            </label>
            <button
              type="button"
              className={primaryButton}
              disabled={busy !== null}
              onClick={onCreate}
            >
              {busy === "create" ? t("backups.creating") : t("backups.createAction")}
            </button>
            {created ? (
              <div className="space-y-2">
                <p className="text-xs text-ok">{t("backups.created")}</p>
                <p className="font-mono text-[11px] text-ink-muted">
                  {created.name} · {formatBytes(created.bytes, locale)}
                </p>
                <ManifestView manifest={created.manifest} locale={locale} t={t} />
                <a
                  className={secondaryButton}
                  href={`/api/backups/download?name=${encodeURIComponent(created.name)}`}
                >
                  {t("backups.download")}
                </a>
              </div>
            ) : null}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title={t("backups.archivesSection")} />
          <CardBody>
            {!listLoaded && archives.length === 0 ? (
              <p className="text-xs text-ink-muted">{t("backups.checking")}</p>
            ) : archives.length === 0 ? (
              <EmptyState title={t("backups.empty")} />
            ) : (
              <ul className="divide-y divide-line-subtle">
                {archives.map((item) => (
                  <li
                    key={item.name}
                    className="flex items-center justify-between gap-3 py-2"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-mono text-xs text-ink-primary">
                        {item.name}
                      </p>
                      <p className="text-[11px] text-ink-muted">
                        {formatBytes(item.bytes, locale)} ·{" "}
                        {formatDateTime(
                          new Date(item.created_at * 1000).toISOString(),
                          locale,
                        )}
                      </p>
                    </div>
                    <a
                      className={secondaryButton}
                      href={`/api/backups/download?name=${encodeURIComponent(item.name)}`}
                    >
                      {t("backups.download")}
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardHeader title={t("backups.checkSection")} />
        <CardBody className="space-y-4">
          <div className="flex flex-wrap items-center gap-3">
            <input
              ref={fileRef}
              type="file"
              accept=".zip,application/zip"
              className="text-xs text-ink-secondary"
              onChange={(e) => {
                setFile(e.target.files?.[0] ?? null);
                setValidated(null);
                setPreview(null);
                setRestoreResult(null);
                setToken("");
              }}
            />
            <button
              type="button"
              className={secondaryButton}
              disabled={!file || busy !== null}
              onClick={onValidate}
            >
              {busy === "validate" ? t("backups.checking") : t("backups.validate")}
            </button>
            <button
              type="button"
              className={secondaryButton}
              disabled={!file || busy !== null}
              onClick={onPreview}
            >
              {busy === "preview" ? t("backups.checking") : t("backups.preview")}
            </button>
          </div>

          {validated ? (
            validated.ok && validated.manifest ? (
              <div className="space-y-2">
                <Pill tone="ok">{t("backups.compatible")}</Pill>
                <ManifestView manifest={validated.manifest} locale={locale} t={t} />
              </div>
            ) : (
              <ErrorPanel
                title={t("backups.invalid")}
                message={validated.error ?? t("backups.error")}
              />
            )
          ) : null}

          {preview ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <Pill tone={preview.compatible ? "ok" : "danger"}>
                  {preview.compatible
                    ? t("backups.compatible")
                    : t("backups.incompatible")}
                </Pill>
                {preview.notes.map((note) => (
                  <span key={note} className="text-[11px] text-ink-muted">
                    {note}
                  </span>
                ))}
              </div>
              <ManifestView manifest={preview.manifest} locale={locale} t={t} />

              <div>
                <p className="mb-1 text-xs font-medium text-ink-secondary">
                  {t("backups.deltas")}
                </p>
                {deltas.length === 0 ? (
                  <p className="text-xs text-ink-muted">{t("backups.deltasEmpty")}</p>
                ) : (
                  <table className="w-full text-left text-[11px]">
                    <thead>
                      <tr className="text-ink-muted">
                        <th className="py-0.5 pr-4 font-medium">{t("backups.colTable")}</th>
                        <th className="py-0.5 pr-4 font-medium">
                          {t("backups.colCurrent")}
                        </th>
                        <th className="py-0.5 font-medium">
                          {t("backups.colArchived")}
                        </th>
                      </tr>
                    </thead>
                    <tbody className="font-mono">
                      {deltas.slice(0, 20).map(([table, delta]) => (
                        <tr key={table} className="border-t border-line-subtle">
                          <td className="py-0.5 pr-4 text-ink-secondary">{table}</td>
                          <td className="py-0.5 pr-4 text-ink-muted">
                            {delta.current ?? "—"}
                          </td>
                          <td className="py-0.5 text-ink-muted">
                            {delta.backup ?? "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>

              <div className="rounded-lg border border-warn/40 bg-warn-soft p-3">
                <p className="text-xs font-medium text-ink-primary">
                  {t("backups.confirmSection")}
                </p>
                <p className="mt-1 text-[11px] text-ink-secondary">
                  {t("backups.confirmHint")}
                </p>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <input
                    className={`${inputClass} w-72 font-mono`}
                    placeholder={t("backups.confirmPlaceholder")}
                    value={token}
                    onChange={(e) => setToken(e.target.value)}
                  />
                  <button
                    type="button"
                    className={primaryButton}
                    disabled={
                      busy !== null || token !== preview.confirmation_token
                    }
                    onClick={onRestore}
                  >
                    {busy === "restore"
                      ? t("backups.restoring")
                      : t("backups.confirmAction")}
                  </button>
                </div>
                <p className="mt-2 text-[11px] text-ink-muted">
                  {t("backups.rollbackNote")}
                </p>
              </div>
            </div>
          ) : null}

          {restoreResult ? (
            restoreResult.ok ? (
              <p className="text-xs text-ok">
                {t("backups.restoreOk")} ({restoreResult.tables_restored ?? 0}{" "}
                {t("backups.colTable").toLowerCase()}, {restoreResult.files_applied ?? 0}{" "}
                files)
              </p>
            ) : (
              <ErrorPanel
                title={t("backups.restoreFailed")}
                message={restoreResult.error ?? t("backups.error")}
              />
            )
          ) : null}
        </CardBody>
      </Card>

      <Card>
        <CardHeader title={t("backups.agentSection")} />
        <CardBody className="space-y-3">
          <p className="text-xs text-ink-muted">{t("backups.agentHint")}</p>
          <div className="flex flex-wrap items-center gap-3">
            <select
              className={inputClass}
              value={agentId}
              onChange={(e) => setAgentId(e.target.value)}
            >
              <option value="">{t("backups.agentSelect")}</option>
              {agents.map((agent) => (
                <option key={agent.id} value={agent.id}>
                  {agent.name}
                </option>
              ))}
            </select>
            <button
              type="button"
              className={secondaryButton}
              disabled={!agentId || busy !== null}
              onClick={onExport}
            >
              {busy === "export" ? t("backups.checking") : t("backups.agentExport")}
            </button>
          </div>
        </CardBody>
      </Card>
    </div>
  );
}
