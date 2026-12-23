"use client";

/**
 * Playground + Examples (Phase 2).
 *
 * The playground is the honesty test of the whole phase:
 *
 * * **No silent scripted fallback.** The request never sets `allow_simulated`;
 *   when no model is connected the API answers `model_not_connected` and this
 *   UI shows "Your AI model is not connected." with a link to AI Models —
 *   it never invents a reply.
 * * **Stop really stops.** The message goes through a same-origin route
 *   handler (`/api/console/test`) so the browser's AbortController cancels
 *   the upstream generation instead of a fire-and-forget server action.
 * * **Every turn shows its provenance.** Provider, model, draft/published
 *   config version, latency and genuine-vs-simulation are one disclosure away,
 *   never hidden.
 * * **Corrections are drafts.** "Correct this answer" stores an example with
 *   origin=correction in draft state; nothing is learned until the owner
 *   approves it on the Examples tab.
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, useTransition } from "react";

import {
  Card,
  CardBody,
  CardHeader,
  EmptyState,
  Pill,
} from "@/components/ui";
import { Field, inputClass } from "@/components/form-controls";
import { createExampleAction, deleteExampleAction, patchExampleAction } from "@/app/actions/agents";
import { voiceSpeakAction } from "@/app/actions/voice";
import { type Locale, translator } from "@/lib/dictionaries";
import { formatDateTime } from "@/lib/format";
import type { ExamplePublic, TestTurn } from "@/lib/types";

import type { StudioProps } from "./agent-studio";

// --------------------------------------------------------------------------------------
// Examples
// --------------------------------------------------------------------------------------

const STATUS_TONE: Record<string, "ok" | "warn" | "neutral"> = {
  approved: "ok",
  draft: "warn",
  disabled: "neutral",
};

export function ExamplesPanel({ agent, examples, locale }: StudioProps) {
  const t = translator(locale);
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);

  const [form, setForm] = useState({
    customer_says: "",
    assistant_should_say: "",
    action_hint: "",
    why: "",
    language: agent.default_language,
    scenario: "",
    status: "draft" as "draft" | "approved",
  });

  const submit = () => {
    if (!form.customer_says.trim() || !form.assistant_should_say.trim()) {
      setError("Both fields are required.");
      return;
    }
    setError(null);
    startTransition(async () => {
      const result = await createExampleAction(agent.id, {
        customer_says: form.customer_says.trim(),
        assistant_should_say: form.assistant_should_say.trim(),
        action_hint: form.action_hint.trim(),
        why: form.why.trim(),
        language: form.language,
        scenario: form.scenario.trim() || "general",
        status: form.status,
        origin: "manual",
      });
      if (!result.ok) {
        setError(result.error ?? "Error");
        return;
      }
      setForm((f) => ({
        ...f,
        customer_says: "",
        assistant_should_say: "",
        action_hint: "",
        why: "",
        scenario: "",
      }));
      router.refresh();
    });
  };

  const setStatus = (id: string, status: ExamplePublic["status"]) =>
    startTransition(async () => {
      const result = await patchExampleAction(agent.id, id, { status });
      if (!result.ok) setError(result.error ?? "Error");
      else router.refresh();
    });

  const remove = (id: string) =>
    startTransition(async () => {
      const result = await deleteExampleAction(agent.id, id);
      if (!result.ok) setError(result.error ?? "Error");
      else router.refresh();
    });

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader title={t("studio.tabExamples")} subtitle={t("studio.examplesDraftNote")} />
        <CardBody className="space-y-3">
          {error ? <p className="text-xs text-danger">{error}</p> : null}
          {examples.length === 0 ? (
            <p className="text-xs text-ink-muted">{t("studio.examplesEmpty")}</p>
          ) : (
            <ul className="divide-y divide-line-subtle/60">
              {examples.map((ex) => (
                <li key={ex.id} className="py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Pill tone={STATUS_TONE[ex.status] ?? "neutral"}>
                      {t(`examples.${ex.status}` as Parameters<typeof t>[0])}
                    </Pill>
                    <Pill tone="neutral">{ex.language}</Pill>
                    <Pill tone={ex.origin === "correction" ? "accent" : "info"}>
                      {t(`examples.${ex.origin}` as Parameters<typeof t>[0])}
                    </Pill>
                    <span className="text-[11px] text-ink-muted">
                      {formatDateTime(ex.updated_at, locale)}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs text-ink-secondary">
                    <span className="text-ink-muted">{t("examples.customer")}: </span>
                    {ex.customer_says}
                  </p>
                  <p className="mt-1 text-xs text-ink-secondary">
                    <span className="text-ink-muted">{t("examples.answer")}: </span>
                    {ex.assistant_should_say}
                  </p>
                  {ex.why ? (
                    <p className="mt-1 text-[11px] text-ink-muted">
                      {t("examples.why")}: {ex.why}
                    </p>
                  ) : null}
                  <div className="mt-2 flex gap-2">
                    {ex.status !== "approved" ? (
                      <button
                        type="button"
                        disabled={pending}
                        onClick={() => setStatus(ex.id, "approved")}
                        className="rounded-md border border-line-strong bg-surface-overlay px-2.5 py-1 text-[11px] font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
                      >
                        {t("examples.approve")}
                      </button>
                    ) : null}
                    {ex.status !== "disabled" ? (
                      <button
                        type="button"
                        disabled={pending}
                        onClick={() => setStatus(ex.id, "disabled")}
                        className="rounded-md border border-line-strong bg-surface-overlay px-2.5 py-1 text-[11px] font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
                      >
                        {t("examples.disable")}
                      </button>
                    ) : null}
                    <button
                      type="button"
                      disabled={pending}
                      onClick={() => remove(ex.id)}
                      className="rounded-md border border-line-strong bg-surface-overlay px-2.5 py-1 text-[11px] font-medium text-danger hover:bg-surface-hover disabled:opacity-50"
                    >
                      {t("examples.delete")}
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader title={t("examples.add")} />
        <CardBody className="space-y-3">
          <Field label={t("examples.customer")}>
            <textarea
              className={inputClass}
              rows={2}
              value={form.customer_says}
              onChange={(e) => setForm((f) => ({ ...f, customer_says: e.target.value }))}
            />
          </Field>
          <Field label={t("examples.answer")}>
            <textarea
              className={inputClass}
              rows={3}
              value={form.assistant_should_say}
              onChange={(e) => setForm((f) => ({ ...f, assistant_should_say: e.target.value }))}
            />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label={t("examples.language")}>
              <select
                className={inputClass}
                value={form.language}
                onChange={(e) =>
                  setForm((f) => ({ ...f, language: e.target.value }))
                }
              >
                <option value="de">de</option>
                <option value="sq">sq</option>
                <option value="en">en</option>
                <option value="all">all</option>
              </select>
            </Field>
            <Field label={t("examples.scenario")}>
              <input
                className={inputClass}
                value={form.scenario}
                onChange={(e) => setForm((f) => ({ ...f, scenario: e.target.value }))}
              />
            </Field>
          </div>
          <Field label={t("examples.why")}>
            <input
              className={inputClass}
              value={form.why}
              onChange={(e) => setForm((f) => ({ ...f, why: e.target.value }))}
            />
          </Field>
          <Field label={t("examples.status")}>
            <select
              className={inputClass}
              value={form.status}
              onChange={(e) =>
                setForm((f) => ({ ...f, status: e.target.value as "draft" | "approved" }))
              }
            >
              <option value="draft">{t("examples.draft")}</option>
              <option value="approved">{t("examples.approved")}</option>
            </select>
          </Field>
          {error ? <p className="text-xs text-danger">{error}</p> : null}
          <button
            type="button"
            disabled={pending}
            onClick={submit}
            className="rounded-md bg-accent px-4 py-2 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
          >
            {t("examples.add")}
          </button>
        </CardBody>
      </Card>
    </div>
  );
}

// --------------------------------------------------------------------------------------
// Playground
// --------------------------------------------------------------------------------------

interface ChatEntry {
  id: number;
  role: "user" | "assistant";
  text: string;
  turn?: TestTurn;
  blocked?: string | null;
  error?: string;
}

/** Per-reply audio lifecycle for read-aloud/replay (Chat & Listen, V2 §6 A). */
interface ReplyAudioState {
  status: "loading" | "ready" | "playing" | "blocked" | "error";
  src?: string;
  error?: string;
  engine?: string | null;
}

