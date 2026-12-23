"use server";

/**
 * Voice test action: one round trip to POST /voice/talk — the agent's reply
 * (real console path) plus locally synthesized WAV bytes.
 *
 * The state deliberately keeps the honesty fields from the API: `simulated`
 * (scripted stand-in) and `voice.available`/`reason` (engine missing) are
 * rendered by the UI rather than smoothed over.
 */

import { apiPost } from "@/lib/api";
import { getActionContext } from "@/lib/context";
import {
  EMPTY_VOICE_STATE,
  type VoiceEngineState,
  type VoiceTalkState,
} from "@/lib/voice-state";

export type { VoiceEngineState, VoiceTalkState } from "@/lib/voice-state";

/** Response of POST /voice/speak — synthesis of one fixed reply, no model turn. */
interface VoiceSpeakResponse {
  audio_b64: string | null;
  language: string;
  engine: string | null;
  voice: string | null;
  available: boolean;
  reason: string | null;
  detail: string | null;
  latency_ms: number | null;
}

export interface SpeakResult {
  audioB64: string | null;
  engine: string | null;
  voice: string | null;
  detail: string | null;
  error: string | null;
}

/**
 * Replay / read-aloud for ONE already-approved assistant reply.
 *
 * Calls POST /voice/speak, which runs no language model and no tools — so this
 * can never resubmit the user request, duplicate a ticket or repeat a booking
 * (V2 §6 Mode A). The exact synthesis failure is returned for display next to
 * the reply that still stands as real text.
 */
export async function voiceSpeakAction(
  text: string,
  agentId: string,
  language?: string,
): Promise<SpeakResult> {
  const ctx = await getActionContext();
  if (!ctx) {
    return { audioB64: null, engine: null, voice: null, detail: null, error: "Your session has expired. Sign in again." };
  }
  const body: Record<string, unknown> = { text, agent_id: agentId };
  if (language) body.language = language;

  const result = await apiPost<VoiceSpeakResponse>(
    "/voice/speak",
    { ...ctx, timeoutMs: 30000 },
    body,
  );
  if (!result.ok) {
    return { audioB64: null, engine: null, voice: null, detail: null, error: result.message };
  }
  const data = result.data;
  if (!data.available || !data.audio_b64) {
    return {
      audioB64: null,
      engine: data.engine,
      voice: data.voice,
      detail: data.detail,
      error: data.reason ?? "Synthesis unavailable.",
    };
  }
  return { audioB64: data.audio_b64, engine: data.engine, voice: data.voice, detail: data.detail, error: null };
}

interface VoiceTalkResponse {
  session_id: string;
  reply: string;
  language: string;
  simulated: boolean;
  audio_b64: string | null;
  voice: VoiceEngineState;
}

export async function voiceTalkAction(
  _previous: VoiceTalkState,
  formData: FormData,
): Promise<VoiceTalkState> {
  const ctx = await getActionContext();
  if (!ctx) {
    return { ...EMPTY_VOICE_STATE, error: "Your session has expired. Sign in again." };
  }

  const message = String(formData.get("message") ?? "").trim();
  if (!message) {
    return { ...EMPTY_VOICE_STATE, error: "form.required" };
  }

  const body: Record<string, unknown> = { message };
  const agentId = formData.get("agent_id");
  if (typeof agentId === "string" && agentId) body.agent_id = agentId;
  const sessionId = formData.get("session_id");
  if (typeof sessionId === "string" && sessionId) body.session_id = sessionId;
  const language = formData.get("language");
  if (typeof language === "string" && language) body.language = language;

  // Synthesis plus the console turn can exceed the default 8s read deadline.
  const result = await apiPost<VoiceTalkResponse>(
    "/voice/talk",
    { ...ctx, timeoutMs: 30000 },
    body,
  );
  if (!result.ok) {
    return { ...EMPTY_VOICE_STATE, error: result.message };
  }

  const data = result.data;
  return {
    error: null,
    reply: data.reply,
    language: data.language,
    simulated: data.simulated,
    sessionId: data.session_id,
    audioB64: data.audio_b64,
    voice: data.voice,
  };
}
