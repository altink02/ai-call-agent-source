import Link from "next/link";

import { WhatsAppConfig } from "./whatsapp-config";
import { Card } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import type { WhatsAppChannelView } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function ChannelsPage() {
  const { api } = await requireSession();
  const result = await load<WhatsAppChannelView>("/settings/channels/whatsapp", api);
  const channel = result.ok ? result.data : null;
  const loadError = result.ok ? "" : result.message;

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-xl font-semibold text-ink-primary">Channels</h1>
        <p className="text-sm text-ink-muted">
          Messaging and calling providers. Each channel is configured, tested and enabled
          separately — saving a configuration never sends a message or places a call.
        </p>
      </header>

      <Card className="space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-ink-primary">WhatsApp</h2>
            <p className="text-sm text-ink-muted">
              Meta WhatsApp Business API (direct Cloud API transport).
            </p>
          </div>
          <span
            className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
              channel?.configured
                ? channel.readiness_ok
                  ? "bg-ok-soft text-ok"
                  : "bg-warn-soft text-warn"
                : "bg-surface-overlay text-ink-muted"
            }`}
          >
            {channel?.configured
              ? channel.readiness_ok
                ? "Configured"
                : "Partially configured"
              : "Not configured"}
          </span>
        </div>

        {loadError ? <p className="text-sm text-danger">{loadError}</p> : null}

        {channel ? <WhatsAppConfig initial={channel} /> : null}

        <p className="rounded-md border border-line-subtle bg-surface-overlay p-3 text-xs text-ink-muted">
          Outbound voice calling on WhatsApp additionally requires Meta calling eligibility for
          your business account and an owner-approved live test. This console never claims a
          call succeeded without those credentials. Signing keys (token, app secret, verify
          token) are stored encrypted, shown only as a masked confirmation, and re-entered to
          change — never read back.
        </p>
      </Card>

      <Card className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-ink-primary">Twilio</h2>
            <p className="text-sm text-ink-muted">
              Optional telephony provider. Off by default and not configured on this deployment.
            </p>
          </div>
          <span className="rounded-full bg-surface-overlay px-2 py-0.5 text-xs font-semibold text-ink-muted">
            Disabled
          </span>
        </div>
        <p className="text-sm text-ink-secondary">
          WhatsApp (above) is the active channel. Twilio stays disabled until it is separately
          installed and approved — no hidden fallback routes your calls there.
        </p>
        <Link href="/providers" className="text-sm font-medium text-accent">
          Manage voice providers →
        </Link>
      </Card>
    </div>
  );
}
