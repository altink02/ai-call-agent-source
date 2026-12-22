"use client";

/**
 * Model Manager (Phase 2).
 *
 * Three honesty rules the whole component is built around:
 *
 * 1. **Connection ≠ inference.** "Test connection" is an HTTP ping; "Test model"
 *    performs a real generation. The status pill only says "verified" when the
 *    API recorded a genuine `last_inference` success.
 * 2. **Nothing downloads itself.** The guide block prints the exact commands
 *    the owner runs in their own terminal — the platform never pulls weights.
 * 3. **Failures are shown verbatim.** A refused endpoint, an unreachable
 *    runtime and an empty model list each get their own plain-language state;
 *    none of them is softened into a green light.
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { Card, CardBody, CardHeader, Pill } from "@/components/ui";
import { inputClass, labelClass } from "@/components/form-controls";
import { type Locale, translator } from "@/lib/dictionaries";
import type { ProviderConfigPublic } from "@/lib/types";

import {
  type DiscoveredModel,
  type InferenceTestResult,
  type ProviderModelsResult,
  discoverModelsAction,
  inferenceTestAction,
  patchProviderAction,
  testProviderConnectionAction,
} from "@/app/actions/providers";

type Tone = "ok" | "warn" | "danger" | "accent" | "info" | "neutral";

interface StateView {
  key: string;
  tone: Tone;
}

/**
 * Honest state machine. Order matters: a recorded inference beats a health
 * check, a health failure beats everything else.
 */
function deriveState(p: ProviderConfigPublic): StateView {
  if (!p.enabled) return { key: "models.state.notConfigured", tone: "neutral" };

  const inference = p.last_inference as { ok?: boolean } | null | undefined;
  if (p.last_inference_at && inference?.ok === true) {
    return { key: "models.state.verified", tone: "ok" };
  }
  if (p.last_inference_at && inference?.ok === false) {
    return { key: "models.state.failed", tone: "danger" };
  }

  const healthBad =
    p.last_health_state === "error" ||
    p.last_health_state === "failed" ||
    p.last_health_state === "unhealthy";
  if (healthBad) return { key: "models.state.unavailable", tone: "danger" };

  const healthOk = p.last_health_state === "ok";
  if (healthOk && !p.default_model) {
    return { key: "models.state.noModel", tone: "warn" };
  }
  if (healthOk && p.default_model) {
    return { key: "models.state.untested", tone: "warn" };
  }
  // No health result yet — "connected" would be a claim we cannot make.
  return { key: "models.state.notConfigured", tone: "neutral" };
}

function fmtSize(bytes: number | null): string | null {
  if (!bytes || bytes <= 0) return null;
  const gb = bytes / 1e9;
  if (gb >= 1) return `${gb.toFixed(1)} GB`;
  return `${Math.round(bytes / 1e6)} MB`;
}

function fmtTime(iso: string | null, locale: Locale): string | null {
  if (!iso) return null;
  try {
    return new Date(iso).toLocaleString(locale === "sq" ? "sq-AL" : locale === "de" ? "de-DE" : "en-GB");
  } catch {
    return iso;
  }
}

