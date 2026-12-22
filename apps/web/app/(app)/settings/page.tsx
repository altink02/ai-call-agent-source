import Link from "next/link";

import { Card, CardBody, PageHeader, Pill } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import type { CapabilitiesResponse } from "@/lib/types";

/**
 * Settings: the landing point for the sixth nav group.
 *
 * Grouping decision (recorded, reversible): the owner-fixed six-group nav is
 * Overview | Agents | Conversations | Contacts | Campaigns | Settings, so the
 * former top-level entries (providers, tools, system) live one level down
 * here, and knowledge lives under Agents. Nothing is removed — the pages keep
 * their URLs.
 */
const CARDS = [
  { href: "/settings/models", titleKey: "settings.models", hintKey: "settings.modelsHint" },
  { href: "/system", titleKey: "settings.system", hintKey: "settings.systemHint" },
  { href: "/providers", titleKey: "settings.providers", hintKey: "settings.providersHint" },
  { href: "/tools", titleKey: "settings.tools", hintKey: "settings.toolsHint" },
] as const;

export default async function SettingsPage() {
  const { t, api } = await requireSession();
  const capabilities = await load<CapabilitiesResponse>("/system/capabilities", api);
  const whatsapp = capabilities.ok ? capabilities.data.channels?.whatsapp : undefined;

  return (
    <div className="space-y-6">
      <PageHeader title={t("settings.title")} subtitle={t("settings.subtitle")} />

      {/*
        The WhatsApp calling card answers the question the owner asks first:
        "will it actually call?" — with Meta's exact prerequisite list, never a
        green light the account has not earned.
      */}
      <Card>
        <CardBody className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-semibold text-ink-primary">
                {t("settings.whatsapp")}
              </h2>
              <Pill tone={whatsapp?.ready ? "ok" : "warn"}>
                {whatsapp?.ready ? t("settings.whatsappReady") : t("settings.whatsappBlocked")}
              </Pill>
            </div>
            <p className="mt-1.5 text-xs leading-relaxed text-ink-secondary">
              {whatsapp?.detail ?? t("settings.whatsappHint")}
            </p>
          </div>
          <Link
            href="/system"
            className="shrink-0 rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
          >
            {t("evidence.open")} →
          </Link>
        </CardBody>
      </Card>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        {CARDS.map((card) => (
          <Link key={card.href} href={card.href} className="group block">
            <Card>
              <CardBody>
                <h2 className="text-sm font-semibold text-ink-primary group-hover:text-accent">
                  {t(card.titleKey)}
                </h2>
                <p className="mt-1.5 text-xs leading-relaxed text-ink-secondary">
                  {t(card.hintKey)}
                </p>
                <span className="mt-3 inline-block text-[11px] text-accent">→</span>
              </CardBody>
            </Card>
          </Link>
        ))}
      </div>
    </div>
  );
}
