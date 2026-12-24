/**
 * Business facts form (V2 §3/§6): the owner's catalogue edits must reach the
 * PATCH payload in the exact shape the API validates — qualifier, duration and
 * the active/bookable lifecycle flags included — and the service filter must
 * narrow the list without losing row identity.
 *
 * The action is mocked (server-only), so these tests pin the FORM contract;
 * the API side of the same contract is covered by tests/test_services_catalogue.py.
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentDetail } from "@/lib/types";

vi.mock("@/lib/api", () => ({ apiBaseUrl: "http://127.0.0.1:8000" }));
vi.mock("@/app/actions/agents", () => ({
  patchAgentAction: vi.fn(),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn() }),
}));

import { patchAgentAction } from "@/app/actions/agents";

import { BusinessFactsCard } from "./business-facts";

const patchMock = vi.mocked(patchAgentAction);

function agentFixture(): AgentDetail {
  return {
    id: "11111111-1111-1111-1111-111111111111",
    name: "Catalogue Agent",
    status: "draft",
    default_language: "de",
    supported_languages: ["de", "en"],
    business_facts: {
      services: [
        {
          name: "Damenhaarschnitt",
          price: "39",
          currency: "EUR",
          price_qualifier: "exact",
          unit: "",
          notes: "",
          aliases: ["women's haircut"],
          duration_minutes: 45,
          active: true,
          bookable: true,
        },
        {
          name: "Herrenschnitt",
          price: "35",
          currency: "EUR",
          price_qualifier: "from",
          unit: "",
          notes: "",
          aliases: [],
          duration_minutes: 30,
          active: true,
          bookable: true,
        },
      ],
      opening_hours: { mon: "09:00-17:00" },
      exceptions: [],
      discounts: [
        {
          description: "10% für Studierende",
          conditions: "mit Ausweis",
          description_en: "10% for students",
          conditions_en: "with student ID",
          description_sq: "",
          conditions_sq: "",
        },
      ],
    },
  } as unknown as AgentDetail;
}

beforeEach(() => {
  patchMock.mockReset();
  patchMock.mockResolvedValue({ ok: true, error: null });
});

describe("BusinessFactsCard", () => {
  it("saves qualifier, duration and lifecycle flags in the API shape", async () => {
    render(<BusinessFactsCard agent={agentFixture()} locale="en" />);

    // qualifier → estimate
    const qualifier = screen.getAllByLabelText("Price type")[0];
    fireEvent.change(qualifier, { target: { value: "estimate" } });

    // duration → 60
    const duration = screen.getAllByLabelText("Duration (min)")[0];
    fireEvent.change(duration, { target: { value: "60" } });

    // deactivate the service
    const offered = screen.getAllByLabelText("Offered")[0];
    fireEvent.click(offered);

    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(patchMock).toHaveBeenCalledTimes(1));
    const [agentId, patch] = patchMock.mock.calls[0];
    expect(agentId).toBe("11111111-1111-1111-1111-111111111111");

    const services = (patch as { business_facts: { services: Record<string, unknown>[] } })
      .business_facts.services;
    expect(services).toHaveLength(2);
    expect(services[0]).toMatchObject({
      name: "Damenhaarschnitt",
      price_qualifier: "estimate",
      duration_minutes: 60,
      active: false,
      bookable: true,
      aliases: ["women's haircut"],
    });
    // the untouched second row keeps its own values
    expect(services[1]).toMatchObject({
      name: "Herrenschnitt",
      price_qualifier: "from",
      duration_minutes: 30,
      active: true,
    });
  });

  it("filters the service list by name or alias without dropping rows", async () => {
    render(<BusinessFactsCard agent={agentFixture()} locale="en" />);

    expect(screen.getAllByPlaceholderText("Service name")).toHaveLength(2);

    const filter = screen.getByLabelText("Filter services");
    fireEvent.change(filter, { target: { value: "women's" } });

    // only the aliased service remains visible — and editing it still targets row 0
    expect(screen.getAllByPlaceholderText("Service name")).toHaveLength(1);
    expect(screen.getByDisplayValue("Damenhaarschnitt")).toBeInTheDocument();

    const duration = screen.getAllByLabelText("Duration (min)")[0];
    fireEvent.change(duration, { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(patchMock).toHaveBeenCalledTimes(1));
    const services = (
      patchMock.mock.calls[0][1] as { business_facts: { services: Record<string, unknown>[] } }
    ).business_facts.services;
    expect(services[0]).toMatchObject({ name: "Damenhaarschnitt", duration_minutes: 50 });
    expect(services[1]).toMatchObject({ name: "Herrenschnitt", duration_minutes: 30 });
  });

  it("keeps owner-authored discount translations in the PATCH payload", async () => {
    // V2.2 A3 (V21-N2): description_en/conditions_en/description_sq/…
    // must survive the form → API write — they used to be dropped silently.
    render(<BusinessFactsCard agent={agentFixture()} locale="en" />);

    const sqDesc = screen.getByPlaceholderText("Albanian text (optional)");
    fireEvent.change(sqDesc, { target: { value: "10% për studentët" } });
    const sqCond = screen.getByPlaceholderText("Albanian conditions (optional)");
    fireEvent.change(sqCond, { target: { value: "E hënë deri të enjte" } });

    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patchMock).toHaveBeenCalledTimes(1));

    const discounts = (
      patchMock.mock.calls[0][1] as {
        business_facts: { discounts: Record<string, string>[] };
      }
    ).business_facts.discounts;
    expect(discounts).toHaveLength(1);
    expect(discounts[0]).toMatchObject({
      description: "10% für Studierende",
      conditions: "mit Ausweis",
      description_en: "10% for students",
      conditions_en: "with student ID",
      description_sq: "10% për studentët",
      conditions_sq: "E hënë deri të enjte",
    });
  });
});
