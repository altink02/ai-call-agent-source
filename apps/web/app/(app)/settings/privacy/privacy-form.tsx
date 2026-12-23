"use client";

import { useState, useTransition } from "react";

import { patchBusinessAction, type SettingsActionState } from "@/app/actions/settings";
import type { BusinessSettings } from "@/lib/types";

const INITIAL: SettingsActionState = { error: null, ok: false };

export function PrivacyForm({ initial }: { initial: BusinessSettings }) {
  const [recording, setRecording] = useState(initial.recording_enabled);
  const [recordingDays, setRecordingDays] = useState(String(initial.recording_retention_days));
  const [transcriptDays, setTranscriptDays] = useState(String(initial.transcript_retention_days));
  const [pii, setPii] = useState(initial.pii_redaction_enabled);
  const [state, startSave] = useTransition();
  const [message, setMessage] = useState<SettingsActionState>(INITIAL);

  function onSave() {
    setMessage(INITIAL);
    startSave(async () => {
      const out = await patchBusinessAction(INITIAL, {
        recording_enabled: recording,
        recording_retention_days: Number(recordingDays),
        transcript_retention_days: Number(transcriptDays),
        pii_redaction_enabled: pii,
      });
      setMessage(out);
    });
  }

  const recordingInvalid = recording && (Number.isNaN(Number(recordingDays)) || Number(recordingDays) < 1);
  const transcriptInvalid = Number.isNaN(Number(transcriptDays)) || Number(transcriptDays) < 1;

  return (
    <div className="space-y-4">
      <label className="flex items-start gap-3 rounded-md border border-line-subtle bg-surface-overlay p-3">
        <input
          type="checkbox"
          checked={recording}
          onChange={(e) => setRecording(e.target.checked)}
          className="mt-0.5 size-4 accent-accent"
        />
        <span className="text-sm">
          <span className="font-medium text-ink-primary">Record call audio</span>
          <span className="block text-ink-muted">
            Off by default. Enabling stores audio locally under the retention window below;
            transcripts are stored separately.
          </span>
        </span>
      </label>

      <div className="grid gap-3 md:grid-cols-2">
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-ink-muted">
            Recording retention (days)
          </label>
          <input
            type="number"
            min={1}
            max={3650}
            value={recordingDays}
            disabled={!recording}
            onChange={(e) => setRecordingDays(e.target.value)}
            className="w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 text-sm text-ink-primary disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-accent"
          />
          {recordingInvalid ? (
            <p className="mt-1 text-xs text-danger">Must be 1–3650 days.</p>
          ) : null}
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-ink-muted">
            Transcript retention (days)
          </label>
          <input
            type="number"
            min={1}
            max={3650}
            value={transcriptDays}
            onChange={(e) => setTranscriptDays(e.target.value)}
            className="w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 text-sm text-ink-primary focus:outline-none focus:ring-2 focus:ring-accent"
          />
          {transcriptInvalid ? (
            <p className="mt-1 text-xs text-danger">Must be 1–3650 days.</p>
          ) : null}
        </div>
      </div>

      <label className="flex items-start gap-3 rounded-md border border-line-subtle bg-surface-overlay p-3">
        <input
          type="checkbox"
          checked={pii}
          onChange={(e) => setPii(e.target.checked)}
          className="mt-0.5 size-4 accent-accent"
        />
        <span className="text-sm">
          <span className="font-medium text-ink-primary">PII redaction in transcripts</span>
          <span className="block text-ink-muted">
            Masks detected personal data (emails, phone numbers, card-like sequences) before
            a transcript is displayed or exported.
          </span>
        </span>
      </label>

      {message.error ? <p className="text-sm text-danger">{message.error}</p> : null}
      {message.ok ? (
        <p className="text-sm text-ok" role="status">
          Privacy settings saved.
        </p>
      ) : null}

      <button
        type="button"
        onClick={onSave}
        disabled={state || recordingInvalid || transcriptInvalid}
        className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent/90 disabled:opacity-50"
      >
        {state ? "Saving…" : "Save privacy settings"}
      </button>
    </div>
  );
}
