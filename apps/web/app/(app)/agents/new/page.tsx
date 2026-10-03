import { NewAgentForm } from "@/app/(app)/agents/new/new-agent-form";
import { ErrorPanel, PageHeader } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import type { TemplateInfo } from "@/lib/types";

/**
 * Create an agent.
 *
 * The template catalogue is fetched from the API rather than hard-coded here, so a template added
 * on the server appears in this form without a frontend change — and, more importantly, the form
 * cannot offer a template the API would reject.
 */
export default async function NewAgentPage() {
  const { api, t, locale } = await requireSession();

  const templates = await load<TemplateInfo[]>("/agents/templates", api);

  return (
    <div>
      <PageHeader title={t("agents.new")} subtitle={t("agents.subtitle")} />

      {!templates.ok ? (
        <ErrorPanel
          title={t("state.error")}
          message={templates.message}
          status={templates.status}
          code={templates.code}
        />
      ) : (
        <NewAgentForm locale={locale} templates={templates.data} />
      )}
    </div>
  );
}
