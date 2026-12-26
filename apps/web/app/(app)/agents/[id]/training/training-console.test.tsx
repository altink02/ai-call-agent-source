/**
 * Training Studio console (V2.2 Phase G): the honesty layer renders
 * truthfully (fine-tuning unavailable, no-training statement), dataset
 * rows and items show their splits, and versions expose checksums +
 * exports. Server actions are mocked — this file proves the UI's claims,
 * not the API (tests/test_v22_training_studio.py owns that).
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  TrainingConsole,
  type TaxonomyMethod,
  type TrainingDatasetRow,
} from "./training-console";

vi.mock("@/app/actions/training", () => ({
  createDatasetAction: vi.fn(),
  snapshotVersionAction: vi.fn(),
  validateImportAction: vi.fn(),
  appendItemsAction: vi.fn(),
  exportVersionAction: vi.fn(),
  compareRunsAction: vi.fn(),
}));

const METHODS: TaxonomyMethod[] = [
  {
    key: "prompt_config",
    label: "Prompt configuration",
    available: true,
    description: "Instructions, playbook and rules.",
  },
  {
    key: "knowledge_retrieval",
    label: "Knowledge retrieval",
    available: true,
    description: "Documents surfaced at answer time.",
  },
  {
    key: "approved_example_learning",
    label: "Approved-example learning",
    available: true,
    description: "Owner-approved examples in the prompt.",
  },
  {
    key: "weight_fine_tuning",
    label: "Weight fine-tuning (LoRA/QLoRA)",
    available: false,
    description: "Weights would change.",
    unavailable_reason: "No training runtime is bundled and no GPU training is authorized.",
  },
];

const DATASET: TrainingDatasetRow = {
  id: "d1",
  agent_id: "a1",
  name: "Gheg set",
  description: "",
  variant: "sq-gheg",
  modality: "mixed",
  split_seed: "seed",
  eval_ratio: 0.2,
  status: "draft",
  item_count: 3,
  eval_count: 1,
  created_at: null,
};

const DETAIL = {
  ...DATASET,
  items: [
    {
      id: "i1",
      kind: "text",
      split: "train",
      customer_says: "tungjatjeta",
      assistant_should_say: "mirëdita",
      language: "gheg",
      scenario: "general",
      audio_authorized: false,
      recording_id: null,
    },
    {
      id: "i2",
      kind: "audio",
      split: "eval",
      customer_says: "",
      assistant_should_say: "",
      language: "gheg",
      scenario: "general",
      audio_authorized: true,
      recording_id: "r1",
    },
  ],
  versions: [
    {
      version: 2,
      checksum_sha256: "abc123def456789",
      split: { train: 2, eval: 1 },
      notes: "snapshot",
      created_at: null,
    },
  ],
};

function renderConsole(overrides: Partial<Parameters<typeof TrainingConsole>[0]> = {}) {
  return render(
    <TrainingConsole
      locale="en"
      agentId="a1"
      taxonomy={{
        methods: METHODS,
        variants: [{ key: "sq-gheg", languages: ["gheg"] }],
        no_training_execution: "This API never executes training.",
      }}
      datasets={[DATASET]}
      detail={null}
      detailError={null}
      runs={[]}
      selectedRunIds={{ left: null, right: null }}
      {...overrides}
    />,
  );
}

describe("TrainingConsole", () => {
  it("marks weight fine-tuning unavailable with the canonical reason", () => {
    renderConsole();
    const card = screen.getByTestId("method-weight_fine_tuning");
    expect(card).toHaveTextContent("Not available in V2.2");
    expect(screen.getByTestId("finetune-reason")).toHaveTextContent(
      "No training runtime is bundled",
    );
    // the three real methods are available
    for (const key of ["method-prompt_config", "method-knowledge_retrieval", "method-approved_example_learning"]) {
      expect(screen.getByTestId(key)).toHaveTextContent("Available");
    }
  });

  it("shows the no-training-execution statement verbatim", () => {
    renderConsole();
    expect(screen.getByTestId("no-training-execution")).toHaveTextContent(
      "This API never executes training.",
    );
  });

  it("lists datasets with variant, modality and split counts", () => {
    renderConsole();
    const list = screen.getByTestId("dataset-list");
    expect(list).toHaveTextContent("Gheg set");
    expect(list).toHaveTextContent("sq-gheg");
    expect(list).toHaveTextContent("3 · eval 1");
  });

  it("renders an empty state when there are no datasets", () => {
    renderConsole({ datasets: [] });
    expect(screen.queryByTestId("dataset-list")).toBeNull();
    expect(screen.getByText("No datasets yet — create one from the agent's approved examples."));
  });

  it("shows item splits, audio references, versions and the export control", () => {
    renderConsole({ detail: DETAIL });
    const items = screen.getByTestId("item-list");
    expect(items).toHaveTextContent("Train");
    expect(items).toHaveTextContent("tungjatjeta");
    const versions = screen.getByTestId("version-list");
    expect(versions).toHaveTextContent("v2");
    expect(versions).toHaveTextContent("abc123def456");
    expect(versions).toHaveTextContent("train 2 / eval 1");
    expect(screen.getByText("Export JSON")).toBeTruthy();
    expect(screen.queryByTestId("import-report")).toBeNull(); // report only after a run
  });

  it("states that exports never embed audio bytes", () => {
    renderConsole({ detail: DETAIL });
    expect(screen.getByText(/never embed audio bytes/)).toBeTruthy();
  });
});
