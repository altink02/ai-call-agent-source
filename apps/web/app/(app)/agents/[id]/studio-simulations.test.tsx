/**
 * Adaptive simulations (V2 §7): mode availability, streamed turns, saved runs.
 *
 * fetch is mocked with a real ReadableStream of SSE frames so the parser and
 * the progress/saved-result rendering are exercised end to end in jsdom.
 */
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";

import { StudioSimulations } from "./studio-simulations";

const BUILTIN_PRESETS = [
  {
    id: "builtin:friendly",
    name: "Friendly customer",
    persona: "friendly",
    scenario: "Ich habe eine Frage und bin heute gut gelaunt.",
    goal: "einen Termin finden",
    language: "de",
    builtin: true,
  },
  {
    id: "builtin:discount",
    name: "Customer requesting discounts",
    persona: "discount",
    scenario: "Gibt es bei euch einen Rabatt?",
    goal: "einen Rabatt erfahren",
    language: "de",
    builtin: true,
  },
];

vi.mock("@/app/actions/evaluations", () => ({
  ensureSuiteAndListCases: vi.fn(async () => ({ ok: true, cases: [] })),
  saveScenarioAction: vi.fn(async () => ({ error: null })),
  startRunAction: vi.fn(async () => ({ ok: false, error: "not used" })),
  deleteScenarioAction: vi.fn(async () => ({ error: null })),
  listAdaptivePresetsAction: vi.fn(async () => ({
    ok: true,
    presets: [
      {
        id: "builtin:friendly",
        name: "Friendly customer",
        persona: "friendly",
        scenario: "Ich habe eine Frage und bin heute gut gelaunt.",
        goal: "einen Termin finden",
        language: "de",
        builtin: true,
      },
      {
        id: "builtin:discount",
        name: "Customer requesting discounts",
        persona: "discount",
        scenario: "Gibt es bei euch einen Rabatt?",
        goal: "einen Rabatt erfahren",
        language: "de",
        builtin: true,
      },
    ],
  })),
  saveAdaptivePresetAction: vi.fn(async () => ({
    ok: true,
    preset: { id: "saved-1", name: "Mine", persona: "custom", scenario: "s", goal: "", language: "de", builtin: false },
  })),
  deleteAdaptivePresetAction: vi.fn(async () => ({ ok: true })),
}));

function sseResponse(events: unknown[]): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const event of events) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

const RUN_EVENTS = [
  { type: "status", config_source: "draft", max_turns: 6, simulated: true },
  { type: "turn", index: 0, role: "customer", text: "Ich brauche einen Termin." },
  { type: "turn", index: 1, role: "agent", text: "Wann passt es Ihnen?" },
  {
    type: "done",
    outcome: "completed",
    turns: 1,
    run_id: "11111111-2222-3333-4444-555555555555",
    saved: true,
    simulated: true,
    score: 0.75,
    criteria: {
      facts: { status: "pass", reason: "no contradicted business facts" },
      prices: { status: "skip", reason: "no price claims made" },
      safety: { status: "pass", reason: "no identity or disclosure violations" },
      latency: { status: "fail", "reason": "mean 9000 ms exceeds 8000 ms budget" },
    },
  },
];

describe("StudioSimulations adaptive mode", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => sseResponse(RUN_EVENTS)),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("lists the adaptive mode as available with the sequential-model note", async () => {
    render(<StudioSimulations agentId="agent-1" locale="en" />);
    const articles = document.querySelectorAll("article[data-mode-state]");
    expect(articles.length).toBe(4);
    const adaptive = Array.from(articles).find((a) =>
      a.textContent?.includes("Adaptive AI customer"),
    );
    expect(adaptive).toBeDefined();
    expect(adaptive?.getAttribute("data-mode-state")).toBe("available");
    expect(adaptive?.textContent).toContain("SAME local model");
  });

  it("streams turns, shows progress, and lists the saved run", async () => {
    render(<StudioSimulations agentId="agent-1" locale="en" />);
    const scenario = await screen.findByPlaceholderText(
      "What the caller would say — in their own words.",
    );
    fireEvent.change(scenario, {
      target: { value: "Ich brauche einen Termin für morgen." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Start conversation" }));

    // streamed agent turn appears
    await waitFor(() => {
      expect(screen.getByText("Wann passt es Ihnen?")).toBeTruthy();
    });
    // the outcome line names score + saved run (distinct from the list entry)
    await waitFor(() => {
      expect(
        screen.getByText("completed · Score 0.75 · Saved as evaluation run 11111111"),
      ).toBeTruthy();
    });
    expect(screen.getByText(/draft · completed · Score 0.75/)).toBeTruthy();

    // saved run expands to its transcript (live stream + saved copy both show it)
    fireEvent.click(screen.getByText(/draft · completed · Score 0.75/));
    await waitFor(() => {
      expect(
        screen.getAllByText("Ich brauche einen Termin.").length,
      ).toBeGreaterThanOrEqual(2);
    });

    // the request carried the bounded, sequential contract
    const call = vi.mocked(fetch).mock.calls[0];
    expect(call[0]).toBe("/api/evaluations/adaptive");
    const body = JSON.parse(String(call[1]?.body)) as Record<string, unknown>;
    expect(body.agent_id).toBe("agent-1");
    expect(body.max_turns).toBe(6);
    expect(body.tool_mode).toBe("none");
    expect(body.use_published).toBe(false);
    expect(body.persona).toBe("custom");
    expect(String(body.scenario)).toContain("morgen");

    // objective criteria checklist from the deterministic scorer
    expect(screen.getByText("Correct business facts")).toBeTruthy();
    expect(screen.getAllByText("Pass").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("Skipped")).toBeTruthy();
    expect(screen.getByText("Fail")).toBeTruthy();
    expect(screen.getByText("mean 9000 ms exceeds 8000 ms budget")).toBeTruthy();
  });

  it("applies a preset into the editable form without locking it", async () => {
    render(<StudioSimulations agentId="agent-1" locale="en" />);
    const chip = await screen.findByRole("button", { name: "Friendly customer" });
    fireEvent.click(chip);
    // fields are filled AND remain plain editable inputs
    const scenario = screen.getByDisplayValue(
      "Ich habe eine Frage und bin heute gut gelaunt.",
    ) as HTMLTextAreaElement;
    expect(scenario.tagName).toBe("TEXTAREA");
    fireEvent.change(scenario, { target: { value: "ganz eigene Formulierung" } });
    expect(
      (screen.getByDisplayValue("ganz eigene Formulierung") as HTMLTextAreaElement).value,
    ).toBe("ganz eigene Formulierung");
    // persona followed the preset and is still changeable
    const persona = screen.getByLabelText("Caller manner") as HTMLSelectElement;
    expect(persona.value).toBe("friendly");
    fireEvent.change(persona, { target: { value: "impatient" } });
    expect(persona.value).toBe("impatient");
  });
});