export function ModelsManager({
  providers,
  locale,
}: {
  providers: ProviderConfigPublic[];
  locale: Locale;
}) {
  const t = translator(locale);
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  if (providers.length === 0) {
    return (
      <Card>
        <CardBody>
          <p className="text-sm text-ink-secondary">{t("models.noLlm")}</p>
          <Link
            href="/providers"
            className="mt-3 inline-block text-xs font-medium text-accent hover:underline"
          >
            → {t("settings.providers")}
          </Link>
        </CardBody>
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      {providers.map((p) => (
        <ProviderCard
          key={p.id}
          provider={p}
          locale={locale}
          pending={pending}
          onDone={() => router.refresh()}
          run={startTransition}
        />
      ))}

      <Card>
        <CardHeader title={t("models.guide")} subtitle={t("models.guideNoAuto")} />
        <CardBody className="space-y-3">
          <div className="rounded-lg border border-line-subtle bg-surface-overlay p-3">
            <p className="text-xs leading-relaxed text-ink-secondary">
              <span className="font-semibold text-ink-primary">Ollama</span> —{" "}
              {t("models.guideOllama")}
            </p>
            <pre className="mt-2 overflow-x-auto font-mono text-[11px] text-ink-muted">
{`ollama pull qwen3:1.7b      # small multilingual default
ollama pull qwen3:4b        # stronger, still CPU-viable`}
            </pre>
          </div>
          <div className="rounded-lg border border-line-subtle bg-surface-overlay p-3">
            <p className="text-xs leading-relaxed text-ink-secondary">
              <span className="font-semibold text-ink-primary">llama.cpp</span> —{" "}
              {t("models.guideLlama")}
            </p>
            <pre className="mt-2 overflow-x-auto font-mono text-[11px] text-ink-muted">
{`llama-server -m qwen3-1.7b-q4_k_m.gguf --port 8080 --host 127.0.0.1`}
            </pre>
          </div>
          <p className="text-[11px] leading-relaxed text-ink-muted">{t("models.envHint")}</p>
        </CardBody>
      </Card>
    </div>
  );
}

type Runner = (fn: () => Promise<void>) => void;

function ProviderCard({
  provider,
  locale,
  pending,
  run,
  onDone,
}: {
  provider: ProviderConfigPublic;
  locale: Locale;
  pending: boolean;
  run: Runner;
  onDone: () => void;
}) {
  const t = translator(locale);
  const state = deriveState(provider);

  const [endpoint, setEndpoint] = useState(provider.base_url ?? "");
  const [model, setModel] = useState(provider.default_model ?? "");
  const [contextLength, setContextLength] = useState(
    String((provider.extra as { context_length?: number })?.context_length ?? ""),
  );
  const [notice, setNotice] = useState<{ tone: Tone; text: string } | null>(null);
  const [discovery, setDiscovery] = useState<ProviderModelsResult | null>(null);
  const [inference, setInference] = useState<InferenceTestResult | null>(null);
  const [testPrompt, setTestPrompt] = useState("Reply with the single word: ready");
  const [testing, setTesting] = useState(false);

  const say = (tone: Tone, text: string) => setNotice({ tone, text });

  const saveEndpoint = () =>
    run(async () => {
      const result = await patchProviderAction(provider.id, { base_url: endpoint.trim() });
      if (!result.ok) say("danger", result.error ?? "Error");
      else say("ok", t("studio.saved"));
      onDone();
    });

  const saveContext = () =>
    run(async () => {
      const value = Number(contextLength);
      const extra = { ...(provider.extra ?? {}) } as Record<string, unknown>;
      if (contextLength.trim() && Number.isFinite(value) && value > 0) {
        extra.context_length = Math.round(value);
      } else {
        delete extra.context_length;
      }
      const result = await patchProviderAction(provider.id, { extra });
      if (!result.ok) say("danger", result.error ?? "Error");
      else say("ok", t("studio.saved"));
      onDone();
    });

  const saveModel = () =>
    run(async () => {
      const result = await patchProviderAction(provider.id, {
        default_model: model.trim() || null,
      });
      if (!result.ok) say("danger", result.error ?? "Error");
      else say("ok", t("studio.saved"));
      onDone();
    });

  const testConnection = () =>
    run(async () => {
      const result = await testProviderConnectionAction(provider.id);
      if (!result.ok) say("danger", result.error ?? "Error");
      else if (result.ok_state) say("ok", t("models.connectionOk"));
      else say("danger", `${t("models.connectionFail")} ${result.detail ?? ""}`.trim());
      onDone();
    });

  const discover = () =>
    run(async () => {
      setDiscovery(null);
      const result = await discoverModelsAction(provider.id);
      if (!result.ok || !result.result) {
        say("danger", result.error ?? t("models.discoveryFailed"));
        return;
      }
      setDiscovery(result.result);
      if (result.result.discovery === "failed") {
        say("danger", result.result.detail ?? t("models.discoveryFailed"));
      } else {
        setNotice(null);
      }
    });

  const runInference = () =>
    run(async () => {
      setTesting(true);
      setInference(null);
      try {
        const result = await inferenceTestAction(
          provider.id,
          testPrompt,
          model.trim() || undefined,
        );
        if (!result.ok || !result.result) {
          say("danger", result.error ?? t("models.inferenceFail"));
          return;
        }
        setInference(result.result);
        if (result.result.ok) say("ok", t("models.inferenceOk"));
        else say("danger", `${t("models.inferenceFail")} ${result.result.detail ?? ""}`.trim());
        onDone();
      } finally {
        setTesting(false);
      }
    });

  // "Model not installed" — only claimable from a fresh, successful discovery.
  const selectedMissingFromDiscovery =
    discovery?.discovery === "ok" &&
    discovery.models.length > 0 &&
    model.trim() !== "" &&
    !discovery.models.some((m) => m.id === model.trim());

  const healthAt = fmtTime(provider.last_health_at, locale);
  const inferenceAt = fmtTime(provider.last_inference_at, locale);
  const inferenceRecord = provider.last_inference as
    | { latency_ms?: number; model?: string; detail?: string }
    | null
    | undefined;

  return (
    <Card>
      <CardHeader
        title={provider.display_name}
        subtitle={`${provider.provider_type} · ${provider.is_local ? "local" : "external"}`}
        action={
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone={state.tone}>{t(state.key as Parameters<typeof t>[0])}</Pill>
            {selectedMissingFromDiscovery ? (
              <Pill tone="danger">{t("models.state.unavailable")}</Pill>
            ) : null}
          </div>
        }
      />
      <CardBody className="space-y-4">
        {notice ? (
          <p
            className={`rounded-lg border px-3 py-2 text-xs ${
              notice.tone === "ok"
                ? "border-ok/40 bg-ok/10 text-ok"
                : notice.tone === "danger"
                  ? "border-danger/40 bg-danger/10 text-danger"
                  : "border-line-subtle bg-surface-overlay text-ink-secondary"
            }`}
          >
            {notice.text}
          </p>
        ) : null}

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label className={labelClass} htmlFor={`endpoint-${provider.id}`}>
              {t("models.endpoint")}
            </label>
            <div className="flex gap-2">
              <input
                id={`endpoint-${provider.id}`}
                className={inputClass}
                value={endpoint}
                onChange={(e) => setEndpoint(e.target.value)}
                placeholder="http://127.0.0.1:11434/v1"
                spellCheck={false}
              />
              <button
                type="button"
                onClick={saveEndpoint}
                disabled={pending}
                className="shrink-0 rounded-md border border-line-strong bg-surface-overlay px-3 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
              >
                {t("models.saveEndpoint")}
              </button>
            </div>
          </div>

          <div>
            <label className={labelClass} htmlFor={`model-${provider.id}`}>
              {t("models.manualModel")}
            </label>
            <div className="flex gap-2">
              <input
                id={`model-${provider.id}`}
                className={inputClass}
                value={model}
                onChange={(e) => setModel(e.target.value)}
                placeholder="qwen3-1.7b-q4_k_m"
                spellCheck={false}
              />
              <button
                type="button"
                onClick={saveModel}
                disabled={pending}
                className="shrink-0 rounded-md border border-line-strong bg-surface-overlay px-3 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
              >
                {t("models.saveModel")}
              </button>
            </div>
            <p className="mt-1 text-[11px] text-ink-muted">{t("models.hintSaveModel")}</p>
          </div>

          <div>
            <label className={labelClass} htmlFor={`ctx-${provider.id}`}>
              {t("models.contextLength")}
            </label>
            <div className="flex gap-2">
              <input
                id={`ctx-${provider.id}`}
                type="number"
                min={256}
                step={256}
                className={inputClass}
                value={contextLength}
                onChange={(e) => setContextLength(e.target.value)}
                placeholder="4096"
                spellCheck={false}
              />
              <button
                type="button"
                onClick={saveContext}
                disabled={pending}
                className="shrink-0 rounded-md border border-line-strong bg-surface-overlay px-3 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
              >
                {t("models.saveContext")}
              </button>
            </div>
            <p className="mt-1 text-[11px] text-ink-muted">{t("models.contextHint")}</p>
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={testConnection}
            disabled={pending}
            className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
          >
            {t("models.testConnection")}
          </button>
          <button
            type="button"
            onClick={discover}
            disabled={pending}
            className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
          >
            {t("models.discover")}
          </button>
          <button
            type="button"
            onClick={runInference}
            disabled={pending || testing}
            className="rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
          >
            {testing ? t("models.inferenceRunning") : t("models.testModel")}
          </button>
        </div>

        <div className="grid grid-cols-1 gap-3 text-xs md:grid-cols-2">
          <div>
            <span className="text-ink-muted">{t("models.lastHealth")}: </span>
            <span className="text-ink-secondary">
              {healthAt ?? t("models.never")}
              {provider.last_health_detail ? ` — ${provider.last_health_detail}` : ""}
            </span>
          </div>
          <div>
            <span className="text-ink-muted">{t("models.lastInference")}: </span>
            <span className="text-ink-secondary">
              {inferenceAt
                ? `${inferenceAt}${inferenceRecord?.latency_ms ? ` · ${Math.round(inferenceRecord.latency_ms)} ms` : ""}`
                : t("models.never")}
            </span>
          </div>
        </div>

        {inference ? (
          <div className="rounded-lg border border-line-subtle bg-surface-overlay p-3 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={inference.ok ? "ok" : "danger"}>
                {inference.ok ? t("models.inferenceOk") : t("models.inferenceFail")}
              </Pill>
              <span className="font-mono text-ink-muted">{inference.model ?? ""}</span>
              {inference.latency_ms != null ? (
                <span className="text-ink-muted">{Math.round(inference.latency_ms)} ms</span>
              ) : null}
              {inference.simulated ? <Pill tone="warn">{t("playground.sourceSimulated")}</Pill> : null}
            </div>
            {inference.reply_preview ? (
              <p className="mt-2 whitespace-pre-wrap text-ink-secondary">
                “{inference.reply_preview}”
              </p>
            ) : null}
            {!inference.ok && inference.detail ? (
              <p className="mt-2 text-danger">{inference.detail}</p>
            ) : null}
          </div>
        ) : null}

        {discovery ? (
          <div className="rounded-lg border border-line-subtle bg-surface-overlay p-3">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <Pill
                tone={
                  discovery.discovery === "ok"
                    ? "ok"
                    : discovery.discovery === "unsupported"
                      ? "warn"
                      : "danger"
                }
              >
                {discovery.discovery === "ok"
                  ? `${discovery.models.length} ${t("models.discoveryOk")}`
                  : discovery.discovery === "unsupported"
                    ? t("models.discoveryUnsupported")
                    : t("models.discoveryFailed")}
              </Pill>
              {discovery.manual_entry_required ? (
                <span className="text-ink-muted">{t("models.manualModelHint")}</span>
              ) : null}
            </div>
            {discovery.models.length > 0 ? (
              <ul className="mt-2 divide-y divide-line-subtle/60">
                {discovery.models.map((m: DiscoveredModel) => (
                  <li key={m.id} className="flex flex-wrap items-center gap-2 py-1.5 text-xs">
                    <span className="font-mono text-ink-primary">{m.id}</span>
                    {m.family ? <Pill tone="neutral">{m.family}</Pill> : null}
                    {m.quantization ? <Pill tone="neutral">{m.quantization}</Pill> : null}
                    {fmtSize(m.size_bytes) ? (
                      <span className="text-ink-muted">{fmtSize(m.size_bytes)}</span>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => setModel(m.id)}
                      className="ml-auto text-accent hover:underline"
                    >
                      {t("models.selectedModel")} →
                    </button>
                  </li>
                ))}
              </ul>
            ) : discovery.discovery === "ok" ? (
              <p className="mt-2 text-xs text-ink-muted">{t("models.discoveryNone")}</p>
            ) : null}
          </div>
        ) : null}

        <div>
          <label className={labelClass} htmlFor={`prompt-${provider.id}`}>
            {t("models.inferencePrompt")}
          </label>
          <input
            id={`prompt-${provider.id}`}
            className={inputClass}
            value={testPrompt}
            onChange={(e) => setTestPrompt(e.target.value)}
          />
        </div>
      </CardBody>
    </Card>
  );
}
