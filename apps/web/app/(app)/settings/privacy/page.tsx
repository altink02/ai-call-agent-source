import { PrivacyForm } from "./privacy-form";
import { Card } from "@/components/ui";
import { getBusinessAction } from "@/app/actions/settings";

export const dynamic = "force-dynamic";

export default async function PrivacyPage() {
  const loaded = await getBusinessAction();

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-xl font-semibold text-ink-primary">Privacy &amp; Storage</h1>
        <p className="text-sm text-ink-muted">
          Recording is off by default. Retention windows are explicit policies — the API
          refuses values it would have to interpret (for example, &quot;0 days&quot;).
          Stored recordings never leave this machine unless the owner exports them.
        </p>
      </header>

      <Card>
        {loaded.ok ? (
          <PrivacyForm initial={loaded.business} />
        ) : (
          <p className="text-sm text-danger">{loaded.error}</p>
        )}
      </Card>
    </div>
  );
}
