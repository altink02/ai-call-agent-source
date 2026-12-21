import Link from "next/link";

import { Card, CardBody, PageHeader } from "@/components/ui";
import { requireSession } from "@/lib/context";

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
  { href: "/system", titleKey: "settings.system", hintKey: "settings.systemHint" },
  { href: "/providers", titleKey: "settings.providers", hintKey: "settings.providersHint" },
  { href: "/tools", titleKey: "settings.tools", hintKey: "settings.toolsHint" },
] as const;

export default async function SettingsPage() {
  const { t } = await requireSession();

  return (
    <div className="space-y-6">
      <PageHeader title={t("settings.title")} subtitle={t("settings.subtitle")} />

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
