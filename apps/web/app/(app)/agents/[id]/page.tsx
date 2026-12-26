import { AgentStudio } from "./agent-studio";
import { ErrorPanel, HonestyBanner, LinkButton } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import type {
  AgentDetail,
  AgentVersionPublic,
  CallPublic,
  ExamplePublic,
  Page,
  PromptPreview,
} from "@/lib/types";

/**
 * Agent Studio (Phase 2): one route for the whole configure → test → publish
 * loop. The page itself only loads data; every interaction lives in the client
 * studio so a test conversation can be stopped mid-flight and a correction can
 * be saved without a full navigation.
 *
 * Version history stays part of this route on purpose: publishing snapshots
 * the configuration, and the operator must be able to see what is live versus
 * what is still a draft.
 */
export default async function AgentDetailPage(props: PageProps<"/agents/[id]">) {
  const params = await props.params;
  const searchParams = await props.searchParams;
  const { api, t, locale } = await requireSession();

  const [agent, versions, examples, draftPrompt, publishedPrompt, recentCalls] =
    await Promise.all([
      load<AgentDetail>(`/agents/${params.id}`, api),
      load<AgentVersionPublic[]>(`/agents/${params.id}/versions`, api),
      load<ExamplePublic[]>(`/agents/${params.id}/examples`, api),
      load<PromptPreview>(`/agents/${params.id}/prompt-preview`, api, { source: "draft" }),
      load<PromptPreview>(`/agents/${params.id}/prompt-preview`, api, { source: "published" }),
      load<Page<CallPublic>>(`/calls`, api, { agent_id: params.id, limit: 15 }),
    ]);

  if (!agent.ok) {
    return (
      <div className="space-y-4">
        <LinkButton href="/agents">{t("action.back")}</LinkButton>
        <ErrorPanel
          title={t("state.error")}
          message={agent.message}
          status={agent.status}
          code={agent.code}
        />
      </div>
    );
  }

  const justCreated = searchParams.created === "1";

  return (
    <div className="space-y-6">
      {justCreated ? (
        <HonestyBanner title={t("form.created")} reasons={[t("agents.publishHint")]} tone="info" />
      ) : null}
      <AgentStudio
        agent={agent.data}
        versions={versions.ok ? versions.data : []}
        examples={examples.ok ? examples.data : []}
        draftPrompt={draftPrompt && "data" in draftPrompt ? draftPrompt.data : null}
        publishedPrompt={
          publishedPrompt && "data" in publishedPrompt ? publishedPrompt.data : null
        }
        locale={locale}
        initialSection={
          searchParams.section === "voice_test"
            ? "voice_test"
            : searchParams.section === "activity"
              ? "activity"
              : "configure"
        }
        recentCalls={recentCalls.ok ? recentCalls.data.items : []}
        recentCallsError={recentCalls.ok ? null : recentCalls.message}
      />
    </div>
  );
}
