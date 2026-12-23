import Link from "next/link";

import { Card } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import type { TranslationKey } from "@/lib/dictionaries";
import type { WhatsAppChannelView } from "@/lib/types";

export const dynamic = "force-dynamic";

interface GroupDef {
  href: string;
  titleKey: TranslationKey;
  hintKey: TranslationKey;
}

/**
 * Settings index — exactly the six groups the release brief defines (V2 §3).
 * Each group is a real page; nothing here is a decorative placeholder. The
 * WhatsApp status line reflects the SAVED channel configuration (or the
 * environment), never an assumed state.
 */
export default async function SettingsPage() {
  const { api, t } = await requireSession();

  const channelResult = await load<WhatsAppChannelView>(
    "/settings/channels/whatsapp",
    api,
  );
  const channel = channelResult.ok ? channelResult.data : null;

  const groups: GroupDef[] = [
    { href: "/settings/models", titleKey: "settings.groupAiVoice", hintKey: "settings.hintAiVoice" },
    { href: "/settings/channels", titleKey: "settings.groupChannels", hintKey: "settings.hintChannels" },
    { href: "/settings/business", titleKey: "settings.groupBusiness", hintKey: "settings.hintBusiness" },
    { href: "/settings/privacy", titleKey: "settings.groupPrivacy", hintKey: "settings.hintPrivacy" },
    { href: "/settings/appearance", titleKey: "settings.groupAppearance", hintKey: "settings.hintAppearance" },
    { href: "/system", titleKey: "settings.groupAdvanced", hintKey: "settings.hintAdvanced" },
  ];

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-xl font-semibold text-ink-primary">{t("settings.title")}</h1>
      </header>

      <section aria-label={t("settings.title")} className="space-y-3">
        {groups.map((group) => (
          <Link
            key={group.href}
            href={group.href}
            className="flex items-center justify-between gap-3 rounded-lg border border-line-subtle bg-surface-raised p-4 transition-colors hover:border-line-strong hover:bg-surface-hover"
          >
            <span>
              <span className="block text-sm font-semibold text-ink-primary">{t(group.titleKey)}</span>
              <span className="block text-xs text-ink-muted">{t(group.hintKey)}</span>
            </span>
            <span aria-hidden="true" className="text-ink-muted">
              →
            </span>
          </Link>
        ))}
      </section>

      <Card className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-ink-primary">{t("settings.whatsapp")}</h2>
          <span
            className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
              channel?.configured
                ? channel.readiness_ok
                  ? "bg-ok-soft text-ok"
                  : "bg-warn-soft text-warn"
                : "bg-surface-overlay text-ink-muted"
            }`}
          >
            {channel
              ? channel.configured
                ? channel.readiness_ok
                  ? t("settings.whatsappReady")
                  : t("settings.whatsappPartial")
                : t("settings.whatsappBlocked")
              : t("settings.whatsappUnknown")}
          </span>
        </div>
        <p className="text-sm text-ink-muted">
          {channel ? channel.readiness_detail : t("settings.whatsappLoadError")}
        </p>
        <div className="flex flex-wrap gap-3 text-sm">
          <Link href="/settings/channels" className="font-medium text-accent">
            {t("settings.configureChannel")} →
          </Link>
          <Link href="/providers" className="font-medium text-accent">
            {t("settings.voiceProviders")} →
          </Link>
        </div>
      </Card>
    </div>
  );
}
