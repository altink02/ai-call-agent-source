/**
 * Backup console (V2.2 Phase D): the owner workflow contract on the client.
 *
 * Two things must never regress: a non-superadmin sees the restriction and
 * no actions at all, and the restore button stays dead until the EXACT
 * confirmation token from the preview is typed — the server enforces the
 * same rule, but the UI must not offer a button that can only fail.
 *
 * `fetch` is mocked, so these tests pin the client contract; the API side is
 * covered by tests/test_v22_backup.py.
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentPublic } from "@/lib/types";

import { BackupsConsole } from "./backups-console";

const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

function previewPayload() {
  return {
    manifest: {
      format: "aca-backup",
      format_version: 1,
      row_counts: { tenants: 1, agents: 2 },
      files: { "snapshot/app.sqlite": { sha256: "a".repeat(64), bytes: 4096 } },
      includes: { secrets: "never_plaintext", recordings: false },
      snapshot_alembic_revision: null,
      target_alembic_head: "v22jsonnn01",
    },
    compatible: true,
    notes: [],
    row_deltas: { agents: { current: 1, backup: 2 } },
    confirmation_token: "tok-expected-42",
  };
}

function agentFixture(): AgentPublic {
  return {
    id: "11111111-1111-1111-1111-111111111111",
    tenant_id: "22222222-2222-2222-2222-222222222222",
    name: "Exportable Agent",
    description: "",
    template: "general",
    status: "draft",
    direction: "outbound",
    default_language: "de",
    supported_languages: ["de"],
    voice_id: null,
    llm_model_key: null,
    stt_model_key: null,
    tts_model_key: null,
    greeting: "",
    disclosure_required: true,
    recording_mode: "off",
    max_call_seconds: 300,
    timezone: "Europe/Berlin",
    current_version_id: null,
    published_at: null,
    last_tested_at: null,
    created_at: "2026-12-24T10:00:00Z",
    updated_at: "2026-12-24T10:00:00Z",
  };
}

describe("BackupsConsole", () => {
  it("hides every action behind the owner restriction", () => {
    render(
      <BackupsConsole locale="en" isSuperadmin={false} agents={[agentFixture()]} />,
    );
    expect(
      screen.getByText(/restricted to the instance owner/i),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: /create backup/i })).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("lists archives for the owner with download links", async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => ({
        items: [
          { name: "aca-backup-20261224T120000Z-test.zip", bytes: 2048, created_at: 1766568000 },
        ],
      }),
    });

    render(
      <BackupsConsole locale="en" isSuperadmin agents={[agentFixture()]} />,
    );

    expect(
      await screen.findByText("aca-backup-20261224T120000Z-test.zip"),
    ).toBeTruthy();
    const download = screen.getAllByRole("link", { name: /download/i })[0];
    expect(download.getAttribute("href")).toBe(
      "/api/backups/download?name=aca-backup-20261224T120000Z-test.zip",
    );
    expect(
      screen.getByRole("button", { name: /create backup/i }),
    ).toBeTruthy();
  });

  it("keeps restore disabled until the exact preview token is typed", async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (String(url).includes("/restore/preview") && init?.method === "POST") {
        return Promise.resolve({ ok: true, json: async () => previewPayload() });
      }
      if (String(url) === "/api/backups") {
        return Promise.resolve({ ok: true, json: async () => ({ items: [] }) });
      }
      return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
    });

    render(
      <BackupsConsole locale="en" isSuperadmin agents={[agentFixture()]} />,
    );

    const input = document.querySelector('input[type="file"]');
    expect(input).toBeTruthy();
    const zip = new File(["PK"], "candidate.zip", { type: "application/zip" });
    fireEvent.change(input as HTMLInputElement, { target: { files: [zip] } });

    fireEvent.click(screen.getByRole("button", { name: /preview restore/i }));
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /restore now/i }),
      ).toBeTruthy(),
    );

    const restoreButton = screen.getByRole("button", {
      name: /restore now/i,
    }) as HTMLButtonElement;
    // no token yet → dead
    expect(restoreButton.disabled).toBe(true);

    const tokenInput = screen.getByPlaceholderText(/confirmation token/i);
    fireEvent.change(tokenInput, { target: { value: "wrong-token" } });
    expect(restoreButton.disabled).toBe(true);

    fireEvent.change(tokenInput, { target: { value: "tok-expected-42" } });
    expect(restoreButton.disabled).toBe(false);

    // the row delta from the preview is shown to the operator
    expect(screen.getByText("agents")).toBeTruthy();
  });
});
