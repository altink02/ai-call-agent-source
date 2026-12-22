import { ErrorPanel, PageHeader } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import type { Page, ProviderConfigPublic } from "@/lib/types";

import { ModelsManager } from "./models-manager";

/**
 * Settings → AI Models (Phase 2, Model Manager).
 *
 * The provider *catalogue* (licences, sizes, hardware fit) stays on /providers —
 * this page is about the runtimes the owner actually connects: endpoint,
 * discovered models, connection test, and the one honest proof — a genuine
 * inference test. An HTTP 200 on a health ping is never shown as "the model
 * works"; only `last_inference` earns the "verified" state.
 */
export default async function ModelsPage() {
  const { api, t, locale } = await requireSession();

  const providers = await load<Page<ProviderConfigPublic>>("/providers", api, {
    kind: "llm",
    limit: 100,
  });

  if (!providers.ok) {
    return (
      <div className="space-y-4">
        <PageHeader title={t("models.pageTitle")} subtitle={t("models.subtitle")} />
        <ErrorPanel
          title={t("state.error")}
          message={providers.message}
          status={providers.status}
          code={providers.code}
        />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader title={t("models.pageTitle")} subtitle={t("models.subtitle")} />
      <ModelsManager providers={providers.data.items} locale={locale} />
    </div>
  );
}
