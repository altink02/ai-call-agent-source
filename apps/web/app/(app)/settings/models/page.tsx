import { ErrorPanel, PageHeader } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import type { Page, ProviderConfigPublic } from "@/lib/types";

import { ModelManifestCard, type ModelManifestView } from "./model-manifest-card";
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
  const { api, t, locale, me } = await requireSession();

  const providers = await load<Page<ProviderConfigPublic>>("/providers", api, {
    kind: "llm",
    limit: 100,
  });

  // The manifest endpoint is superadmin-only (it reveals host paths and
  // endpoint URLs); members simply don't get the card — no 403 noise.
  const isOwner = me?.user.is_superadmin ?? false;
  const manifest = isOwner
    ? await load<ModelManifestView>("/system/model-manifest", api)
    : null;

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
      {manifest?.ok ? <ModelManifestCard manifest={manifest.data} t={t} /> : null}
    </div>
  );
}
