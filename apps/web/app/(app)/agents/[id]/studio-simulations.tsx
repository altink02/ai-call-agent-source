"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  deleteAdaptivePresetAction,
  deleteScenarioAction,
  ensureSuiteAndListCases,
  listAdaptivePresetsAction,
  saveAdaptivePresetAction,
  saveScenarioAction,
  startRunAction,
  type AdaptivePreset,
  type RunSummary,
  type ScenarioCase,
} from "@/app/actions/evaluations";
import { type Locale, translator } from "@/lib/dictionaries";

interface Props {
  agentId: string;
  locale: Locale;
}

/**
 * Client Simulations (V2 §6-C) — canonical location: Agents → selected agent →
 * Voice & Test → Client Simulations.
 *
 * Four modes are VISIBLY distinguished; only what this deployment can actually
 * run is enabled:
 *   1. Deterministic scripted customer × REAL agent  — available (below);
 *   2. Adaptive AI customer × REAL agent             — available (below):
 *      the customer role is sequential inference on the SAME local model —
 *      one resident model, never two, never a paid service — with hard
 *      turn/deadline bounds, a Stop control and a saved run per conversation;
 *   3. Audio replay × REAL pipeline                  — unavailable (needs
 *      recorded audio fixtures + audio hardware);
 *   4. Mocked unit tests                             — the repository's
 *      pytest/vitest suites (link), not mixed into run results here.
 *
 * Side effects are OFF by default (tool_mode=none): the agent cannot execute
 * any tool in a batch unless the owner explicitly switches it on for that run.
 */
type AudioSimResult = {
  run_id: string | null;
  saved: boolean;
  outcome: string;
  error: { code: string; message: string; action?: string } | null;
  stt: {
    text: string;
    language?: string | null;
    confidence?: number | null;
    provider?: string;
    model?: string;
    latency_ms?: number;
  } | null;
  reply: string | null;
  simulated: boolean;
  tts: {
    available: boolean;
    reason?: string;
    message?: string;
    audio_base64?: string;
    voice_id?: string;
    sample_rate?: number;
    duration_ms?: number;
  };
  timings_ms: Record<string, number>;
  criteria: Record<string, unknown>;
  score: number | null;
  coverage: {
    verified: number;
    total: number;
    inconclusive: number;
    skipped: number;
  } | null;
  config_source?: string | null;
  audio: { filename: string; kind: string; duration_ms: number };
  labels?: { microphone_captured: boolean; subjective_listening: string; note?: string };
};

