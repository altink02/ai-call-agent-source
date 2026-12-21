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

export interface VoiceEngineState {
  engine: string;
  version: string | null;
  voice: string | null;
  licence: string;
  quality: string;
  available: boolean;
  reason: string | null;
}

export interface VoiceTalkState {
  error: string | null;
  reply: string | null;
  language: string | null;
  simulated: boolean;
  sessionId: string | null;
  audioB64: string | null;
  voice: VoiceEngineState | null;
}

/** Initial state for `useActionState` — exported so components need no local copy. */
export const EMPTY_VOICE_STATE: VoiceTalkState = {
  error: null,
  reply: null,
  language: null,
  simulated: false,
  sessionId: null,
  audioB64: null,
  voice: null,
};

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
