"use client";

import { useState, useTransition } from "react";

import {
  getWhatsAppAction,
  registerWhatsAppWebhookAction,
  saveWhatsAppAction,
  testWhatsAppAction,
  type SettingsActionState,
  type WhatsAppSavePayload,
} from "@/app/actions/settings";
import type {
  WhatsAppChannelView,
  WhatsAppTestResult,
  WhatsAppWebhookResult,
} from "@/lib/types";

const INITIAL: SettingsActionState = { error: null, ok: false };

/**
 * WhatsApp channel configuration form (V2 §11).
 *
 * Five separate, honestly-labelled actions — nothing here sends a message,
 * registers anything, or changes behaviour until its own button is pressed:
 *   Save (writes config only) · Test connection (read-only Graph GET) ·
 *   Register webhook (explicit Meta subscription) · Enable inbound (stored
 *   flag honoured by the receiver) · live test (external — never claimed).
 */
export function WhatsAppConfig({ initial }: { initial: WhatsAppChannelView }) {
  const [channel, setChannel] = useState<WhatsAppChannelView>(initial);
  const [form, setForm] = useState({
    phone_number_id: initial.phone_number_id,
    display_phone_number: initial.display_phone_number,
    business_country: initial.business_country,
    graph_version: initial.graph_version,
    meta_app_id: initial.meta_app_id,
    callback_url: initial.callback_url,
    default_language: initial.default_language,
    token: "",
    app_secret: "",
    verify_token: "",
  });
  const [inbound, setInbound] = useState(initial.inbound_enabled);
  const [saveState, startSave] = useTransition();
  const [message, setMessage] = useState<SettingsActionState>(INITIAL);
  const [testResult, setTestResult] = useState<WhatsAppTestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);
  const [webhookResult, setWebhookResult] = useState<WhatsAppWebhookResult | null>(null);
  const [webhookError, setWebhookError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"test" | "webhook" | null>(null);

  function set<K extends keyof typeof form>(key: K, value: string) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  function onSave() {
    setMessage(INITIAL);
    const payload: WhatsAppSavePayload = {
      phone_number_id: form.phone_number_id.trim() || undefined,
      display_phone_number: form.display_phone_number.trim() || undefined,
      business_country: form.business_country.trim().toUpperCase() || undefined,
      graph_version: form.graph_version.trim() || undefined,
      meta_app_id: form.meta_app_id.trim() || undefined,
      callback_url: form.callback_url.trim() || undefined,
      default_language: form.default_language || undefined,
      inbound_enabled: inbound,
      token: form.token || undefined,
      app_secret: form.app_secret || undefined,
      verify_token: form.verify_token || undefined,
    };
    startSave(async () => {
      const state = await saveWhatsAppAction(INITIAL, payload);
      setMessage(state);
      if (state.ok) {
        // Clear the write-only fields — the values live in the vault now.
        setForm((prev) => ({ ...prev, token: "", app_secret: "", verify_token: "" }));
        const reloaded = await getWhatsAppAction();
        if (reloaded.ok) setChannel(reloaded.channel);
      }
    });
  }

  async function onTest() {
    setBusy("test");
    setTestError(null);
    setTestResult(null);
    try {
      const out = await testWhatsAppAction();
      if (out.ok) setTestResult(out.result);
      else setTestError(out.error);
      const reloaded = await getWhatsAppAction();
      if (reloaded.ok) setChannel(reloaded.channel);
    } finally {
      setBusy(null);
    }
  }

  async function onWebhook() {
    setBusy("webhook");
    setWebhookError(null);
    setWebhookResult(null);
    try {
      const out = await registerWhatsAppWebhookAction();
      if (out.ok) setWebhookResult(out.result);
      else setWebhookError(out.error);
      const reloaded = await getWhatsAppAction();
      if (reloaded.ok) setChannel(reloaded.channel);
    } finally {
      setBusy(null);
    }
  }

  const maskedRow = (label: string, mask: { set: boolean; masked: string | null }) => (
    <div className="flex items-center justify-between rounded-md border border-line-subtle bg-surface-overlay px-3 py-2 text-sm">
      <span className="text-ink-secondary">{label}</span>
      <span className={mask.set ? "font-medium text-ok" : "text-ink-muted"}>
        {mask.set ? `Saved (${mask.masked})` : "Not set"}
      </span>
    </div>
  );

  return (
    <div className="space-y-5">
      {/* ---------------------------------------------------------------- identity */}
      <div className="grid gap-3 md:grid-cols-2">
        <Field
          label="Phone number ID"
          hint="Meta App → WhatsApp → API Setup"
          value={form.phone_number_id}
          onChange={(v) => set("phone_number_id", v)}
          placeholder="123456789012345"
        />
        <Field
          label="Business phone number"
          hint="E.164 — required to register the inbound webhook mapping"
          value={form.display_phone_number}
          onChange={(v) => set("display_phone_number", v)}
          placeholder="+4930123456"
        />
        <Field
          label="Business country"
          hint="ISO code Meta needs for calling eligibility"
          value={form.business_country}
          onChange={(v) => set("business_country", v)}
          placeholder="DE"
          maxLength={2}
        />
        <Field
          label="Graph API version"
          hint="Pinned transport version"
          value={form.graph_version}
          onChange={(v) => set("graph_version", v)}
          placeholder="v23.0"
        />
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-ink-muted">
            Default language
          </label>
          <select
            value={form.default_language}
            onChange={(e) => set("default_language", e.target.value)}
            className="w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 text-sm text-ink-primary focus:outline-none focus:ring-2 focus:ring-accent"
          >
            <option value="">— not set —</option>
            <option value="de">German</option>
            <option value="sq">Albanian</option>
            <option value="en">English (US)</option>
          </select>
        </div>
      </div>

      {/* ---------------------------------------------------------------- secrets */}
      <div className="space-y-2">
        <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
          Credentials — write-only, stored encrypted, never read back
        </p>
        <div className="grid gap-3 md:grid-cols-3">
          <Field
            label="Permanent access token"
            hint={channel.token.set ? `Currently saved (${channel.token.masked})` : "System-user token"}
            value={form.token}
            onChange={(v) => set("token", v)}
            placeholder={channel.token.set ? "•••• leave blank to keep" : "EAAG…"}
            type="password"
          />
          <Field
            label="App secret"
            hint={channel.app_secret.set ? "Currently saved" : "App settings → Basic"}
            value={form.app_secret}
            onChange={(v) => set("app_secret", v)}
            placeholder={channel.app_secret.set ? "•••• leave blank to keep" : ""}
            type="password"
          />
          <Field
            label="Webhook verify token"
            hint={channel.verify_token.set ? "Currently saved" : "Your chosen challenge string"}
            value={form.verify_token}
            onChange={(v) => set("verify_token", v)}
            placeholder={channel.verify_token.set ? "•••• leave blank to keep" : ""}
            type="password"
          />
        </div>
        <div className="grid gap-2 md:grid-cols-3">
          {maskedRow("Access token", channel.token)}
          {maskedRow("App secret", channel.app_secret)}
          {maskedRow("Verify token", channel.verify_token)}
        </div>
      </div>

      {/* ---------------------------------------------------------------- webhook */}
      <div className="grid gap-3 md:grid-cols-2">
        <Field
          label="Meta App ID"
          hint="Needed only for webhook registration"
          value={form.meta_app_id}
          onChange={(v) => set("meta_app_id", v)}
          placeholder=""
        />
        <Field
          label="Callback URL"
          hint="Public HTTPS endpoint Meta will challenge"
          value={form.callback_url}
          onChange={(v) => set("callback_url", v)}
          placeholder="https://…/api/v1/whatsapp/webhook"
        />
      </div>

      {/* ---------------------------------------------------------------- inbound */}
      <label className="flex items-start gap-3 rounded-md border border-line-subtle bg-surface-overlay p-3">
        <input
          type="checkbox"
          checked={inbound}
          onChange={(e) => setInbound(e.target.checked)}
          className="mt-0.5 size-4 accent-accent"
        />
        <span className="text-sm">
          <span className="font-medium text-ink-primary">Enable inbound webhook handling</span>
          <span className="block text-ink-muted">
            When off, signed webhooks are acknowledged and ignored — nothing is acted on.
            When on, inbound events are processed for this tenant only.
          </span>
        </span>
      </label>

      {/* ---------------------------------------------------------------- actions */}
      {message.error ? <p className="text-sm text-danger">{message.error}</p> : null}
      {message.ok ? (
        <p className="text-sm text-ok" role="status">
          Configuration saved. Nothing was sent to Meta — use the actions below explicitly.
        </p>
      ) : null}

      <div className="flex flex-wrap gap-3">
        <button
          type="button"
          onClick={onSave}
          disabled={saveState}
          className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent/90 disabled:opacity-50"
        >
          {saveState ? "Saving…" : "Save configuration"}
        </button>
        <button
          type="button"
          onClick={onTest}
          disabled={busy !== null}
          className="rounded-md border border-line-strong bg-surface-raised px-4 py-2 text-sm font-medium text-ink-primary hover:bg-surface-hover disabled:opacity-50"
        >
          {busy === "test" ? "Checking…" : "Test connection"}
        </button>
        <button
          type="button"
          onClick={onWebhook}
          disabled={busy !== null}
          className="rounded-md border border-line-strong bg-surface-raised px-4 py-2 text-sm font-medium text-ink-primary hover:bg-surface-hover disabled:opacity-50"
        >
          {busy === "webhook" ? "Registering…" : "Register webhook"}
        </button>
      </div>
      <dl className="grid gap-x-6 gap-y-1 rounded-md border border-line-subtle bg-surface-overlay p-3 text-xs md:grid-cols-2">
        <div className="flex gap-2">
          <dt className="font-semibold text-ink-secondary">Save configuration</dt>
          <dd className="text-ink-muted">changes local configuration only — nothing is sent</dd>
        </div>
        <div className="flex gap-2">
          <dt className="font-semibold text-ink-secondary">Test connection</dt>
          <dd className="text-ink-muted">read-only Graph lookup — sends no message</dd>
        </div>
        <div className="flex gap-2">
          <dt className="font-semibold text-ink-secondary">Register webhook</dt>
          <dd className="text-warn">
            changes Meta&apos;s external subscription — never runs automatically
          </dd>
        </div>
        <div className="flex gap-2">
          <dt className="font-semibold text-ink-secondary">Enable inbound</dt>
          <dd className="text-ink-muted">changes this application&apos;s behaviour only</dd>
        </div>
      </dl>
      <p className="text-xs text-ink-muted">
        Test connection performs a read-only Graph API lookup of the phone-number object — it
        never sends a message. Webhook registration calls Meta&apos;s subscription API and
        reports its real answer; the state flips to <strong>verified</strong> only when Meta
        later proves control of the callback URL with a matching verify-token challenge.
      </p>

      {/* ---------------------------------------------------------------- results */}
      <div className="space-y-2" aria-live="polite">
        {testError ? <p className="text-sm text-danger">{testError}</p> : null}
        {testResult ? (
          <p
            className={`rounded-md border p-3 text-sm ${
              testResult.ok
                ? "border-ok/40 bg-ok-soft text-ok"
                : "border-warn/40 bg-warn-soft text-warn"
            }`}
          >
            <span className="font-semibold">
              {testResult.ok ? "Connection verified" : "Connection not verified"}:
            </span>{" "}
            {testResult.detail}
          </p>
        ) : null}
        {channel.last_test_detail && !testResult ? (
          <p className="text-xs text-ink-muted">
            Last check: {channel.last_test_ok ? "verified" : "failed"} — {channel.last_test_detail}
          </p>
        ) : null}

        {webhookError ? <p className="text-sm text-danger">{webhookError}</p> : null}
        {webhookResult ? (
          <p
            className={`rounded-md border p-3 text-sm ${
              webhookResult.ok
                ? "border-info/40 bg-info-soft text-info"
                : "border-warn/40 bg-warn-soft text-warn"
            }`}
          >
            <span className="font-semibold">Webhook registration:</span> {webhookResult.detail}
          </p>
        ) : null}
        {!webhookResult && channel.webhook_detail ? (
          <p className="text-xs text-ink-muted">
            Webhook state: {channel.webhook_state} — {channel.webhook_detail}
          </p>
        ) : null}

        <p className="text-xs text-ink-muted">
          Readiness: {channel.readiness_ok ? "prerequisites present" : "incomplete"} —{" "}
          {channel.readiness_detail}. Outbound calling live test: not run (requires eligible
          Meta credentials and owner approval).
        </p>
        {channel.mapping_state !== "mapped" ? (
          <p
            data-testid="mapping-setup-step"
            className="rounded-md border border-warn/40 bg-warn-soft p-3 text-xs text-warn"
          >
            <span className="font-semibold">Required setup step:</span> {channel.mapping_hint}
          </p>
        ) : (
          <p className="text-xs text-ok" data-testid="mapping-state">
            Inbound webhook mapping registered for this organisation.
          </p>
        )}
      </div>
    </div>
  );
}

function Field({
  label,
  hint,
  value,
  onChange,
  placeholder,
  type = "text",
  maxLength,
}: {
  label: string;
  hint: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  type?: "text" | "password";
  maxLength?: number;
}) {
  return (
    <div>
      <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-ink-muted">
        {label}
      </label>
      <input
        type={type}
        value={value}
        maxLength={maxLength}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        className="w-full rounded-md border border-line-strong bg-surface-raised px-3 py-2 text-sm text-ink-primary placeholder:text-ink-muted focus:outline-none focus:ring-2 focus:ring-accent"
      />
      <p className="mt-1 text-xs text-ink-muted">{hint}</p>
    </div>
  );
}
