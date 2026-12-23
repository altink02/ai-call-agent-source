"use client";

/**
 * Voice Playground (Phase 3) — real microphone conversation inside Agent Studio.
 *
 * Pipeline (shared runtime in apps/api/app/voice): microphone PCM16 → VAD → faster-whisper
 * → Phase-2 agent (same prompt/router as the text playground) → streamed Piper speech.
 * States shown here come from real server events (`state`, `transcript`, `audio`,
 * `audio_stop`, `error`, `turn_metrics`) — never from a timer or a placeholder.
 *
 * Interruption: when the assistant is speaking, a louder local speech burst (or any
 * server-side VAD speech-start) stops playback immediately; every audio chunk carries an
 * utterance id and chunks older than the latest `audio_stop` are dropped, so stale audio
 * can never play after a barge-in. Echo cancellation is requested from the browser and
 * the server raises its VAD threshold while speaking.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { Card, CardBody, CardHeader, Pill } from "@/components/ui";
import { Field, inputClass } from "@/components/form-controls";
import type { AgentDetail } from "@/lib/types";

type Phase =
  | "idle"
  | "connecting"
  | "listening"
  | "understanding"
  | "thinking"
  | "speaking"
  | "interrupted"
  | "disconnected"
  | "error";

type ServerEvent =
  | { type: "session"; session_id: string; language: string; voice_id: string; config_source: string; config_version: number | null }
  | { type: "state"; state: string }
  | {
      type: "transcript";
      role: "user" | "assistant";
      utt: number;
      text: string;
      provider?: string | null;
      model?: string | null;
      simulated?: boolean;
      language?: string;
      confidence?: number | null;
      stt_ms?: number | null;
    }
  | { type: "transcript_empty"; utt: number }
  | { type: "audio"; utt: number; seq: number; sample_rate: number; bytes: number }
  | { type: "audio_stop"; utt: number; reason: string }
  | { type: "audio_end"; utt: number; seq: number }
  | {
      type: "turn_metrics";
      utt: number;
      stt_ms?: number | null;
      ttft_ms?: number | null;
      first_audio_ms?: number | null;
      total_ms?: number | null;
      end_of_turn_ms?: number | null;
      tts_startup_ms?: number | null;
      interrupt_ms?: number | null;
      interrupt_reason?: string | null;
      retrieval_ms?: number | null;
      prompt_ms?: number | null;
      generation_ms?: number | null;
      tool_ms?: number | null;
      validation_ms?: number | null;
      vad_onset_to_end_ms?: number | null;
      first_audio_send_ms?: number | null;
      usage_prompt_tokens?: number | null;
      usage_completion_tokens?: number | null;
    }
  | { type: "interrupt_metrics"; utt: number; reason: string; audio_stop_ms: number }
  | { type: "playback_metrics"; utt: number; queue_ms: number; arrival_ms?: number | null }
  | { type: "playback_started"; utt: number; audible_ms: number | null; estimated?: boolean }
  | { type: "speech_start" }
  | { type: "speech_discarded"; duration_ms: number }
  | { type: "error"; stage: string; message: string; code?: string | null; actionable?: string | null };

interface TranscriptTurn {
  id: string;
  role: "user" | "assistant";
  utt: number;
  text: string;
  provider?: string | null;
  model?: string | null;
}

interface ReadinessItem {
  key: string;
  label: string;
  status: string;
  detail?: string;
  action?: string;
}

interface VoiceInfo {
  id: string;
  language: string;
  name: string;
  size_mb: string;
  /** Per-voice licence pointer (current piper set = GPL-3.0, per-voice audit) */
  license?: string;
  sample_rate?: string;
  dataset?: string;
}

interface Readiness {
  items: ReadinessItem[];
  voices: VoiceInfo[];
  verified: boolean;
}

const PHASE_TONE: Record<Phase, "neutral" | "ok" | "warn" | "danger" | "accent"> = {
  idle: "neutral",
  connecting: "warn",
  listening: "ok",
  understanding: "accent",
  thinking: "accent",
  speaking: "ok",
  interrupted: "warn",
  disconnected: "neutral",
  error: "danger",
};

const PHASE_LABEL: Record<Phase, string> = {
  idle: "Not connected",
  connecting: "Connecting…",
  listening: "Listening",
  understanding: "Understanding…",
  thinking: "Thinking…",
  speaking: "Speaking",
  interrupted: "Interrupted",
  disconnected: "Disconnected",
  error: "Error",
};

