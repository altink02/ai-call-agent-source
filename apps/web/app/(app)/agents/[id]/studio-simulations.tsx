"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  deleteScenarioAction,
  ensureSuiteAndListCases,
  saveScenarioAction,
  startRunAction,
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
    { id: string; source: string; outcome: string; turns: { role: string; text: string }[] }[]
  >([]);
  const [adExpanded, setAdExpanded] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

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
    const local: { role: string; text: string }[] = [];
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const res = await fetch("/api/evaluations/adaptive", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          agent_id: agentId,
          scenario: adScenario.trim(),
          goal: adGoal.trim(),
          language: adLanguage,
          max_turns: adMaxTurns,
          deadline_seconds: 120,
          use_published: adPublished,
          tool_mode: toolMode ? "real" : "none",
        }),
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        const err = (await res.json().catch(() => null)) as {
          error?: { message?: string };
        } | null;
        setFormError(err?.error?.message ?? `HTTP ${res.status}`);
        return;
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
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
          };
          if (event.type === "turn" && event.role && event.text) {
            const turn = { role: event.role, text: event.text };
            local.push(turn);
            setAdTurns((prev) => [...prev, turn]);
            if (event.role === "agent") setAdTurnCount((c) => c + 1);
          } else if (event.type === "done") {
            setAdOutcome(event.outcome ?? "error");
            setAdRunId(event.run_id ?? null);
            if (event.saved && event.run_id) {
              setAdSaved((prev) => [
                {
                  id: event.run_id as string,
                  source: adPublished ? "published" : "draft",
                  outcome: event.outcome ?? "error",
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
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setFormError(String(err));
        setAdOutcome("error");
      } else {
        setAdOutcome("cancelled");
      }
    } finally {
      setAdRunning(false);
      abortRef.current = null;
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
          state="unavailable"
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
            <label className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={adPublished}
                onChange={(e) => setAdPublished(e.target.checked)}
                className="size-4 accent-accent"
              />
              <span className="text-ink-muted">{tr("sim.adaptiveUsePublished")}</span>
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
                    {entry.source} · {entry.outcome} · {entry.id.slice(0, 8)}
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
    status === "passed"
      ? "bg-ok-soft text-ok"
      : status === "failed" || status === "error"
        ? "bg-danger-soft text-danger"
        : status === "skipped"
          ? "bg-warn-soft text-warn"
          : "bg-surface-overlay text-ink-muted";
  return (
    <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${cls}`}>{label}</span>
  );
}
