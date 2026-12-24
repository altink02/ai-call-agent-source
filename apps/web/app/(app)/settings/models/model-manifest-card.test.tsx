/**
 * Model manifest card (V2.2 Phase E): the owner sees configured-vs-actual,
 * the data-flow disclosure, and the fallback chain — in the API's own words.
 *
 * Rendering only; the API contract itself is covered by
 * tests/test_v22_model_manifest.py.
 */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { translator } from "@/lib/dictionaries";

import { ModelManifestCard, type ModelManifestView } from "./model-manifest-card";

function fixture(): ModelManifestView {
  return {
    generated_at: "2026-12-24T12:00:00+00:00",
    runtime_profile: {
      configured: "auto",
      effective: "linux-cpu",
      host_os: "Linux",
      gpu_count: 0,
    },
    authorization: {
      external_ai_flag: false,
      statement:
        "3 configured model(s) run entirely on this host. 1 remote endpoint(s) are configured but BLOCKED (the external_ai feature flag is off — no conversation data can reach them). No remote endpoint is currently authorized. Conversation data stays on this machine. Current state: external AI OFF (the safe default).",
    },
    entries: [
      {
        role: "llm",
        route: "local-llm",
        provider: "llamacpp",
        logical_id: "qwen3-1.7b",
        data_flow: "local",
        configured_location: "http://127.0.0.1:8080/v1",
        location_class: "loopback",
        availability: { reachable: true, http_status: 200, latency_ms: 4.2 },
        license: "Apache-2.0 (weights) + MIT (llama.cpp runtime)",
        commercial_allowed: true,
      },
      {
        role: "stt",
        route: "settings.stt_model",
        provider: "faster_whisper",
        data_flow: "local",
        configured_location: "/models",
        location_class: "filesystem",
        availability: { reachable: null, files_present: false, detail: "nothing is downloaded" },
        license: "MIT (code and weights)",
        commercial_allowed: true,
      },
    ],
    fallback_chains: {
      llm: [
        { route: "local-llm", priority: 100, is_fallback: false },
        { route: "scripted", priority: 1000, is_fallback: true },
      ],
    },
    warnings: ["the scripted stand-in (NOT a model) is in the LLM fallback chain"],
  };
}

describe("ModelManifestCard", () => {
  it("shows profile, disclosure, availability and the chain", () => {
    const t = translator("en");
    render(<ModelManifestCard manifest={fixture()} t={t} />);

    // profile: configured vs effective
    expect(screen.getByText("Configured: auto")).toBeTruthy();
    expect(screen.getByText("Effective: linux-cpu")).toBeTruthy();
    // effective profile is also the header pill
    expect(screen.getByText("linux-cpu")).toBeTruthy();

    // disclosure verbatim from the API
    expect(
      screen.getByText(/3 configured model\(s\) run entirely on this host/),
    ).toBeTruthy();
    expect(screen.getByText(/external AI OFF/)).toBeTruthy();

    // per-entry availability
    expect(screen.getByText("local-llm")).toBeTruthy();
    expect(screen.getByText("Reachable · 4.2 ms")).toBeTruthy();
    expect(screen.getByText("Files missing")).toBeTruthy();

    // flow pills: local ok, blocked danger
    expect(screen.getAllByText("Local").length).toBe(2);

    // fallback chain shown in order, scripted flagged via warning banner
    expect(screen.getByText(/local-llm → scripted/)).toBeTruthy();
    expect(
      screen.getByText(/scripted stand-in \(NOT a model\)/),
    ).toBeTruthy();
  });

  it("marks authorized remote flow with the warn pill", () => {
    const t = translator("en");
    const data = fixture();
    data.authorization.external_ai_flag = true;
    data.entries[0].data_flow = "remote-authorized";
    render(<ModelManifestCard manifest={data} t={t} />);
    expect(screen.getByText("Remote — authorized")).toBeTruthy();
    expect(screen.getByText("external_ai: ON")).toBeTruthy();
  });
});
