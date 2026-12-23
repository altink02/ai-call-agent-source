/**
 * Home / Overview (V2 §3 + review §12): Reports must stay discoverable as a
 * secondary Home destination — the sidebar deliberately keeps six groups, so
 * this top-right entry point is the owner's path to Reports.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import OverviewPage from "./page";

vi.mock("@/lib/context", () => ({
  requireSession: vi.fn(async () => ({
    api: "http://test",
    t: (key: string) => key,
    locale: "en",
  })),
  // Every panel may fail independently; a uniform failure keeps the page
  // structure (header + destinations) without dragging in fixture data.
  load: vi.fn(async () => ({
    ok: false,
    status: 500,
    message: "stubbed",
    code: "stubbed",
  })),
}));

vi.mock("@/components/open-agent-test", () => ({
  OpenAgentTest: () => null,
}));

describe("Overview destinations", () => {
  it("offers Reports as a labelled Home destination", async () => {
    const ui = await OverviewPage();
    render(ui);
    const link = screen.getByRole("link", { name: /reports\.title/ });
    expect(link).toHaveAttribute("href", "/reports");
  });

  it("still renders the page shell when every panel fails", async () => {
    const ui = await OverviewPage();
    render(ui);
    // header title + the reports link — never a blank page
    expect(screen.getByText("overview.title")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /reports\.title/ })).toBeInTheDocument();
  });
});
