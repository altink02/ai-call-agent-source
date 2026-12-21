"use client";

import { useActionState, useState } from "react";

import { voiceTalkAction } from "@/app/actions/voice";
import { EMPTY_VOICE_STATE, type VoiceTalkState } from "@/lib/voice-state";
import { Field, FormError, SubmitButton, inputClass } from "@/components/form-controls";
import { Pill } from "@/components/ui";
import { type Locale, translator } from "@/lib/dictionaries";

export interface VoiceAgentOption {
  id: string;
  name: string;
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
  const audioSrc =
    state.audioB64 && engine?.available ? `data:audio/wav;base64,${state.audioB64}` : null;

  return (
    <form action={action} className="space-y-4">
      <FormError error={state.error} translate={translate} />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-[1fr_auto] sm:items-end">
        <Field label={t("agents.title")} htmlFor="voice_agent">
          <select
            id="voice_agent"
            name="agent_id"
            value={agentId}
            onChange={(event) => setAgentId(event.target.value)}
            className={inputClass}
          >
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
              </option>
            ))}
          </select>
        </Field>
        <div className="pb-0.5 text-[11px] text-ink-muted">{t("voiceTest.subtitle")}</div>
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
            // Key forces a reload when a new reply arrives, so autoplay plays
            // the *new* audio rather than the previous blob.
            <audio
              key={state.sessionId + String(state.reply.length)}
              controls
              autoPlay
              src={audioSrc}
              className="w-full"
            />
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
