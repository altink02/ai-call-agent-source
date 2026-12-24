import {
  Card,
  CardBody,
  CardHeader,
  HonestyBanner,
  Pill,
} from "@/components/ui";
import type { Translator } from "@/lib/dictionaries";

/**
 * Model manifest summary (V2.2 Phase E) — server-rendered, read-only.
 *
 * The full document comes from `GET /system/model-manifest` (superadmin);
 * this card shows the four questions an owner actually asks: what profile
 * am I on, where does data flow, what is actually reachable, and what runs
 * if the primary LLM route fails. Every value is the API's own wording —
 * nothing here is recomputed in the browser.
 */

export interface ManifestEntry {
  role: string;
  route: string;
  provider: string;
  logical_id?: string | null;
  is_fallback?: boolean;
  data_flow: "local" | "remote-authorized" | "remote-blocked";
  configured_location?: string | null;
  location_class?: string | null;
  availability: {
    reachable?: boolean | null;
    http_status?: number | null;
    latency_ms?: number | null;
    files_present?: boolean;
    detail?: string;
  };
  license?: string | null;
  commercial_allowed?: boolean | null;
}

export interface ModelManifestView {
  generated_at: string;
  runtime_profile: {
    configured: string;
    effective: string;
    host_os: string;
    gpu_count: number;
  };
  authorization: { external_ai_flag: boolean; statement: string };
  entries: ManifestEntry[];
  fallback_chains: Record<
    string,
    { route: string; priority: number; is_fallback: boolean }[]
  >;
  warnings: string[];
}

function flowPill(entry: ManifestEntry, t: Translator) {
  if (entry.data_flow === "local") {
    return <Pill tone="ok">{t("manifest.flowLocal")}</Pill>;
  }
  if (entry.data_flow === "remote-authorized") {
    return <Pill tone="warn">{t("manifest.flowAuthorized")}</Pill>;
  }
  return <Pill tone="danger">{t("manifest.flowBlocked")}</Pill>;
}

function availabilityPill(entry: ManifestEntry, t: Translator) {
  const { availability } = entry;
  if (availability.files_present === true) {
    return <Pill tone="ok">{t("manifest.availFiles")}</Pill>;
  }
  if (availability.files_present === false) {
    return <Pill tone="warn">{t("manifest.availMissing")}</Pill>;
  }
  if (availability.reachable === true) {
    return (
      <Pill tone="ok" title={availability.detail}>
        {t("manifest.availUp")}
        {availability.latency_ms != null ? ` · ${availability.latency_ms} ms` : ""}
      </Pill>
    );
  }
  if (availability.reachable === false) {
    return (
      <Pill tone="danger" title={availability.detail}>
        {t("manifest.availDown")}
      </Pill>
    );
  }
  return (
    <Pill tone="neutral" title={availability.detail}>
      {t("manifest.availNone")}
    </Pill>
  );
}

export function ModelManifestCard({
  manifest,
  t,
}: {
  manifest: ModelManifestView;
  t: Translator;
}) {
  const profile = manifest.runtime_profile;
  const llmChain = manifest.fallback_chains.llm ?? [];
  const chainText = llmChain.map((r) => r.route).join(" → ") || "—";
  const scriptedLast =
    llmChain.length > 0 && llmChain[llmChain.length - 1].route === "scripted";

  return (
    <Card>
      <CardHeader
        title={t("manifest.title")}
        action={<Pill tone="accent">{profile.effective}</Pill>}
      />
      <CardBody className="space-y-4">
        <p className="text-xs text-ink-muted">{t("manifest.hint")}</p>

        <div className="flex flex-wrap gap-2 text-xs">
          <Pill>
            {t("manifest.configured")}: {profile.configured}
          </Pill>
          <Pill>
            {t("manifest.effective")}: {profile.effective}
          </Pill>
          <Pill>
            {profile.host_os} · GPU {profile.gpu_count}
          </Pill>
          <Pill tone={manifest.authorization.external_ai_flag ? "warn" : "ok"}>
            external_ai: {manifest.authorization.external_ai_flag ? "ON" : "OFF"}
          </Pill>
        </div>

        <div className="rounded-lg border border-line-subtle bg-surface-overlay p-3">
          <p className="text-xs font-medium text-ink-secondary">
            {t("manifest.dataFlow")}
          </p>
          <p className="mt-1 text-xs text-ink-secondary">
            {manifest.authorization.statement}
          </p>
        </div>

        {manifest.warnings.length > 0 ? (
          <HonestyBanner
            title={t("manifest.warnings")}
            reasons={manifest.warnings}
            tone="warn"
          />
        ) : null}

        <div>
          <p className="mb-1 text-xs font-medium text-ink-secondary">
            {t("manifest.availability")}
          </p>
          <ul className="divide-y divide-line-subtle">
            {manifest.entries.map((entry) => (
              <li
                key={`${entry.role}:${entry.route}`}
                className="flex flex-wrap items-center gap-2 py-1.5 text-xs"
              >
                <span className="w-10 shrink-0 font-mono text-ink-muted">
                  {entry.role}
                </span>
                <span
                  className="min-w-0 flex-1 truncate font-medium text-ink-primary"
                  title={`${entry.route} · ${entry.provider}`}
                >
                  {entry.route}
                </span>
                {entry.license ? (
                  <span
                    className="max-w-40 truncate text-[11px] text-ink-muted"
                    title={entry.license}
                  >
                    {entry.license}
                  </span>
                ) : null}
                <span className="text-[11px] text-ink-muted">
                  {entry.configured_location ?? "—"}
                </span>
                {flowPill(entry, t)}
                {availabilityPill(entry, t)}
              </li>
            ))}
          </ul>
        </div>

        <div>
          <p className="mb-1 text-xs font-medium text-ink-secondary">
            {t("manifest.chain")}
          </p>
          <p
            className={`font-mono text-[11px] ${scriptedLast ? "text-warn" : "text-ink-muted"}`}
            title={chainText}
          >
            {chainText}
          </p>
        </div>

        <p className="text-[11px] text-ink-muted">
          {t("manifest.generated")}: {manifest.generated_at}
        </p>
      </CardBody>
    </Card>
  );
}
