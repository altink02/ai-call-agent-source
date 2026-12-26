/**
 * Shared state shape for the "Talk to your agent" card.
 *
 * Kept out of `app/actions/voice.ts` on purpose: a `"use server"` module may only
 * export async functions, so a constant exported from it throws
 * "A 'use server' file can only export async functions, found object" at
 * runtime (which surfaced as a React #441 error on the Overview page).
 */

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

/** Initial state for `useActionState`. */
export const EMPTY_VOICE_STATE: VoiceTalkState = {
  error: null,
  reply: null,
  language: null,
  simulated: false,
  sessionId: null,
  audioB64: null,
  voice: null,
};