const ACTIVE_PHASES: Phase[] = ["connecting", "listening", "understanding", "thinking", "speaking", "interrupted"];

function toPhase(serverState: string): Phase {
  const known: Phase[] = [
    "connecting",
    "listening",
    "understanding",
    "thinking",
    "speaking",
    "interrupted",
    "disconnected",
    "error",
  ];
  return (known as string[]).includes(serverState) ? (serverState as Phase) : "listening";
}

/** Average-decimate Float32 mic samples (native rate, usually 48 kHz) to 16 kHz PCM16. */
function downsampleToPcm16(input: Float32Array, inputRate: number, targetRate = 16000): Int16Array {
  if (inputRate === targetRate) {
    const out = new Int16Array(input.length);
    for (let i = 0; i < input.length; i += 1) {
      const v = Math.max(-1, Math.min(1, input[i]));
      out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
    }
    return out;
  }
  const ratio = inputRate / targetRate;
  const outLength = Math.floor(input.length / ratio);
  const out = new Int16Array(outLength);
  for (let i = 0; i < outLength; i += 1) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.max(start + 1, Math.floor((i + 1) * ratio)));
    let sum = 0;
    for (let j = start; j < end; j += 1) sum += input[j];
    const v = Math.max(-1, Math.min(1, sum / (end - start)));
    out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
  }
  return out;
}

function pcm16ToFloat32(buffer: ArrayBuffer): Float32Array {
  const view = new Int16Array(buffer);
  const out = new Float32Array(view.length);
  for (let i = 0; i < view.length; i += 1) out[i] = view[i] / 32768;
  return out;
}