export function PlaygroundPanel({ agent, locale }: StudioProps) {
  const t = translator(locale);
  const router = useRouter();

  const [entries, setEntries] = useState<ChatEntry[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<"draft" | "published">("draft");
  const [modelOverride, setModelOverride] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [correcting, setCorrecting] = useState<number | null>(null);
  const [correction, setCorrection] = useState({ answer: "", why: "" });
  const [note, setNote] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();

  const [readAloud, setReadAloud] = useState(false);
  const [audioByEntry, setAudioByEntry] = useState<Record<number, ReplyAudioState>>({});
  const [activeAudio, setActiveAudio] = useState<{ entryId: number; src: string } | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const nextId = useRef(1);

  const [language, setLanguage] = useState<string>(agent.default_language);
  const languages =
    agent.supported_languages.length > 0 ? agent.supported_languages : [agent.default_language];

  const send = async (message: string) => {
    const trimmed = message.trim();
    if (!trimmed || busy) return;

    const userEntry: ChatEntry = { id: nextId.current++, role: "user", text: trimmed };
    setEntries((prev) => [...prev, userEntry]);
    setInput("");
    setBusy(true);
    setNote(null);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const response = await fetch("/api/console/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          agent_id: agent.id,
          message: trimmed,
          language,
          session_id: sessionId ?? undefined,
          use_published: mode === "published",
          model: modelOverride.trim() || undefined,
        }),
        signal: controller.signal,
      });

      const payload = (await response.json().catch(() => null)) as
        | (TestTurn & { error?: { code?: string; message?: string } })
        | null;

      const apiError =
        payload && typeof payload === "object" && "error" in payload
          ? (payload as { error?: { message?: string } }).error
          : undefined;

      if (!response.ok || !payload || apiError) {
        const message_ = apiError?.message ?? t("playground.error");
        setEntries((prev) => [
          ...prev,
          { id: nextId.current++, role: "assistant", text: "", error: message_ },
        ]);
        return;
      }

      const turn = payload as TestTurn;
      setSessionId(turn.session_id);

      if (turn.blocked_reason === "model_not_connected") {
        setEntries((prev) => [
          ...prev,
          {
            id: nextId.current++,
            role: "assistant",
            text: "",
            blocked: "model_not_connected",
            turn,
          },
        ]);
        return;
      }

      const assistantEntry: ChatEntry = {
        id: nextId.current++,
        role: "assistant",
        text: turn.reply,
        turn,
      };
      setEntries((prev) => [...prev, assistantEntry]);
      if (readAloud && assistantEntry.text) {
        void speak(assistantEntry);
      }
    } catch (error) {
      const aborted = (error as Error)?.name === "AbortError";
      setEntries((prev) => [
        ...prev,
        {
          id: nextId.current++,
          role: "assistant",
          text: "",
          error: aborted ? "stopped" : t("playground.error"),
        },
      ]);
    } finally {
      setBusy(false);
      abortRef.current = null;
    }
  };

  const stop = () => {
    abortRef.current?.abort();
  };

  const stopAudio = () => {
    const el = audioRef.current;
    if (el) {
      el.pause();
      el.currentTime = 0;
    }
    setActiveAudio(null);
    setAudioByEntry((prev) => {
      const next = { ...prev };
      for (const key of Object.keys(next)) {
        const id = Number(key);
        if (next[id]?.status === "playing") next[id] = { ...next[id], status: "ready" };
      }
      return next;
    });
  };

  /**
   * Synthesise ONE existing reply through POST /voice/speak — no model call, no
   * tools, no resubmission (V2 §6 Mode A: replay must never re-run the turn).
   */
  const speak = async (entry: ChatEntry) => {
    if (!entry.text) return;
    stopAudio();
    setAudioByEntry((prev) => ({
      ...prev,
      [entry.id]: { status: "loading" },
    }));
    const result = await voiceSpeakAction(
      entry.text,
      agent.id,
      entry.turn?.language ?? language,
    );
    if (result.error || !result.audioB64) {
      setAudioByEntry((prev) => ({
        ...prev,
        [entry.id]: {
          status: "error",
          error: result.error ?? "Synthesis unavailable.",
          engine: result.engine,
        },
      }));
      return;
    }
    setAudioByEntry((prev) => ({
      ...prev,
      [entry.id]: { status: "ready", src: `data:audio/wav;base64,${result.audioB64}`, engine: result.engine },
    }));
    setActiveAudio({ entryId: entry.id, src: `data:audio/wav;base64,${result.audioB64}` });
  };

  const retry = () => {
    const lastUser = [...entries].reverse().find((e) => e.role === "user");
    if (lastUser) void send(lastUser.text);
  };

  const clear = () => {
    setEntries([]);
    setNote(null);
    setCorrecting(null);
  };

  const newSession = () => {
    clear();
    setSessionId(null);
  };

  const saveCorrection = (entry: ChatEntry) => {
    const previousUser = [...entries]
      .slice(0, entries.indexOf(entry))
      .reverse()
      .find((e) => e.role === "user");
    if (!previousUser || !entry.text) return;

    startTransition(async () => {
      const result = await createExampleAction(agent.id, {
        customer_says: previousUser.text,
        assistant_should_say: correction.answer.trim() || entry.text,
        why: correction.why.trim(),
        language: entry.turn?.language ?? language,
        scenario: "playground-correction",
        status: "draft",
        origin: "correction",
        source_message: previousUser.text,
        source_reply: entry.text,
      });
      if (!result.ok) {
        setNote(result.error ?? "Error");
        return;
      }
      setNote(t("studio.correctionSaved"));
      setCorrecting(null);
      setCorrection({ answer: "", why: "" });
      router.refresh();
    });
  };

  // Autoplay needs a user gesture; when the browser blocks it the entry shows an
  // explicit "Enable sound" action instead of pretending playback started.
  useEffect(() => {
    if (!activeAudio) return;
    const el = audioRef.current;
    if (!el) return;
    el.play()
      .then(() => {
        setAudioByEntry((prev) => {
          const current = prev[activeAudio.entryId];
          if (!current || current.status === "error") return prev;
          return { ...prev, [activeAudio.entryId]: { ...current, status: "playing" } };
        });
      })
      .catch(() => {
        setAudioByEntry((prev) => {
          const current = prev[activeAudio.entryId];
          if (!current || current.status === "error") return prev;
          return { ...prev, [activeAudio.entryId]: { ...current, status: "blocked" } };
        });
      });
  }, [activeAudio]);

  const isPublished = agent.current_version_id !== null;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          title={t("studio.tabPlayground")}
          subtitle={t("playground.neverScripted")}
          action={
            <div className="flex flex-wrap gap-2">
              <select
                className={`${inputClass} !w-auto !py-1 text-xs`}
                value={mode}
                onChange={(e) => setMode(e.target.value as "draft" | "published")}
                disabled={!isPublished && mode === "published"}
              >
                <option value="draft">
                  {t("playground.configDraft")}
                </option>
                <option value="published" disabled={!isPublished}>
                  {t("playground.configPublished")}
                </option>
              </select>
              <button
                type="button"
                onClick={newSession}
                className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
              >
                {t("playground.newSession")}
              </button>
              <button
                type="button"
                onClick={clear}
                className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
              >
                {t("playground.clear")}
              </button>
            </div>
          }
        />
        <CardBody className="space-y-4">
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-ink-muted">
            <label className="flex items-center gap-1.5">
              <span>{t("playground.language")}:</span>
              <select
                id="playground-language"
                aria-label={t("playground.language")}
                value={language}
                onChange={(event) => setLanguage(event.target.value)}
                className="rounded border border-line-strong bg-surface-overlay px-1.5 py-0.5 text-[11px] font-medium text-ink-secondary"
              >
                {languages.map((code) => (
                  <option key={code} value={code}>
                    {code.toUpperCase()}
                  </option>
                ))}
              </select>
            </label>
            <span>
              {t("playground.config")}:{" "}
              <span className="font-medium text-ink-secondary">
                {mode === "published" ? t("playground.configPublished") : t("playground.configDraft")}
              </span>
            </span>
            {modelOverride ? (
              <span>
                {t("playground.modelOverride")}:{" "}
                <span className="font-mono text-ink-secondary">{modelOverride}</span>
              </span>
            ) : null}
            <button
              type="button"
              aria-pressed={readAloud}
              onClick={() => {
                if (readAloud) stopAudio();
                setReadAloud((v) => !v);
              }}
              className={
                readAloud
                  ? "rounded-md border border-accent bg-accent/10 px-2.5 py-1 font-medium text-accent"
                  : "rounded-md border border-line-strong bg-surface-overlay px-2.5 py-1 font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
              }
              title={t("playground.readAloudHint")}
            >
              <svg
                aria-hidden="true"
                viewBox="0 0 16 16"
                className="mr-1 inline h-3 w-3 align-[-2px]"
                fill="currentColor"
              >
                <path d="M8 2.5a.75.75 0 0 1 .7.46l2.7 6.3a.75.75 0 0 1-.7 1.04H5.3a.75.75 0 0 1-.7-1.04l2.7-6.3A.75.75 0 0 1 8 2.5Zm0 9a1.25 1.25 0 1 0 0 2.5 1.25 1.25 0 0 0 0-2.5Z" />
              </svg>
              {t("playground.readAloud")}
            </button>
          </div>

          <div>
            <label className="text-[11px] font-medium text-ink-muted" htmlFor="model-override">
              {t("playground.modelOverride")}
            </label>
            <input
              id="model-override"
              className={`${inputClass} font-mono text-[11px]`}
              value={modelOverride}
              onChange={(e) => setModelOverride(e.target.value)}
              placeholder={agent.llm_model_key ?? "qwen3-1.7b-q4_k_m"}
              spellCheck={false}
            />
            <p className="mt-1 text-[11px] text-ink-muted">
              {t("playground.modelOverrideHint")}
            </p>
          </div>

          <div className="min-h-[12rem] space-y-3 rounded-lg border border-line-subtle bg-surface-overlay p-4">
            {entries.length === 0 ? (
              <EmptyState title={t("playground.empty")} />
            ) : null}
            {entries.map((entry) => {
              if (entry.role === "user") {
                return (
                  <div key={entry.id} className="flex justify-end">
                    <div className="max-w-[80%] rounded-lg bg-accent/10 px-3 py-2 text-sm text-ink-primary">
                      {entry.text}
                    </div>
                  </div>
                );
              }

              if (entry.blocked === "model_not_connected") {
                return (
                  <div key={entry.id} className="max-w-[85%]">
                    <div className="rounded-lg border border-warn/40 bg-warn-soft px-3 py-3">
                      <p className="text-sm font-medium text-ink-primary">
                        {t("playground.blocked")}
                      </p>
                      <p className="mt-1 text-xs text-ink-secondary">
                        {t("playground.blockedHint")}
                      </p>
                      <Link
                        href="/settings/models"
                        className="mt-2 inline-block text-xs font-medium text-accent hover:underline"
                      >
                        {t("playground.gotoModels")} →
                      </Link>
                    </div>
                    {entry.turn ? <TechnicalRow turn={entry.turn} locale={locale} /> : null}
                  </div>
                );
              }

              if (entry.error) {
                return (
                  <div key={entry.id} className="max-w-[80%]">
                    <div className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-sm text-danger">
                      {entry.error === "stopped" ? t("playground.stop") : entry.error}
                    </div>
                  </div>
                );
              }

              return (
                <div key={entry.id} className="max-w-[85%] space-y-1.5">
                  <div className="rounded-lg bg-surface px-3 py-2 text-sm text-ink-primary">
                    {entry.text}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setCorrecting(entry.id);
                        setCorrection({ answer: entry.text, why: "" });
                      }}
                      className="text-[11px] font-medium text-accent hover:underline"
                    >
                      {t("playground.correct")}
                    </button>
                    <button
                      type="button"
                      onClick={() => void speak(entry)}
                      disabled={audioByEntry[entry.id]?.status === "loading"}
                      className="text-[11px] font-medium text-accent hover:underline disabled:opacity-50"
                    >
                      {audioByEntry[entry.id]?.status === "loading"
                        ? t("playground.speaking")
                        : `▶ ${t("playground.replay")}`}
                    </button>
                    {audioByEntry[entry.id]?.status === "playing" ? (
                      <button
                        type="button"
                        onClick={stopAudio}
                        className="text-[11px] font-medium text-ink-secondary hover:text-ink-primary"
                      >
                        ■ {t("playground.stopAudio")}
                      </button>
                    ) : null}
                    {audioByEntry[entry.id]?.status === "blocked" ? (
                      <button
                        type="button"
                        onClick={() => setActiveAudio({ entryId: entry.id, src: audioByEntry[entry.id]?.src ?? "" })}
                        className="text-[11px] font-medium text-warn hover:underline"
                      >
                        {t("playground.enableSound")}
                      </button>
                    ) : null}
                    {entry.turn ? (
                      <details className="text-[11px] text-ink-muted">
                        <summary className="cursor-pointer select-none">
                          {t("playground.technical")}
                        </summary>
                        <TechnicalRow turn={entry.turn} locale={locale} />
                      </details>
                    ) : null}
                  </div>

                  {audioByEntry[entry.id]?.status === "error" ? (
                    <p
                      role="status"
                      className="rounded-md border border-warn/30 bg-warn-soft px-2.5 py-1.5 text-[11px] text-ink-secondary"
                    >
                      <span className="font-semibold text-warn">
                        {t("playground.voiceFailed")}:
                      </span>{" "}
                      {audioByEntry[entry.id]?.error}
                    </p>
                  ) : null}

                  {entry.turn && entry.turn.tool_calls.length > 0 ? (
                    <details className="rounded-md border border-line-subtle bg-surface-overlay px-2.5 py-1.5 text-[11px]">
                      <summary className="cursor-pointer select-none font-medium text-ink-secondary">
                        {t("playground.actions")} ({entry.turn.tool_calls.length})
                      </summary>
                      <ul className="mt-1.5 space-y-1.5">
                        {entry.turn.tool_calls.map((call, index) => (
                          <li key={`${call.name}-${index}`} className="flex flex-wrap items-start gap-2">
                            <span className="font-mono font-medium text-ink-primary">{call.name}</span>
                            <span
                              className={
                                call.ok
                                  ? "rounded px-1.5 py-0.5 text-[10px] font-medium text-ok"
                                  : "rounded px-1.5 py-0.5 text-[10px] font-medium text-danger"
                              }
                            >
                              {call.ok ? t("playground.actionOk") : t("playground.actionFailed")}
                            </span>
                            {call.error ? (
                              <span className="text-danger">{call.error}</span>
                            ) : null}
                            <span className="w-full break-all font-mono text-[10px] text-ink-muted">
                              {JSON.stringify(call.arguments)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </details>
                  ) : null}

                  {correcting === entry.id ? (
                    <div className="space-y-2 rounded-lg border border-line-subtle bg-surface-overlay p-3">
                      <p className="text-[11px] text-ink-muted">
                        {t("playground.correctHint")}
                      </p>
                      <Field label={t("examples.answer")}>
                        <textarea
                          className={inputClass}
                          rows={3}
                          value={correction.answer}
                          onChange={(e) =>
                            setCorrection((c) => ({ ...c, answer: e.target.value }))
                          }
                        />
                      </Field>
                      <Field label={t("examples.why")}>
                        <input
                          className={inputClass}
                          value={correction.why}
                          onChange={(e) =>
                            setCorrection((c) => ({ ...c, why: e.target.value }))
                          }
                        />
                      </Field>
                      <div className="flex gap-2">
                        <button
                          type="button"
                          disabled={pending}
                          onClick={() => saveCorrection(entry)}
                          className="rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
                        >
                          {t("playground.saveCorrection")}
                        </button>
                        <button
                          type="button"
                          onClick={() => setCorrecting(null)}
                          className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
                        >
                          {t("playground.clear")}
                        </button>
                      </div>
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>

          {note ? (
            <p className="text-xs text-ok" role="status">
              {note}
            </p>
          ) : null}

          <div className="flex gap-2">
            <textarea
              className={inputClass}
              rows={2}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void send(input);
                }
              }}
              placeholder={t("playground.placeholder")}
            />
            <div className="flex flex-col gap-2">
              <button
                type="button"
                onClick={() => void send(input)}
                disabled={busy || !input.trim()}
                className="rounded-md bg-accent px-4 py-2 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
              >
                {t("playground.send")}
              </button>
              <button
                type="button"
                onClick={stop}
                disabled={!busy}
                className="rounded-md border border-line-strong bg-surface-overlay px-4 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover disabled:opacity-50"
              >
                {t("playground.stop")}
              </button>
              <button
                type="button"
                onClick={retry}
                disabled={busy || entries.length === 0}
                className="rounded-md border border-line-strong bg-surface-overlay px-4 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover disabled:opacity-50"
              >
                {t("playground.retry")}
              </button>
            </div>
          </div>

          {/* One shared element: only one reply ever plays, and Stop really stops. */}
          {activeAudio ? (
            <audio
              key={activeAudio.src.slice(-64) + activeAudio.entryId}
              ref={audioRef}
              controls
              preload="auto"
              src={activeAudio.src}
              onEnded={() => {
                setAudioByEntry((prev) => {
                  const current = prev[activeAudio.entryId];
                  if (!current) return prev;
                  return { ...prev, [activeAudio.entryId]: { ...current, status: "ready" } };
                });
                setActiveAudio(null);
              }}
              className="w-full"
            />
          ) : null}
        </CardBody>
      </Card>
    </div>
  );
}

function TechnicalRow({ turn, locale }: { turn: TestTurn; locale: Locale }) {
  const t = translator(locale);
  const total = turn.latency?.total_ms;
  return (
    <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-muted">
      <span>
        {t("playground.provider")}: <span className="font-mono">{turn.provider || "—"}</span>
      </span>
      <span>
        {t("playground.model")}: <span className="font-mono">{turn.model ?? "—"}</span>
      </span>
      <span>
        {t("playground.responseVersion")}:{" "}
        <span className="font-mono">
          {turn.config_source}
          {turn.config_version != null ? ` v${turn.config_version}` : ""}
        </span>
      </span>
      {total != null ? (
        <span>
          {t("playground.latency")}: {Math.round(total)} ms
        </span>
      ) : null}
      {turn.tokens > 0 ? (
        <span>
          {t("playground.tokens")}: {turn.tokens}
        </span>
      ) : null}
      <span>
        {t("playground.source")}:{" "}
        {turn.simulated ? (
          <span className="text-warn">{t("playground.sourceSimulated")}</span>
        ) : (
          <span className="text-ok">{t("playground.sourceReal")}</span>
        )}
      </span>
      {turn.language ? <span>{t("playground.language")}: {turn.language}</span> : null}
    </div>
  );
}
