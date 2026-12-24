import { ErrorPanel, LinkButton } from "@/components/ui";
import { load, requireSession } from "@/lib/context";
import type { AgentDetail, Page } from "@/lib/types";

import { TrainingConsole, type TaxonomyMethod, type TrainingDatasetRow } from "./training-console";

/**
 * Training Studio (V2.2 Phase G): datasets, versions and objective run
 * comparison. The page only loads data (session, agent, taxonomy, dataset
 * list, selected dataset, evaluation runs); every mutation is a Server
 * Action in app/actions/training.ts that calls the API with the session
 * token — the browser never holds it.
 */

interface TrainingTaxonomy {
  methods: TaxonomyMethod[];
  variants: { key: string; languages: string[] }[];
  no_training_execution: string;
}

interface TrainingDatasetDetail extends TrainingDatasetRow {
  items: {
    id: string;
    kind: string;
    split: string;
    customer_says: string;
    assistant_should_say: string;
    language: string;
    scenario: string;
    audio_authorized: boolean;
    recording_id: string | null;
  }[];
  versions: {
    version: number;
    checksum_sha256: string;
    split: Record<string, number>;
    notes: string;
    created_at: string | null;
  }[];
}

interface EvalRunRow {
  id: string;
  status: string;
  score: number | null;
  passed: number;
  failed: number;
  finished_at: string | null;
}

export default async function TrainingStudioPage(props: PageProps<"/agents/[id]/training">) {
  const params = await props.params;
  const searchParams = await props.searchParams;
  const { api, t, locale } = await requireSession();

  const selectedDataset = typeof searchParams?.dataset === "string" ? searchParams.dataset : null;
  const leftRun = typeof searchParams?.left === "string" ? searchParams.left : null;
  const rightRun = typeof searchParams?.right === "string" ? searchParams.right : null;

  const [agent, taxonomy, datasets, runs] = await Promise.all([
    load<AgentDetail>(`/agents/${params.id}`, api),
    load<TrainingTaxonomy>("/training/taxonomy", api),
    load<TrainingDatasetRow[]>("/training/datasets", api, { agent_id: params.id }),
    load<Page<EvalRunRow>>("/evals/runs", api, { limit: 50 }),
  ]);

  if (!agent.ok) {
    return (
      <div className="space-y-4">
        <LinkButton href="/agents">{t("action.back")}</LinkButton>
        <ErrorPanel title={t("state.error")} message={agent.message} status={agent.status} />
      </div>
    );
  }

  const detail = selectedDataset
    ? await load<TrainingDatasetDetail>(`/training/datasets/${selectedDataset}`, api)
    : null;

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3">
        <LinkButton href={`/agents/${params.id}`}>{t("action.back")}</LinkButton>
        <span className="text-sm text-[var(--fg-muted)]">{agent.data.name}</span>
      </div>
      <TrainingConsole
        locale={locale}
        agentId={params.id}
        taxonomy={
          taxonomy.ok
            ? taxonomy.data
            : { methods: [], variants: [], no_training_execution: "" }
        }
        datasets={datasets.ok ? datasets.data : []}
        detail={detail && detail.ok ? detail.data : null}
        detailError={detail && !detail.ok ? detail.message : null}
        runs={runs.ok ? runs.data.items : []}
        selectedRunIds={{ left: leftRun, right: rightRun }}
      />
    </div>
  );
}
