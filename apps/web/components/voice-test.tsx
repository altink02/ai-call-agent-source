"use client";

import { useActionState, useEffect, useRef, useState } from "react";

import { voiceTalkAction } from "@/app/actions/voice";
import { EMPTY_VOICE_STATE, type VoiceTalkState } from "@/lib/voice-state";
import { Field, FormError, SubmitButton, inputClass } from "@/components/form-controls";
import { Pill } from "@/components/ui";
import { type Locale, translator } from "@/lib/dictionaries";

export interface VoiceAgentOption {
  id: string;
  name: string;
  defaultLanguage: string;
  languages: string[];
}

/**
 * "Talk to your agent": type a message, get the real console reply, hear it
 * spoken by the local engine.
 *
 * Honesty rules encoded in the render:
 * - `simulated` replies get a visible pill (a scripted stand-in labels itself);
 * - missing TTS shows the engine's reason instead of a play button;
 * - the engine line states the licence and the experimental quality label —
 *   this is espeak-ng formant speech, not a natural voice.
 */
export function VoiceTest({
  locale,
  agents,
}: {
  locale: Locale;
  agents: VoiceAgentOption[];
}) {
  const t = translator(locale);
  const [state, action, pending] = useActionState<VoiceTalkState, FormData>(
    voiceTalkAction,
    EMPTY_VOICE_STATE,
  );
  const [agentId, setAgentId] = useState(agents[0]?.id ?? "");
  const [language, setLanguage] = useState(agents[0]?.defaultLanguage ?? "de");
  const [playBlocked, setPlayBlocked] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const selectedAgent = agents.find((agent) => agent.id === agentId) ?? agents[0];
  const languageOptions =
    selectedAgent && selectedAgent.languages.length > 0
      ? selectedAgent.languages
      : [selectedAgent?.defaultLanguage ?? "de"];
  const audioSrc =
    state.audioB64 && state.voice?.available
      ? `data:audio/wav;base64,${state.audioB64}`
      : null;

  // Autoplay can be blocked when the reply takes longer than the browser's
  // user-activation window; try once, then offer an explicit Play button.
  useEffect(() => {
    if (!audioSrc) {
      setPlayBlocked(false);
      return;
    }
    const el = audioRef.current;
    if (!el) return;
    setPlayBlocked(false);
    el.play().catch(() => setPlayBlocked(true));
  }, [audioSrc, state.sessionId, state.reply]);

  const translate = (key: string): string => {
    try {
      return t(key as Parameters<typeof t>[0]);
    } catch {
      return key;
    }
  };

  if (agents.length === 0) {
    return (
      <p className="text-sm text-ink-secondary">{t("voiceTest.noAgents")}</p>
    );
  }

  const engine = state.voice;

  return (
    <form action={action} className="space-y-4">
      <FormError error={state.error} translate={translate} />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-[1fr_auto] sm:items-end">
        <Field label={t("agents.title")} htmlFor="voice_agent">
          <select
            id="voice_agent"
            name="agent_id"
            value={agentId}
            onChange={(event) => {
              const next = agents.find((agent) => agent.id === event.target.value);
              setAgentId(event.target.value);
              if (next) setLanguage(next.defaultLanguage);
            }}
            className={inputClass}
          >
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t("label.language")} htmlFor="voice_language">
          <select
            id="voice_language"
            name="language"
            value={language}
            onChange={(event) => setLanguage(event.target.value)}
            className={inputClass}
          >
            {languageOptions.map((code) => (
              <option key={code} value={code}>
                {code.toUpperCase()}
              </option>
            ))}
          </select>
        </Field>
        <div className="pb-0.5 text-[11px] text-ink-muted sm:col-span-2">
          {t("voiceTest.subtitle")}
        </div>
      </div>

      <Field label={t("voiceTest.message")} htmlFor="voice_message">
        <textarea
          id="voice_message"
          name="message"
          required
          rows={3}
          maxLength={4000}
          placeholder={t("voiceTest.placeholder")}
          className={inputClass}
        />
      </Field>

      {/* Session continuity: the next turn continues the same console session. */}
      <input type="hidden" name="session_id" value={state.sessionId ?? ""} />

      <SubmitButton pendingLabel={t("voiceTest.thinking")}>
        {t("voiceTest.send")}
      </SubmitButton>

      {state.reply ? (
        <div className="space-y-3 rounded-xl border border-line-subtle bg-surface-overlay p-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-semibold tracking-wide text-ink-muted uppercase">
              {t("voiceTest.reply")}
            </span>
            {state.simulated ? (
              <Pill tone="warn" title={t("honesty.simulated")}>
                {t("voiceTest.simulated")}
              </Pill>
            ) : null}
            {state.language ? <Pill tone="neutral">{state.language}</Pill> : null}
          </div>

          <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-primary">
            {state.reply}
          </p>

          {audioSrc ? (
            <div className="space-y-2">
              {/* Key forces a reload when a new reply arrives, so autoplay plays
                  the *new* audio rather than the previous blob. */}
              <audio
                key={state.sessionId + String(state.reply.length)}
                ref={audioRef}
                controls
                autoPlay
                preload="auto"
                src={audioSrc}
                className="w-full"
              />
              <div className="flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  onClick={() => {
                    const el = audioRef.current;
                    if (!el) return;
                    el.play()
                      .then(() => setPlayBlocked(false))
                      .catch(() => setPlayBlocked(true));
                  }}
                  className="rounded-lg border border-line-subtle px-3 py-1.5 text-xs font-semibold text-ink-primary hover:bg-surface-overlay"
                >
                  ▶ {t("voiceTest.play")}
                </button>
                {playBlocked ? (
                  <span role="status" className="text-[11px] text-warn">
                    {t("voiceTest.autoplayBlocked")}
                  </span>
                ) : null}
              </div>
            </div>
          ) : engine && !engine.available ? (
            <p
              role="status"
              className="rounded-lg border border-warn/30 bg-warn-soft px-3 py-2 text-xs text-ink-secondary"
            >
              <span className="font-semibold">{t("voiceTest.unavailable")}:</span>{" "}
              {engine.reason}
            </p>
          ) : null}

          {engine ? (
            <p className="text-[11px] text-ink-muted">
              {t("voiceTest.engine")}: {engine.engine} {engine.version ?? ""} ·{" "}
              {engine.voice ?? "—"} · {engine.quality} · {engine.licence}
            </p>
          ) : null}
        </div>
      ) : null}

      <p className="text-[11px] leading-relaxed text-ink-muted">{t("voiceTest.note")}</p>
    </form>
  );
}