export function VoicePlaygroundPanel({ agent }: { agent: AgentDetail }) {
  const languages = agent.supported_languages.length > 0 ? agent.supported_languages : [agent.default_language];
  const [language, setLanguage] = useState<string>(agent.default_language);
  const [voiceId, setVoiceId] = useState<string>("");
  const [usePublished, setUsePublished] = useState<boolean>(false);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [readinessError, setReadinessError] = useState<string | null>(null);

  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [transcript, setTranscript] = useState<TranscriptTurn[]>([]);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [deviceId, setDeviceId] = useState<string>("");
  const [muted, setMuted] = useState<boolean>(false);
  const [level, setLevel] = useState<number>(0);
  const [seconds, setSeconds] = useState<number>(0);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [serverInfo, setServerInfo] = useState<{ language: string; voice: string; config: string } | null>(null);
  const [metrics, setMetrics] = useState<{
    stt_ms?: number | null;
    ttft_ms?: number | null;
    first_audio_ms?: number | null;
    total_ms?: number | null;
    end_of_turn_ms?: number | null;
    tts_startup_ms?: number | null;
    interrupt_ms?: number | null;
    retrieval_ms?: number | null;
    prompt_ms?: number | null;
    validation_ms?: number | null;
    vad_onset_to_end_ms?: number | null;
    first_audio_send_ms?: number | null;
    usage_prompt_tokens?: number | null;
    usage_completion_tokens?: number | null;
    playback_queue_ms?: number | null;
    playback_arrival_ms?: number | null;
    playback_audible_ms?: number | null;
  } | null>(null);
  const [micReady, setMicReady] = useState<boolean>(false);
  const [transportReady, setTransportReady] = useState<boolean>(false);
  const [turnCompleted, setTurnCompleted] = useState<boolean>(false);
  const [busyStarting, setBusyStarting] = useState<boolean>(false);

  const wsRef = useRef<WebSocket | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const sinkRef = useRef<GainNode | null>(null);
  const sourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set());
  const phaseRef = useRef<Phase>("idle");
  const mutedRef = useRef<boolean>(false);
  const activeUttRef = useRef<number>(0);
  const pendingMetaRef = useRef<{ utt: number; sampleRate: number } | null>(null);
  const nextStartRef = useRef<number>(0);
  const lastPlaybackMetricUttRef = useRef<number>(0);
  const audioArrivalRef = useRef<{ utt: number; at: number } | null>(null);
  const playbackStartTimerRef = useRef<number | null>(null);
  const localBargeRef = useRef<boolean>(false);
  const transcriptEndRef = useRef<HTMLDivElement | null>(null);
  const pollRef = useRef<number | null>(null);

  useEffect(() => {
    phaseRef.current = phase;
  }, [phase]);
  useEffect(() => {
    mutedRef.current = muted;
  }, [muted]);
  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView({ block: "end" });
  }, [transcript]);

  // -- readiness -----------------------------------------------------------------------

  const loadReadiness = useCallback(async () => {
    try {
      const res = await fetch(`/api/voice/readiness?agent_id=${encodeURIComponent(agent.id)}`, { cache: "no-store" });
      const data = (await res.json()) as Readiness & { error?: { message?: string } };
      if (!res.ok) {
        setReadinessError(data.error?.message ?? "Could not load voice readiness.");
        return;
      }
      setReadiness({ items: data.items ?? [], voices: data.voices ?? [], verified: Boolean(data.verified) });
      setReadinessError(null);
    } catch {
      setReadinessError("Could not load voice readiness.");
    }
  }, [agent.id]);

  useEffect(() => {
    void loadReadiness();
    const timer = window.setInterval(() => void loadReadiness(), 15000);
    return () => window.clearInterval(timer);
  }, [loadReadiness]);

  useEffect(() => {
    if (!voiceId && readiness) {
      // Phase 3.1: only auto-select a voice that speaks the session language.
      // Falling back to "the first installed voice" silently spoke English or
      // Albanian text with German pronunciation; with no match the server now
      // returns a clear voice_language_missing error instead.
      const preferred = readiness.voices.find((v) => v.language === language);
      if (preferred) setVoiceId(preferred.id);
    }
  }, [readiness, language, voiceId]);

  // -- duration timer ------------------------------------------------------------------

  useEffect(() => {
    if (!ACTIVE_PHASES.includes(phase)) return;
    const timer = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(timer);
  }, [phase]);

  // -- playback ------------------------------------------------------------------------

  const stopPlayback = useCallback(() => {
    for (const source of sourcesRef.current) {
      try {
        source.stop();
      } catch {
        /* already stopped */
      }
    }
    sourcesRef.current.clear();
    nextStartRef.current = 0;
    pendingMetaRef.current = null;
    if (playbackStartTimerRef.current !== null) {
      window.clearTimeout(playbackStartTimerRef.current);
      playbackStartTimerRef.current = null;
    }
  }, []);

  const playChunk = useCallback(
    (buffer: ArrayBuffer) => {
      const ctx = ctxRef.current;
      const meta = pendingMetaRef.current;
      if (!ctx || !meta) return;
      if (meta.utt !== activeUttRef.current) return; // stale chunk from an interrupted reply
      const samples = pcm16ToFloat32(buffer);
      if (samples.length === 0) return;
      const audioBuffer = ctx.createBuffer(1, samples.length, meta.sampleRate);
      audioBuffer.getChannelData(0).set(samples);
      const source = ctx.createBufferSource();
      source.buffer = audioBuffer;
      source.connect(ctx.destination);
      const now = ctx.currentTime;
      const startAt = Math.max(now, nextStartRef.current);
      source.start(startAt);
      nextStartRef.current = startAt + audioBuffer.duration;
      sourcesRef.current.add(source);
      if (meta.utt !== lastPlaybackMetricUttRef.current) {
        // First scheduled chunk of this utterance: report the queue delay so the
        // server-side transcript records genuine client playback timing.
        lastPlaybackMetricUttRef.current = meta.utt;
        const queueMs = Math.round(Math.max(0, (startAt - now) * 1000));
        const arrivalAt =
          audioArrivalRef.current?.utt === meta.utt ? audioArrivalRef.current.at : null;
        const arrivalMs =
          arrivalAt !== null ? Math.round(performance.now() - arrivalAt) : null;
        const socket = wsRef.current;
        if (socket && socket.readyState === WebSocket.OPEN) {
          socket.send(
            JSON.stringify({
              type: "playback_metrics",
              utt: meta.utt,
              queue_ms: queueMs,
              arrival_ms: arrivalMs,
            }),
          );
        }
        // Scheduled audible start: fire a timer at the AudioContext startAt.
        // This is an ESTIMATE of audible onset — it proves the schedule was
        // kept, not that a speaker moved air (physical output is measured by
        // nothing here; that stays on the owner's listening checklist).
        if (playbackStartTimerRef.current !== null) {
          window.clearTimeout(playbackStartTimerRef.current);
        }
        const audibleDelayMs = Math.max(0, (startAt - now) * 1000);
        playbackStartTimerRef.current = window.setTimeout(() => {
          playbackStartTimerRef.current = null;
          const audibleMs =
            arrivalAt !== null ? Math.round(performance.now() - arrivalAt) : null;
          const live = wsRef.current;
          if (audibleMs !== null && live && live.readyState === WebSocket.OPEN) {
            live.send(
              JSON.stringify({
                type: "playback_started",
                utt: meta.utt,
                audible_ms: audibleMs,
                estimated: true,
              }),
            );
          }
        }, audibleDelayMs);
      }
      source.onended = () => {
        sourcesRef.current.delete(source);
      };
    },
    [],
  );

  // -- cleanup -------------------------------------------------------------------------

  const teardownAudio = useCallback(() => {
    stopPlayback();
    const processor = processorRef.current;
    if (processor) {
      processor.onaudioprocess = null;
      try {
        processor.disconnect();
      } catch {
        /* ignore */
      }
      processorRef.current = null;
    }
    if (sinkRef.current) {
      try {
        sinkRef.current.disconnect();
      } catch {
        /* ignore */
      }
      sinkRef.current = null;
    }
    if (streamRef.current) {
      for (const track of streamRef.current.getTracks()) track.stop();
      streamRef.current = null;
    }
    if (ctxRef.current) {
      void ctxRef.current.close().catch(() => undefined);
      ctxRef.current = null;
    }
    setLevel(0);
  }, [stopPlayback]);

  const endConversation = useCallback(
    (nextPhase: Phase = "disconnected") => {
      const ws = wsRef.current;
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ type: "end" }));
        } catch {
          /* ignore */
        }
      }
      wsRef.current = null;
      if (pollRef.current) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
      }
      teardownAudio();
      setTransportReady(false);
      setPhase(nextPhase);
    },
    [teardownAudio],
  );

  useEffect(() => {
    return () => {
      const ws = wsRef.current;
      if (ws) {
        try {
          ws.close();
        } catch {
          /* ignore */
        }
      }
      teardownAudio();
    };
  }, [teardownAudio]);

  // -- server events -------------------------------------------------------------------

  const handleEvent = useCallback(
    (msg: ServerEvent) => {
      switch (msg.type) {
        case "session":
          setSessionId(msg.session_id);
          setServerInfo({
            language: msg.language,
            voice: msg.voice_id,
            config: msg.config_source === "published" ? `Published v${msg.config_version ?? "?"}` : "Draft",
          });
          setTransportReady(true);
          break;
        case "state":
          setPhase(toPhase(msg.state));
          if (msg.state !== "speaking") localBargeRef.current = false;
          break;
        case "transcript":
          setTranscript((prev) => [
            ...prev,
            {
              id: `${msg.role}-${msg.utt}-${prev.length}`,
              role: msg.role,
              utt: msg.utt,
              text: msg.text,
              provider: msg.provider ?? null,
              model: msg.model ?? null,
            },
          ]);
          break;
        case "transcript_empty":
          setNotice("No speech was recognised — try again, a little louder.");
          break;
        case "audio":
          if (msg.utt > activeUttRef.current) activeUttRef.current = msg.utt;
          if (audioArrivalRef.current?.utt !== msg.utt) {
            // First chunk of this utterance hit the browser — the origin for
            // arrival→scheduled→audible playback spans (V2 §8).
            audioArrivalRef.current = { utt: msg.utt, at: performance.now() };
          }
          pendingMetaRef.current = { utt: msg.utt, sampleRate: msg.sample_rate };
          break;
        case "audio_stop":
          activeUttRef.current = Math.max(activeUttRef.current, msg.utt);
          stopPlayback();
          break;
        case "audio_end":
          break;
        case "turn_metrics":
          setMetrics({
            stt_ms: msg.stt_ms,
            ttft_ms: msg.ttft_ms,
            first_audio_ms: msg.first_audio_ms,
            total_ms: msg.total_ms,
            end_of_turn_ms: msg.end_of_turn_ms,
            tts_startup_ms: msg.tts_startup_ms,
            interrupt_ms: msg.interrupt_ms,
            retrieval_ms: msg.retrieval_ms,
            prompt_ms: msg.prompt_ms,
            validation_ms: msg.validation_ms,
            vad_onset_to_end_ms: msg.vad_onset_to_end_ms,
            first_audio_send_ms: msg.first_audio_send_ms,
            usage_prompt_tokens: msg.usage_prompt_tokens,
            usage_completion_tokens: msg.usage_completion_tokens,
          });
          setTurnCompleted(true);
          setNotice(null);
          break;
        case "playback_metrics":
          // Client-side truth: how long the first chunk of this utterance waited
          // in the AudioContext queue before audible playback started, plus the
          // arrival→schedule span measured on the same performance.now() clock.
          setMetrics((prev) => ({
            ...(prev ?? {}),
            playback_queue_ms: msg.queue_ms,
            playback_arrival_ms: msg.arrival_ms ?? null,
          }));
          break;
        case "playback_started":
          setMetrics((prev) => ({
            ...(prev ?? {}),
            playback_audible_ms: msg.audible_ms,
          }));
          break;
        case "interrupt_metrics":
          setMetrics((prev) => ({ ...(prev ?? {}), interrupt_ms: msg.audio_stop_ms }));
          break;
        case "error":
          setError(msg.actionable ? `${msg.message} ${msg.actionable}` : msg.message);
          break;
        default:
          break;
      }
    },
    [stopPlayback],
  );

  // -- start ---------------------------------------------------------------------------

  const start = useCallback(async () => {
    if (busyStarting || ACTIVE_PHASES.includes(phase)) return;
    setBusyStarting(true);
    setError(null);
    setNotice(null);
    setTranscript([]);
    setMetrics(null);
    setSeconds(0);
    setSessionId(null);
    setServerInfo(null);
    setPhase("connecting");
    activeUttRef.current = 0;
    localBargeRef.current = false;

    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        setError("This browser does not expose microphone access. Use Chrome or Edge on http://127.0.0.1:3000.");
        setPhase("error");
        return;
      }

      const ticketRes = await fetch("/api/voice/ticket", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          agent_id: agent.id,
          language,
          voice_id: voiceId || null,
          use_published: usePublished,
        }),
      });
      const ticketData = (await ticketRes.json()) as { ws_url?: string; error?: { message?: string } };
      if (!ticketRes.ok || !ticketData.ws_url) {
        setError(ticketData.error?.message ?? "Could not create a voice session.");
        setPhase("error");
        return;
      }

      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
            echoCancellation: true,
            // Browser noise suppression degrades accented/quiet speech for the
            // recognizer; keep echo cancellation and gain control only.
            noiseSuppression: false,
            autoGainControl: true,
            channelCount: 1,
          },
        });
      } catch (err) {
        const name = err instanceof DOMException ? err.name : "";
        if (name === "NotAllowedError" || name === "SecurityError") {
          setError(
            "Microphone permission was denied. Click the lock/site icon in the browser's address bar, allow the microphone, then press Start conversation again.",
          );
        } else if (name === "NotFoundError" || name === "OverconstrainedError") {
          setError("No microphone was found. Connect a microphone (or pick another input device) and try again.");
        } else {
          setError(`The microphone could not be opened: ${err instanceof Error ? err.message : String(err)}`);
        }
        setPhase("error");
        return;
      }
      streamRef.current = stream;
      setMicReady(true);
      try {
        const all = await navigator.mediaDevices.enumerateDevices();
        setDevices(all.filter((d) => d.kind === "audioinput"));
      } catch {
        /* device labels are optional */
      }

      const ctx = new AudioContext();
      ctxRef.current = ctx;
      if (ctx.state === "suspended") await ctx.resume();
      const source = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      const sink = ctx.createGain();
      sink.gain.value = 0;
      processorRef.current = processor;
      sinkRef.current = sink;
      const inputRate = ctx.sampleRate;

      processor.onaudioprocess = (evt) => {
        const channel = evt.inputBuffer.getChannelData(0);
        let sumSquares = 0;
        for (let i = 0; i < channel.length; i += 1) sumSquares += channel[i] * channel[i];
        const rms = Math.sqrt(sumSquares / Math.max(1, channel.length));
        setLevel((prev) => prev * 0.6 + rms * 0.4);
        const ws = wsRef.current;
        if (!ws || ws.readyState !== WebSocket.OPEN) return;
        if (phaseRef.current === "speaking" && rms > 0.085 && !localBargeRef.current) {
          localBargeRef.current = true;
          stopPlayback();
          try {
            ws.send(JSON.stringify({ type: "barge_in" }));
          } catch {
            /* ignore */
          }
        }
        if (mutedRef.current) return;
        const pcm = downsampleToPcm16(channel, inputRate);
        try {
          ws.send(pcm.buffer as ArrayBuffer);
        } catch {
          /* socket closing */
        }
      };
      source.connect(processor);
      processor.connect(sink);
      sink.connect(ctx.destination);

      const ws = new WebSocket(ticketData.ws_url);
      ws.binaryType = "arraybuffer";
      wsRef.current = ws;
      ws.onmessage = (event: MessageEvent) => {
        if (typeof event.data === "string") {
          try {
            handleEvent(JSON.parse(event.data) as ServerEvent);
          } catch {
            /* ignore malformed frame */
          }
          return;
        }
        if (event.data instanceof ArrayBuffer) playChunk(event.data);
      };
      ws.onerror = () => {
        setError("The voice connection failed. Check that the API is running on 127.0.0.1:8000 and try again.");
        if (phaseRef.current !== "idle") setPhase("error");
      };
      ws.onclose = () => {
        if (wsRef.current === ws) wsRef.current = null;
        if (ACTIVE_PHASES.includes(phaseRef.current)) {
          setTransportReady(false);
          teardownAudio();
          setPhase("disconnected");
        }
      };
    } catch (err) {
      setError(`Could not start the voice session: ${err instanceof Error ? err.message : String(err)}`);
      setPhase("error");
    } finally {
      setBusyStarting(false);
    }
  }, [agent.id, busyStarting, deviceId, handleEvent, language, phase, playChunk, stopPlayback, teardownAudio, usePublished, voiceId]);

  const stopAssistantSpeech = useCallback(() => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(JSON.stringify({ type: "stop_playback" }));
      } catch {
        /* ignore */
      }
    }
    stopPlayback();
  }, [stopPlayback]);

  const testSpeaker = useCallback(async () => {
    try {
      const ctx = ctxRef.current ?? new AudioContext();
      if (ctx.state === "suspended") await ctx.resume();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = 523.25;
      gain.gain.value = 0.12;
      osc.connect(gain);
      gain.connect(ctx.destination);
      const now = ctx.currentTime;
      osc.start(now);
      osc.stop(now + 0.45);
      if (!ctxRef.current) window.setTimeout(() => void ctx.close().catch(() => undefined), 800);
    } catch {
      setError("Could not play the speaker test sound.");
    }
  }, []);

  const active = ACTIVE_PHASES.includes(phase);
  const mm = String(Math.floor(seconds / 60)).padStart(2, "0");
  const ss = String(seconds % 60).padStart(2, "0");

  const effectiveItems: ReadinessItem[] = (readiness?.items ?? []).map((item) => {
    if (item.key === "microphone" && micReady) {
      return { ...item, status: "ready", detail: "Microphone permission granted in this browser." };
    }
    if (item.key === "transport" && transportReady) {
      return { ...item, status: "ready", detail: "Voice WebSocket connected." };
    }
    if (item.key === "verified" && turnCompleted) {
      return { ...item, status: "ready", detail: "A real spoken turn produced a real reply and synthesized audio." };
    }
    return item;
  });

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,380px)]">
      <Card>
        <CardHeader
          title="Voice Playground"
          subtitle="Press Start conversation and speak into your microphone. The agent listens, thinks with the selected model, and answers with the selected neural voice."
        />
        <CardBody className="space-y-4">
          {/* Configuration summary */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <Field label="Language" htmlFor="voice_language">
              <select
                id="voice_language"
                value={language}
                onChange={(e) => setLanguage(e.target.value)}
                disabled={active}
                className={inputClass}
              >
                {languages.map((code) => (
                  <option key={code} value={code}>
                    {code === "de" ? "Deutsch (de)" : code === "sq" ? "Shqip (sq)" : code === "en" ? "English (en)" : code}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Voice" htmlFor="voice_voice">
              <select
                id="voice_voice"
                value={voiceId}
                onChange={(e) => setVoiceId(e.target.value)}
                disabled={active}
                className={inputClass}
              >
                <option value="">Automatic for the language</option>
                {(readiness?.voices ?? []).filter((v) => v.language === language).map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.id} ({v.language}, {v.size_mb} MB
                    {v.sample_rate ? `, ${v.sample_rate} Hz` : ''}
                    {v.dataset ? `, ${v.dataset}` : ''})
                  </option>
                ))}
                {(readiness?.voices ?? []).every((v) => v.language !== language) ? (
                  <option value="" disabled>
                    No {language} voice installed — see readiness below
                  </option>
                ) : null}
              </select>
            </Field>
            <Field label="Microphone" htmlFor="voice_mic">
              <select
                id="voice_mic"
                value={deviceId}
                onChange={(e) => setDeviceId(e.target.value)}
                disabled={active}
                className={inputClass}
              >
                <option value="">System default</option>
                {devices.map((d, i) => (
                  <option key={d.deviceId || i} value={d.deviceId}>
                    {d.label || `Microphone ${i + 1}`}
                  </option>
                ))}
              </select>
            </Field>
          </div>

          <label className="flex items-center gap-2 text-xs text-ink-secondary">
            <input type="checkbox" checked={usePublished} onChange={(e) => setUsePublished(e.target.checked)} disabled={active} />
            Test the published version (leave off to test the current draft)
          </label>

          {/* Main control area */}
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line-subtle bg-surface-overlay p-4">
            {!active ? (
              <button
                type="button"
                onClick={() => void start()}
                disabled={busyStarting}
                className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-white hover:opacity-90 disabled:opacity-60"
              >
                {busyStarting ? "Starting…" : "Start conversation"}
              </button>
            ) : (
              <button
                type="button"
                onClick={() => endConversation("disconnected")}
                className="rounded-lg border border-danger/40 bg-danger/10 px-4 py-2 text-sm font-semibold text-danger hover:bg-danger/20"
              >
                End conversation
              </button>
            )}
            <button
              type="button"
              onClick={() => setMuted((m) => !m)}
              disabled={!active}
              className="rounded-lg border border-line-strong bg-surface-overlay px-3 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover disabled:opacity-50"
            >
              {muted ? "Unmute microphone" : "Mute microphone"}
            </button>
            <button
              type="button"
              onClick={stopAssistantSpeech}
              disabled={!active}
              className="rounded-lg border border-line-strong bg-surface-overlay px-3 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover disabled:opacity-50"
            >
              Stop assistant speech
            </button>
            <button
              type="button"
              onClick={() => void testSpeaker()}
              className="rounded-lg border border-line-strong bg-surface-overlay px-3 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
            >
              Test speaker
            </button>
            <div className="ml-auto flex items-center gap-2">
              <Pill tone={PHASE_TONE[phase]}>{PHASE_LABEL[phase]}</Pill>
              <span className="tabular text-xs text-ink-muted">{mm}:{ss}</span>
            </div>
          </div>

          {/* Input level */}
          <div className="space-y-1">
            <div className="flex items-center justify-between text-[11px] text-ink-muted">
              <span>Microphone level{muted ? " (muted — not sent)" : ""}</span>
              <span>{Math.min(100, Math.round(level * 400))}%</span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-surface-hover">
              <div
                className={`h-full transition-[width] duration-75 ${level > 0.085 && phase === "speaking" ? "bg-warn" : "bg-accent"}`}
                style={{ width: `${Math.min(100, level * 400)}%` }}
              />
            </div>
          </div>

          {error ? (
            <p role="alert" className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">
              {error}
            </p>
          ) : null}
          {notice ? (
            <p role="status" className="rounded-lg border border-line-subtle bg-surface-overlay px-3 py-2 text-xs text-ink-secondary">
              {notice}
            </p>
          ) : null}

          {/* Transcript */}
          <div className="rounded-xl border border-line-subtle">
            <div className="flex items-center justify-between border-b border-line-subtle px-4 py-2">
              <span className="text-[11px] font-semibold tracking-wide text-ink-muted uppercase">Live transcript</span>
              <span className="text-[11px] text-ink-muted">
                {serverInfo
                  ? `${serverInfo.language.toUpperCase()} · ${serverInfo.voice} · ${serverInfo.config}`
                  : "Not connected"}
              </span>
            </div>
            <div className="max-h-80 min-h-32 space-y-3 overflow-y-auto p-4">
              {transcript.length === 0 ? (
                <p className="text-xs text-ink-muted">
                  {active
                    ? "Listening… say something like “Guten Tag, wann haben Sie samstags geöffnet?”"
                    : "The conversation transcript will appear here once you start talking."}
                </p>
              ) : (
                transcript.map((turn) => (
                  <div
                    key={turn.id}
                    className={`max-w-[92%] rounded-xl px-3 py-2 text-sm ${
                      turn.role === "user"
                        ? "ml-auto border border-accent/30 bg-accent/10 text-ink-primary"
                        : "border border-line-subtle bg-surface-overlay text-ink-primary"
                    }`}
                  >
                    <div className="mb-0.5 text-[10px] font-semibold tracking-wide text-ink-muted uppercase">
                      {turn.role === "user" ? "You" : "Assistant"}
                      {turn.role === "assistant" && turn.model ? ` · ${turn.provider ?? "model"} / ${turn.model}` : ""}
                    </div>
                    <p className="whitespace-pre-wrap leading-relaxed">{turn.text}</p>
                  </div>
                ))
              )}
              <div ref={transcriptEndRef} />
            </div>
          </div>

          {/* Advanced diagnostics */}
          <details className="rounded-xl border border-line-subtle bg-surface-overlay px-4 py-3 text-xs text-ink-secondary">
            <summary className="cursor-pointer font-medium text-ink-secondary">Advanced diagnostics</summary>
            <dl className="mt-3 grid grid-cols-1 gap-1 sm:grid-cols-2">
              <div><dt className="inline text-ink-muted">Model: </dt><dd className="inline">{agent.llm_model_key ?? "not set"}</dd></div>
              <div><dt className="inline text-ink-muted">Session: </dt><dd className="inline">{sessionId ?? "—"}</dd></div>
              <div><dt className="inline text-ink-muted">STT latency: </dt><dd className="inline">{metrics?.stt_ms != null ? `${metrics.stt_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">First token: </dt><dd className="inline">{metrics?.ttft_ms != null ? `${metrics.ttft_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">Speech end → first audio: </dt><dd className="inline">{metrics?.first_audio_ms != null ? `${metrics.first_audio_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">Total response: </dt><dd className="inline">{metrics?.total_ms != null ? `${metrics.total_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">End-of-turn detect: </dt><dd className="inline">{metrics?.end_of_turn_ms != null ? `${metrics.end_of_turn_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">Knowledge retrieval: </dt><dd className="inline">{metrics?.retrieval_ms != null ? `${metrics.retrieval_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">Prompt build: </dt><dd className="inline">{metrics?.prompt_ms != null ? `${metrics.prompt_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">Fact/safety validation: </dt><dd className="inline">{metrics?.validation_ms != null ? `${metrics.validation_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">VAD detection (onset → end): </dt><dd className="inline">{metrics?.vad_onset_to_end_ms != null ? `${metrics.vad_onset_to_end_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">First frame transport (server): </dt><dd className="inline">{metrics?.first_audio_send_ms != null ? `${metrics.first_audio_send_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">TTS startup (first phrase): </dt><dd className="inline">{metrics?.tts_startup_ms != null ? `${metrics.tts_startup_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">Client playback queue: </dt><dd className="inline">{metrics?.playback_queue_ms != null ? `${metrics.playback_queue_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">First chunk received → scheduled: </dt><dd className="inline">{metrics?.playback_arrival_ms != null ? `${metrics.playback_arrival_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">First audible playback (estimated): </dt><dd className="inline">{metrics?.playback_audible_ms != null ? `${metrics.playback_audible_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">Interrupt → audio_stop: </dt><dd className="inline">{metrics?.interrupt_ms != null ? `${metrics.interrupt_ms} ms` : "—"}</dd></div>
              <div><dt className="inline text-ink-muted">Prompt / reply tokens: </dt><dd className="inline">{metrics?.usage_prompt_tokens != null ? `${metrics.usage_prompt_tokens} / ${metrics.usage_completion_tokens ?? "—"}` : "—"}</dd></div>
            </dl>
            <p className="mt-2 text-[11px] text-ink-muted">
              Recording is off. The transcript stays in memory only (lost when the API restarts).
            </p>
          </details>
        </CardBody>
      </Card>

      {/* Readiness */}
      <Card>
        <CardHeader title="Voice readiness" subtitle="Every dependency the microphone conversation needs, checked against the real runtime." />
        <CardBody className="space-y-3">
          {readinessError ? <p className="text-xs text-danger">{readinessError}</p> : null}
          {!readiness && !readinessError ? <p className="text-xs text-ink-muted">Checking…</p> : null}
          {effectiveItems.map((item) => {
            const tone =
              item.status === "ready" ? "ok" : item.status === "client" ? "neutral" : item.status === "failed" ? "danger" : "warn";
            const label =
              item.status === "ready"
                ? "Ready"
                : item.status === "client"
                  ? "Checked live"
                  : item.status === "not_installed"
                    ? "Not installed"
                    : item.status === "not_tested"
                      ? "Not tested"
                      : item.status === "failed"
                        ? "Failed"
                        : "Missing";
            return (
              <div key={item.key} className="rounded-lg border border-line-subtle p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-ink-primary">{item.label}</span>
                  <Pill tone={tone}>{label}</Pill>
                </div>
                {item.detail ? <p className="mt-1 text-[11px] text-ink-secondary">{item.detail}</p> : null}
                {item.action && item.status !== "ready" ? (
                  <p className="mt-1 text-[11px] text-ink-muted">Next: {item.action}</p>
                ) : null}
              </div>
            );
          })}
          <button
            type="button"
            onClick={() => void loadReadiness()}
            className="rounded-lg border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
          >
            Check again
          </button>
        </CardBody>
      </Card>
    </div>
  );
}
