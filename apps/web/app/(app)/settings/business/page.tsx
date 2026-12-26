import { BusinessForm } from "./business-form";
import { Card } from "@/components/ui";
import { getBusinessAction } from "@/app/actions/settings";

export const dynamic = "force-dynamic";

export default async function BusinessPage() {
  const loaded = await getBusinessAction();

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-xl font-semibold text-ink-primary">Business &amp; Timezone</h1>
        <p className="text-sm text-ink-muted">
          Organisation identity, timezone and the locale new agents inherit. Times shown
          across the console and in scheduled callbacks use this timezone — nothing is
          hard-coded to the owner&apos;s machine.
        </p>
      </header>

      <Card>
        {loaded.ok ? (
          <BusinessForm initial={loaded.business} />
        ) : (
          <p className="text-sm text-danger">{loaded.error}</p>
        )}
      </Card>
    </div>
  );
}
