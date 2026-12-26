import { PageHeader } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import type { AgentPublic, Page } from "@/lib/types";

import { BackupsConsole } from "./backups-console";

export const dynamic = "force-dynamic";

/**
 * Owner backup & restore (V2.2 Phase D).
 *
 * Server shell only: the session gate, the locale and the agent list come
 * from here; every backup action itself is driven client-side through the
 * same-origin `/api/backups/*` proxy so multipart uploads and downloads
 * work without a browser-held token. The API re-checks the superadmin gate
 * on every call — the UI hiding buttons is a courtesy, not the control.
 */
export default async function BackupsPage() {
  const { api, t, locale, me } = await requireSession();
  const agents = await load<Page<AgentPublic>>("/agents", api, { limit: 100 });

  return (
    <div className="space-y-6">
      <PageHeader title={t("backups.title")} subtitle={t("backups.subtitle")} />
      <BackupsConsole
        locale={locale}
        isSuperadmin={me?.user.is_superadmin ?? false}
        agents={agents.ok ? agents.data.items : []}
      />
    </div>
  );
}