export function StudioSimulations({ agentId, locale }: Props) {
  const t = translator(locale);
  const tr = (key: string): string => {
    try {
      return t(key as Parameters<typeof t>[0]);
    } catch {
      return key;
    }
  };

  const [cases, setCases] = useState<ScenarioCase[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [run, setRun] = useState<RunSummary | null>(null);
  const [running, setRunning] = useState(false);
  const [toolMode, setToolMode] = useState(false);
  const [language, setLanguage] = useState("");
  const [maxCases, setMaxCases] = useState(10);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [form, setForm] = useState({
    title: "",
    language: "de",
    script: "",
    expected: "",
    forbidden: "",
    maxTurns: "6",
  });
  const [saving, setSaving] = useState(false);

  // ---- adaptive mode (V2 §7) ------------------------------------------------------
  const [adScenario, setAdScenario] = useState("");
  const [adGoal, setAdGoal] = useState("");
  const [adLanguage, setAdLanguage] = useState("de");
  const [adMaxTurns, setAdMaxTurns] = useState(6);
  const [adPublished, setAdPublished] = useState(false);
  const [adRunning, setAdRunning] = useState(false);
  const [adTurns, setAdTurns] = useState<{ role: string; text: string }[]>([]);
  const [adTurnCount, setAdTurnCount] = useState(0);
  const [adOutcome, setAdOutcome] = useState<string | null>(null);
  const [adRunId, setAdRunId] = useState<string | null>(null);
  const [adSaved, setAdSaved] = useState<
    {
      id: string;
      source: string;
      outcome: string;
      score: number | null;
      turns: { role: string; text: string }[];
    }[]
  >([]);
  const [adExpanded, setAdExpanded] = useState<string | null>(null);
  const [presets, setPresets] = useState<AdaptivePreset[]>([]);
  const [adPersona, setAdPersona] = useState("custom");
  const [adPresetName, setAdPresetName] = useState("");
  const [adCompare, setAdCompare] = useState(false);
  const [adCriteria, setAdCriteria] = useState<
    Record<string, { status: string; reason: string }> | null
  >(null);
  const [adScore, setAdScore] = useState<number | null>(null);
  const [adCoverage, setAdCoverage] = useState<{
    verified: number;
    total: number;
    inconclusive: number;
    skipped: number;
  } | null>(null);
  // ---- local audio simulation (V2 review round 2) ------------------------
  const [auFile, setAuFile] = useState<File | null>(null);
  const [auKind, setAuKind] = useState("synthetic");
  const [auRunning, setAuRunning] = useState(false);
  const [auResult, setAuResult] = useState<AudioSimResult | null>(null);
  const [auError, setAuError] = useState<string | null>(null);
  const [auPreviewUrl, setAuPreviewUrl] = useState<string | null>(null);
  const auAbortRef = useRef<AbortController | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const onAudioFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0] ?? null;
    auAbortRef.current?.abort();
    if (auPreviewUrl) URL.revokeObjectURL(auPreviewUrl);
    setAuPreviewUrl(null);
    setAuResult(null);
    setAuError(null);
    if (!f) {
      setAuFile(null);
      return;
    }
    if (!f.name.toLowerCase().endsWith(".wav")) {
      setAuFile(null);
      setAuError(tr("sim.audioWavOnly"));
      return;
    }
    if (f.size > 5 * 1024 * 1024) {
      setAuFile(null);
      setAuError(tr("sim.audioTooLarge"));
      return;
    }
    setAuFile(f);
    setAuPreviewUrl(URL.createObjectURL(f));
  };

  const onAudioUpload = async () => {
    if (!auFile || auRunning) return;
    setAuError(null);
    setAuResult(null);
    const fd = new FormData();
    fd.append("file", auFile);
    fd.append("agent_id", agentId);
    fd.append("language", language);
    fd.append("audio_kind", auKind);
    fd.append("tool_mode", toolMode ? "real" : "none");
    const ctrl = new AbortController();
    auAbortRef.current = ctrl;
    setAuRunning(true);
    try {
      const res = await fetch("/api/evaluations/audio-simulations", {
        method: "POST",
        body: fd,
        signal: ctrl.signal,
      });
      const body = (await res.json().catch(() => ({}))) as AudioSimResult & {
        detail?: { message?: string };
        error?: { message?: string };
      };
      if (!res.ok && !body.outcome) {
        setAuError(
          body.detail?.message ?? body.error?.message ?? `Upload failed (${res.status})`,
        );
        return;
      }
      setAuResult(body);
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setAuError((err as Error).message || "Upload failed");
      }
    } finally {
      setAuRunning(false);
      auAbortRef.current = null;
    }
  };

  const onAudioCancel = () => {
    auAbortRef.current?.abort();
  };

  const PERSONAS = [
    "friendly",
    "impatient",
    "confused",
    "dissatisfied",
    "discount",
    "reschedule",
    "unavailable",
    "language_switch",
    "informal_gheg",
    "custom",
  ] as const;

  const refresh = useCallback(async () => {
    const out = await ensureSuiteAndListCases();
    if (out.ok) {
      setCases(out.cases);
      setLoadError(null);
    } else {
      setLoadError(out.error);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    void (async () => {
      const out = await listAdaptivePresetsAction();
      if (out.ok) setPresets(out.presets);
    })();
  }, []);

  function applyPreset(preset: AdaptivePreset) {
    setAdScenario(preset.scenario);
    setAdGoal(preset.goal);
    setAdPersona(preset.persona);
    setAdLanguage(preset.language);
    setAdPresetName(preset.builtin ? "" : preset.name);
  }

  async function onSavePreset() {
    if (!adScenario.trim() || !adPresetName.trim()) {
      setFormError(tr("sim.validationTitleScript"));
      return;
    }
    setFormError(null);
    const out = await saveAdaptivePresetAction({
      name: adPresetName.trim(),
      persona: adPersona,
      scenario: adScenario.trim(),
      goal: adGoal.trim(),
      language: adLanguage,
    });
    if (!out.ok) {
      setFormError(out.error);
      return;
    }
    const list = await listAdaptivePresetsAction();
    if (list.ok) setPresets(list.presets);
    setAdPresetName("");
  }

  async function onDeletePreset(id: string) {
    const out = await deleteAdaptivePresetAction(id);
    if (!out.ok) {
      setFormError(out.error);
      return;
    }
    const list = await listAdaptivePresetsAction();
    if (list.ok) setPresets(list.presets);
  }

  async function onRun() {
    setRunning(true);
    try {
      const out = await startRunAction({
        agent_id: agentId,
        languages: language ? [language] : undefined,
        max_cases: maxCases,
        tool_mode: toolMode ? "real" : "none",
      });
      if (out.ok) setRun(out.run);
      else setFormError(out.error);
    } finally {
      setRunning(false);
    }
  }

  async function runAdaptiveStream(
    published: boolean,
  ): Promise<{ outcome: string; turns: { role: string; text: string }[] } | null> {
    const local: { role: string; text: string }[] = [];
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const res = await fetch("/api/evaluations/adaptive", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          agent_id: agentId,
          persona: adPersona,
          scenario: adScenario.trim(),
          goal: adGoal.trim(),
          language: adLanguage,
          max_turns: adMaxTurns,
          deadline_seconds: 120,
          use_published: published,
          tool_mode: toolMode ? "real" : "none",
        }),
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        const err = (await res.json().catch(() => null)) as {
          error?: { message?: string };
        } | null;
        setFormError(err?.error?.message ?? `HTTP ${res.status}`);
        return null;
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let outcome = "error";
      let runId: string | null = null;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split("\n\n");
        buffer = parts.pop() ?? "";
        for (const part of parts) {
          const line = part.split("\n").find((l) => l.startsWith("data: "));
          if (!line) continue;
          const event = JSON.parse(line.slice(6)) as {
            type: string;
            role?: string;
            text?: string;
            outcome?: string;
            run_id?: string | null;
            saved?: boolean;
            turns?: number;
            message?: string;
            criteria?: Record<string, { status: string; reason: string }>;
            score?: number | null;
            coverage?: {
              verified: number;
              total: number;
              inconclusive: number;
              skipped: number;
            };
          };
          if (event.type === "turn" && event.role && event.text) {
            const turn = { role: event.role, text: event.text };
            local.push(turn);
            setAdTurns((prev) => [...prev, turn]);
            if (event.role === "agent") setAdTurnCount((c) => c + 1);
          } else if (event.type === "done") {
            outcome = event.outcome ?? "error";
            runId = event.run_id ?? null;
            setAdOutcome(outcome);
            setAdRunId(runId);
            if (event.criteria) setAdCriteria(event.criteria);
            if (event.score !== undefined) setAdScore(event.score);
            if (event.coverage) setAdCoverage(event.coverage);
            if (event.saved && event.run_id) {
              setAdSaved((prev) => [
                {
                  id: event.run_id as string,
                  source: published ? "published" : "draft",
                  outcome,
                  score: event.score ?? null,
                  turns: [...local],
                },
                ...prev,
              ]);
            }
          } else if (event.type === "error") {
            setFormError(event.message ?? "Run failed.");
          }
        }
      }
      return { outcome, turns: local };
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setFormError(String(err));
        setAdOutcome("error");
        return { outcome: "error", turns: local };
      }
      setAdOutcome("cancelled");
      return { outcome: "cancelled", turns: local };
    } finally {
      abortRef.current = null;
    }
  }

  async function onAdaptiveStart() {
    if (!adScenario.trim()) {
      setFormError(tr("sim.validationTitleScript"));
      return;
    }
    setFormError(null);
    setAdRunning(true);
    setAdTurns([]);
    setAdTurnCount(0);
    setAdOutcome(null);
    setAdRunId(null);
    setAdCriteria(null);
    setAdScore(null);
    setAdCoverage(null);
    try {
      const first = await runAdaptiveStream(false);
      // Version comparison: same scenario replayed against the published
      // snapshot so the two saved runs can be opened side by side.
      if (adCompare && first && first.outcome === "completed") {
        setAdTurns([]);
        setAdTurnCount(0);
        setAdOutcome(null);
        setAdRunId(null);
        setAdCriteria(null);
        setAdScore(null);
        await runAdaptiveStream(true);
      }
    } finally {
      setAdRunning(false);
    }
  }

  function onAdaptiveStop() {
    abortRef.current?.abort();
  }

  async function onSave() {
    setFormError(null);
    const script = form.script
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    if (!form.title.trim() || script.length === 0) {
      setFormError(tr("sim.validationTitleScript"));
      return;
    }
    const expected = form.expected
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    const forbidden = form.forbidden
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    const expectations: Record<string, unknown> = {};
    if (expected.length) expectations.must_contain = expected;
    if (forbidden.length) expectations.must_not_contain = forbidden;
    const turns = Number(form.maxTurns);
    if (Number.isFinite(turns) && turns > 0) expectations.max_turns = turns;

    setSaving(true);
    try {
      const out = await saveScenarioAction({
        title: form.title.trim(),
        language: form.language,
        script,
        expectations,
        tags: ["owner"],
      });
      if (out.error) {
        setFormError(out.error);
        return;
      }
      setForm({ ...form, title: "", script: "", expected: "", forbidden: "" });
      await refresh();
    } finally {
      setSaving(false);
    }
  }

  async function onDelete(id: string) {
    const out = await deleteScenarioAction(id);
    if (out.error) setFormError(out.error);
    else await refresh();
  }

  const inputClass =
    "w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 text-sm text-ink-primary focus:outline-none focus:ring-2 focus:ring-accent";

  return (
    <div className="space-y-6">
      {/* ------------------------------------------------------ four modes */}
      <section aria-label={tr("sim.modes")} className="grid gap-3 md:grid-cols-2">
        <ModeCard
          title={tr("sim.modeScripted")}
          body={tr("sim.modeScriptedBody")}
          state="available"
        />
        <ModeCard
          title={tr("sim.modeAdaptive")}
          body={tr("sim.modeAdaptiveBody")}
          state="available"
        />
        <ModeCard
          title={tr("sim.modeAudio")}
          body={tr("sim.modeAudioBody")}
          state="available"
        />
        <ModeCard title={tr("sim.modeUnit")} body={tr("sim.modeUnitBody")} state="reference" />
      </section>

      {/* ------------------------------------------- adaptive conversation (§7) */}
      <section
        aria-label={tr("sim.adaptiveTitle")}
        className="rounded-lg border border-line-subtle bg-surface-raised p-4 space-y-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-ink-primary">{tr("sim.adaptiveTitle")}</h3>
          <span className="text-xs text-ink-muted">{tr("sim.adaptiveNote")}</span>
        </div>

        {/* presets: starting points, every field stays editable */}
        <div className="space-y-2">
          <p className="text-xs font-medium text-ink-secondary">{tr("sim.adaptivePresets")}</p>
          <div className="flex flex-wrap gap-2">
            {presets
              .filter((preset) => preset.builtin)
              .map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => applyPreset(preset)}
                  className="rounded-full border border-line-strong bg-surface-overlay px-2.5 py-1 text-xs text-ink-primary hover:border-accent"
                >
                  {preset.name}
                </button>
              ))}
            {presets
              .filter((preset) => !preset.builtin)
              .map((preset) => (
                <span
                  key={preset.id}
                  className="flex items-center gap-1 rounded-full border border-accent/50 bg-surface-overlay px-2.5 py-1 text-xs text-ink-primary"
                >
                  <button type="button" onClick={() => applyPreset(preset)} className="hover:underline">
                    {preset.name}
                  </button>
                  <button
                    type="button"
                    aria-label={`${tr("sim.delete")} ${preset.name}`}
                    onClick={() => void onDeletePreset(preset.id)}
                    className="text-danger"
                  >
                    ✕
                  </button>
                </span>
              ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={adPresetName}
              onChange={(e) => setAdPresetName(e.target.value)}
              placeholder={tr("sim.adaptivePresetName")}
              className={`${inputClass} max-w-56`}
            />
            <button
              type="button"
              onClick={() => void onSavePreset()}
              className="rounded-md border border-line-strong px-3 py-1.5 text-xs font-medium text-ink-primary hover:border-accent"
            >
              {tr("sim.adaptiveSavePreset")}
            </button>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-xs text-ink-muted">
            {tr("sim.adaptiveScenario")}
            <textarea
              value={adScenario}
              onChange={(e) => setAdScenario(e.target.value)}
              rows={2}
              placeholder={tr("sim.adaptiveScenarioHint")}
              className={`${inputClass} mt-1`}
            />
          </label>
          <div className="space-y-3">
            <label className="block text-xs text-ink-muted">
              {tr("sim.adaptiveGoal")}
              <input
                value={adGoal}
                onChange={(e) => setAdGoal(e.target.value)}
                placeholder={tr("sim.adaptiveGoalHint")}
                className={`${inputClass} mt-1`}
              />
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label className="text-xs text-ink-muted">
                {tr("sim.language")}
                <select
                  value={adLanguage}
                  onChange={(e) => setAdLanguage(e.target.value)}
                  className={`${inputClass} mt-1`}
                >
                  <option value="de">German</option>
                  <option value="en">English (US)</option>
                  <option value="sq">Albanian</option>
                </select>
              </label>
              <label className="text-xs text-ink-muted">
                {tr("sim.maxTurns")}
                <input
                  type="number"
                  min={1}
                  max={12}
                  value={adMaxTurns}
                  onChange={(e) => setAdMaxTurns(Number(e.target.value))}
                  className={`${inputClass} mt-1`}
                />
              </label>
            </div>
            <label className="block text-xs text-ink-muted">
              {tr("sim.adaptivePersona")}
              <select
                value={adPersona}
                onChange={(e) => setAdPersona(e.target.value)}
                className={`${inputClass} mt-1`}
              >
                {PERSONAS.map((persona) => (
                  <option key={persona} value={persona}>
                    {tr(`sim.persona.${persona}`)}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={adCompare}
                onChange={(e) => setAdCompare(e.target.checked)}
                className="size-4 accent-accent"
              />
              <span className="text-ink-muted">{tr("sim.adaptiveCompare")}</span>
            </label>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={adRunning ? onAdaptiveStop : onAdaptiveStart}
            className={`rounded-md px-4 py-2 text-sm font-semibold text-white ${
              adRunning
                ? "bg-danger hover:bg-danger/90"
                : "bg-accent hover:bg-accent/90"
            }`}
          >
            {adRunning ? tr("sim.adaptiveStop") : tr("sim.adaptiveStart")}
          </button>
          {adRunning ? (
            <span className="text-xs text-ink-muted" role="status">
              {tr("sim.adaptiveRunning")} {tr("sim.adaptiveProgress")} {adTurnCount}/{adMaxTurns}
            </span>
          ) : null}
          {adOutcome ? (
            <span className="text-xs text-ink-secondary">
              {adOutcome}
              {adScore !== null ? ` · ${tr("sim.adaptiveScore")} ${adScore}` : ""}
              {adCoverage
                ? ` · ${tr("sim.adaptiveCoverage")} ${adCoverage.verified}/${adCoverage.total}` +
                  ` (${adCoverage.inconclusive} inc · ${adCoverage.skipped} skip)`
                : ""}
              {adRunId ? ` · ${tr("sim.adaptiveSaved")} ${adRunId.slice(0, 8)}` : ""}
            </span>
          ) : null}
        </div>
        {adTurns.length ? (
          <ol className="space-y-1 rounded-md bg-surface-overlay p-3">
            {adTurns.map((turn, index) => (
              <li key={index} className="text-xs">
                <span className="font-semibold text-ink-secondary">
                  {turn.role === "customer" ? tr("sim.speakerCaller") : tr("sim.speakerAgent")}:
                </span>{" "}
                <span className="text-ink-primary">{turn.text}</span>
              </li>
            ))}
          </ol>
        ) : null}

        {/* objective criteria — deterministic rules, never model self-grading */}
        {adCriteria ? (
          <div className="space-y-1">
            <p className="text-xs font-medium text-ink-secondary">{tr("sim.adaptiveCriteria")}</p>
            <ul className="space-y-1">
              {Object.entries(adCriteria).map(([name, criterion]) => (
                <li key={name} className="flex flex-wrap items-baseline gap-2 text-xs">
                  <span className="text-ink-primary">{tr(`sim.crit.${name}`)}</span>
                  <StatusPill
                    status={criterion.status}
                    label={tr(`sim.critStatus.${criterion.status}`)}
                  />
                  <span className="text-ink-muted">{criterion.reason}</span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {adSaved.length ? (
          <ul className="space-y-1">
            {adSaved.map((entry) => (
              <li key={entry.id} className="text-xs">
                <button
                  type="button"
                  onClick={() => setAdExpanded(adExpanded === entry.id ? null : entry.id)}
                  className="flex w-full items-center justify-between gap-2 rounded-md border border-line-subtle bg-surface-overlay px-2 py-1 text-left"
                >
                  <span className="text-ink-primary">
                    {entry.source} · {entry.outcome}
                    {entry.score !== null ? ` · ${tr("sim.adaptiveScore")} ${entry.score}` : ""} ·{" "}
                    {entry.id.slice(0, 8)}
                  </span>
                  <span className="text-ink-muted">{entry.turns.length}</span>
                </button>
                {adExpanded === entry.id ? (
                  <ol className="mt-1 space-y-1 pl-3">
                    {entry.turns.map((turn, index) => (
                      <li key={index}>
                        <span className="font-semibold text-ink-secondary">
                          {turn.role === "customer"
                            ? tr("sim.speakerCaller")
                            : tr("sim.speakerAgent")}
                          :
                        </span>{" "}
                        <span className="text-ink-primary">{turn.text}</span>
                      </li>
                    ))}
                  </ol>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-ink-muted">{tr("sim.adaptiveNoRuns")}</p>
        )}
      </section>

      {/* ------------------------------------- local audio simulation (§7) */}
      <section
        aria-label={tr("sim.audioTitle")}
        className="rounded-lg border border-line-subtle bg-surface-raised p-4 space-y-3"
        data-testid="audio-simulation"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-ink-primary">{tr("sim.audioTitle")}</h3>
          <span className="text-xs text-ink-muted">{tr("sim.audioNote")}</span>
        </div>

        <div className="flex flex-wrap items-end gap-3">
          <label className="text-xs text-ink-muted">
            {tr("sim.audioChooseFile")}
            <input
              type="file"
              accept=".wav,audio/wav"
              onChange={onAudioFile}
              className="block mt-1 text-xs"
              data-testid="audio-file-input"
            />
          </label>
          <label className="text-xs text-ink-muted">
            {tr("sim.audioKind")}
            <select
              value={auKind}
              onChange={(e) => setAuKind(e.target.value)}
              className={`${inputClass} mt-1`}
            >
              <option value="synthetic">{tr("sim.audioKindSynthetic")}</option>
              <option value="prerecorded">{tr("sim.audioKindPrerecorded")}</option>
              <option value="unknown">{tr("sim.audioKindUnknown")}</option>
            </select>
          </label>
          <button
            type="button"
            onClick={() => void onAudioUpload()}
            disabled={!auFile || auRunning}
            className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent/90 disabled:opacity-50"
            data-testid="audio-run"
          >
            {auRunning ? tr("sim.audioUploading") : tr("sim.audioUpload")}
          </button>
          {auRunning ? (
            <button
              type="button"
              onClick={onAudioCancel}
              className="rounded-md border border-line-strong px-3 py-2 text-sm text-ink-primary hover:border-accent"
            >
              {tr("sim.audioCancel")}
            </button>
          ) : null}
        </div>

        {auPreviewUrl ? (
          <audio
            controls
            src={auPreviewUrl}
            className="w-full max-w-md"
            data-testid="audio-preview"
          />
        ) : null}
        {auError ? (
          <p className="text-sm text-danger" data-testid="audio-error">
            {auError}
          </p>
        ) : null}

        {auResult ? (
          <div
            className="space-y-2 rounded-md border border-line-subtle bg-surface-overlay p-3"
            data-testid="audio-result"
          >
            <p className="text-xs font-medium text-ink-secondary">
              {tr("sim.results")}: {auResult.outcome}
              {auResult.run_id ? ` · ${auResult.run_id.slice(0, 8)}` : ""}
              {auResult.coverage
                ? ` · ${tr("sim.adaptiveCoverage")} ${auResult.coverage.verified}/${auResult.coverage.total}` +
                  ` (${auResult.coverage.inconclusive} inc · ${auResult.coverage.skipped} skip)`
                : ""}
              {typeof auResult.score === "number"
                ? ` · ${tr("sim.score")} ${Math.round(auResult.score * 100)}%`
                : ""}
            </p>
            {auResult.error ? (
              <p className="text-xs text-danger">{auResult.error.message}</p>
            ) : null}
            {auResult.stt?.text ? (
              <div>
                <p className="text-xs font-medium text-ink-secondary">
                  {tr("sim.audioStt")}
                </p>
                <p className="text-sm text-ink-primary">{auResult.stt.text}</p>
              </div>
            ) : null}
            {auResult.reply ? (
              <div>
                <p className="text-xs font-medium text-ink-secondary">
                  {tr("sim.audioReply")}
                </p>
                <p className="text-sm text-ink-primary">{auResult.reply}</p>
              </div>
            ) : null}
            <p className="text-xs text-ink-muted">
              {tr("sim.audioTimings")}: STT{" "}
              {Math.round(auResult.timings_ms.stt_ms ?? 0)} ms · respond{" "}
              {Math.round(auResult.timings_ms.respond_ms ?? 0)} ms · TTS{" "}
              {Math.round(auResult.timings_ms.tts_ms ?? 0)} ms · total{" "}
              {Math.round(auResult.timings_ms.total_ms ?? 0)} ms
            </p>
            {auResult.tts.available && auResult.tts.audio_base64 ? (
              <div className="space-y-1">
                <p className="text-xs font-medium text-ink-secondary">
                  {tr("sim.audioTts")}
                  {auResult.tts.voice_id ? ` — ${auResult.tts.voice_id}` : ""}
                </p>
                <audio
                  controls
                  src={`data:audio/wav;base64,${auResult.tts.audio_base64}`}
                  className="w-full max-w-md"
                  data-testid="audio-reply-player"
                />
              </div>
            ) : (
              <p className="text-xs text-ink-muted" data-testid="audio-tts-unavailable">
                {tr("sim.audioTtsUnavailable")}
                {auResult.tts.message ? ` — ${auResult.tts.message}` : ""}
              </p>
            )}
          </div>
        ) : null}

        <p className="text-xs text-ink-muted">{tr("sim.audioMicrophoneNote")}</p>
      </section>

      {/* ------------------------------------------------------ run controls */}
      <section className="rounded-lg border border-line-subtle bg-surface-raised p-4 space-y-3">
        <h3 className="text-sm font-semibold text-ink-primary">{tr("sim.runTitle")}</h3>
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="text-xs text-ink-muted">
            {tr("sim.language")}
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className={`${inputClass} mt-1`}
            >
              <option value="">{tr("sim.allLanguages")}</option>
              <option value="de">German</option>
              <option value="en">English (US)</option>
              <option value="sq">Albanian</option>
            </select>
          </label>
          <label className="text-xs text-ink-muted">
            {tr("sim.maxCases")}
            <input
              type="number"
              min={1}
              max={50}
              value={maxCases}
              onChange={(e) => setMaxCases(Number(e.target.value))}
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="flex items-end gap-2 pb-2 text-xs">
            <input
              type="checkbox"
              checked={toolMode}
              onChange={(e) => setToolMode(e.target.checked)}
              className="size-4 accent-accent"
            />
            <span className={toolMode ? "text-warn" : "text-ink-muted"}>
              {tr("sim.toolMode")}
            </span>
          </label>
        </div>
        <p className={`text-xs ${toolMode ? "text-warn" : "text-ink-muted"}`}>
          {toolMode ? tr("sim.toolModeRealWarning") : tr("sim.toolModeNoneHint")}
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={onRun}
            disabled={running}
            className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent/90 disabled:opacity-50"
          >
            {running ? tr("sim.running") : run ? tr("sim.rerun") : tr("sim.run")}
          </button>
          <span className="text-xs text-ink-muted">{tr("sim.boundedNote")}</span>
        </div>
        {formError ? <p className="text-sm text-danger">{formError}</p> : null}
      </section>

      {/* ------------------------------------------------------ results */}
      {run ? (
        <section className="rounded-lg border border-line-subtle bg-surface-raised p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-ink-primary">{tr("sim.results")}</h3>
            <span className="text-xs text-ink-muted">
              {tr("sim.score")} {run.passed}/{run.total_cases} · {tr("sim.skipped")}{" "}
              {run.skipped} · {tr("sim.toolMode")}:{" "}
              {String(run.environment?.tool_mode ?? "none") === "real" ? tr("sim.toolModeReal") : "Off"}
              {run.simulated ? ` · ${tr("sim.simulatedLabel")}` : ""}
            </span>
          </div>
          <ul className="divide-y divide-line-subtle">
            {(run.results ?? []).map((result) => (
              <li key={result.case_key} className="py-2">
                <button
                  type="button"
                  onClick={() => setExpanded(expanded === result.case_key ? null : result.case_key)}
                  className="flex w-full items-center justify-between gap-3 text-left"
                >
                  <span className="text-sm text-ink-primary">{result.case_key}</span>
                  <StatusPill status={result.status} label={tr(`sim.status.${result.status}`)} />
                </button>
                {result.skip_reason ? (
                  <p className="mt-1 text-xs text-warn">{result.skip_reason}</p>
                ) : null}
                {result.failure_reason ? (
                  <p className="mt-1 text-xs text-danger">{result.failure_reason}</p>
                ) : null}
                {expanded === result.case_key ? (
                  <div className="mt-2 space-y-1 rounded-md bg-surface-overlay p-2">
                    {result.transcript.map((turn, index) => (
                      <p key={index} className="text-xs">
                        <span className="font-semibold text-ink-secondary">
                          {turn.speaker === "caller" ? tr("sim.speakerCaller") : tr("sim.speakerAgent")}
                          :{" "}
                        </span>
                        <span className="text-ink-primary">
                          {turn.text || (turn.speaker === "agent" ? tr("sim.emptyModelReply") : "")}
                        </span>
                      </p>
                    ))}
                    {result.tool_calls?.length ? (
                      <p className="text-xs text-ink-muted">
                        {tr("sim.tools")}:{" "}
                        {result.tool_calls
                          .map((call) => `${call.name}${call.ok ? "" : " ✗"}`)
                          .join(", ")}
                      </p>
                    ) : (
                      <p className="text-xs text-ink-muted">{tr("sim.noTools")}</p>
                    )}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {/* ------------------------------------------------------ scenarios */}
      <section className="rounded-lg border border-line-subtle bg-surface-raised p-4 space-y-3">
        <h3 className="text-sm font-semibold text-ink-primary">{tr("sim.scenarios")}</h3>
        {loadError ? <p className="text-sm text-danger">{loadError}</p> : null}
        <ul className="space-y-2">
          {cases.map((scenario) => (
            <li
              key={scenario.id}
              className="flex items-center justify-between gap-3 rounded-md border border-line-subtle bg-surface-overlay px-3 py-2"
            >
              <span>
                <span className="block text-sm text-ink-primary">{scenario.title}</span>
                <span className="block text-xs text-ink-muted">
                  {scenario.key} · {scenario.language} · {scenario.script.length}{" "}
                  {tr("sim.turns")}
                </span>
              </span>
              <button
                type="button"
                onClick={() => void onDelete(scenario.id)}
                className="text-xs font-medium text-danger hover:underline"
              >
                {tr("sim.delete")}
              </button>
            </li>
          ))}
          {cases.length === 0 && !loadError ? (
            <li className="text-sm text-ink-muted">{tr("sim.noScenarios")}</li>
          ) : null}
        </ul>
      </section>

      {/* ------------------------------------------------------ new scenario */}
      <section className="rounded-lg border border-line-subtle bg-surface-raised p-4 space-y-3">
        <h3 className="text-sm font-semibold text-ink-primary">{tr("sim.newScenario")}</h3>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-xs text-ink-muted">
            {tr("sim.scenarioTitle")}
            <input
              value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })}
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-xs text-ink-muted">
            {tr("sim.language")}
            <select
              value={form.language}
              onChange={(e) => setForm({ ...form, language: e.target.value })}
              className={`${inputClass} mt-1`}
            >
              <option value="de">German</option>
              <option value="en">English (US)</option>
              <option value="sq">Albanian</option>
            </select>
          </label>
        </div>
        <label className="block text-xs text-ink-muted">
          {tr("sim.scenarioScript")}
          <textarea
            value={form.script}
            onChange={(e) => setForm({ ...form, script: e.target.value })}
            rows={4}
            placeholder={tr("sim.scenarioScriptHint")}
            className={`${inputClass} mt-1 font-mono`}
          />
        </label>
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="text-xs text-ink-muted">
            {tr("sim.expected")}
            <textarea
              value={form.expected}
              onChange={(e) => setForm({ ...form, expected: e.target.value })}
              rows={2}
              placeholder={tr("sim.expectedHint")}
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-xs text-ink-muted">
            {tr("sim.forbidden")}
            <textarea
              value={form.forbidden}
              onChange={(e) => setForm({ ...form, forbidden: e.target.value })}
              rows={2}
              placeholder={tr("sim.forbiddenHint")}
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-xs text-ink-muted">
            {tr("sim.maxTurns")}
            <input
              type="number"
              min={1}
              max={50}
              value={form.maxTurns}
              onChange={(e) => setForm({ ...form, maxTurns: e.target.value })}
              className={`${inputClass} mt-1`}
            />
          </label>
        </div>
        <button
          type="button"
          onClick={onSave}
          disabled={saving}
          className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent/90 disabled:opacity-50"
        >
          {saving ? tr("sim.saving") : tr("sim.saveScenario")}
        </button>
      </section>
    </div>
  );
}

function ModeCard({
  title,
  body,
  state,
}: {
  title: string;
  body: string;
  state: "available" | "unavailable" | "reference";
}) {
  const badge =
    state === "available"
      ? { label: "● Available", cls: "bg-ok-soft text-ok" }
      : state === "unavailable"
        ? { label: "○ Unavailable", cls: "bg-surface-overlay text-ink-muted" }
        : { label: "◆ Reference", cls: "bg-info-soft text-info" };
  return (
    <article
      data-mode-state={state}
      className={`rounded-lg border p-3 ${
        state === "available" ? "border-accent/50 bg-surface-raised" : "border-line-subtle bg-surface-overlay"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink-primary">{title}</h3>
        <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${badge.cls}`}>
          {badge.label}
        </span>
      </div>
      <p className="mt-1 text-xs text-ink-muted">{body}</p>
    </article>
  );
}

function StatusPill({ status, label }: { status: string; label: string }) {
  const cls =
    status === "passed" || status === "pass"
      ? "bg-ok-soft text-ok"
      : status === "failed" || status === "fail" || status === "error"
        ? "bg-danger-soft text-danger"
        : status === "skipped" || status === "skip"
          ? "bg-warn-soft text-warn"
          : status === "inconclusive"
            ? "bg-info-soft text-info"
            : "bg-surface-overlay text-ink-muted";
  return (
    <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${cls}`}>{label}</span>
  );
}
