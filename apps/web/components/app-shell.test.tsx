/**
 * Application shell tests: the desktop sidebar and the mobile navigation drawer.
 *
 * The drawer exists because the sidebar is `hidden lg:flex` — without it, the dashboard is
 * a dead end below the `lg` breakpoint: no link to any page except the brand logo. These
 * tests pin three things:
 *
 * 1. Every navigation link reachable on desktop is also reachable from the mobile drawer
 *    (parity — a new nav entry added to only one of the two would be caught here).
 * 2. The drawer is a native `<details>` toggled by a labelled `summary`, so it works
 *    without JavaScript and is announced correctly to assistive technology.
 * 3. The desktop sidebar keeps its responsive contract (`hidden` below `lg`).
 */

import type { ComponentProps } from "react";
import { render, screen, within } from "@testing-library/react";
import { AppShell } from "@/components/app-shell";
import type { AppContext } from "@/lib/context";
import { beforeEach, describe, expect, it, vi } from "vitest";

// Server-only modules must never load in a jsdom test: `lib/api` imports `server-only`,
// which throws outside a React Server Components runtime, and the session server actions
// pull in cookies and the API client.
vi.mock("@/lib/api", () => ({ apiBaseUrl: "http://127.0.0.1:8000" }));
vi.mock("@/app/actions/session", () => ({
  logoutAction: vi.fn(),
  setLocaleAction: vi.fn(),
}));

// next/link and next/navigation expect an mounted App Router; tests only need anchors.
vi.mock("next/link", () => ({
  default: function LinkMock({
    href,
    children,
    ...rest
  }: ComponentProps<"a"> & { href: unknown }) {
    return (
      <a href={typeof href === "string" ? href : "#"} {...rest}>
        {children}
      </a>
    );
  },
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/agents",
}));

function makeCtx(): AppContext {
  const t = ((key: string) => key) as AppContext["t"];
  return {
    session: {} as AppContext["session"],
    api: {} as AppContext["api"],
    me: {
      user: {
        full_name: "Test Admin",
        email: "admin@testfirma.example",
        is_superadmin: false,
      },
      role: "admin",
    } as unknown as AppContext["me"],
    meError: null,
    locale: "en",
    t,
  } as unknown as AppContext;
}

/**
 * The six owner-facing navigation groups, in order (ARENA MASTER PROMPT V2 §3):
 * Home | Agents | Conversations | Customers | Calendar | Settings. Sub-pages
 * (knowledge, providers, tools, system, the legacy /contacts and /campaigns
 * management pages) are intentionally NOT here — they live one level down and
 * are linked from their group's landing page.
 */
const EXPECTED_HREFS = [
  "/",
  "/agents",
  "/calls",
  "/customers",
  "/calendar",
  "/settings",
];

describe("AppShell navigation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders every nav link in the desktop sidebar", () => {
    const { container } = render(
      <AppShell ctx={makeCtx()}>
        <p>page content</p>
      </AppShell>,
    );

    const aside = container.querySelector("aside");
    expect(aside).not.toBeNull();
    const links = within(aside as HTMLElement).getAllByRole("link");
    const hrefs = links.map((link) => link.getAttribute("href"));
    for (const expected of EXPECTED_HREFS) {
      expect(hrefs).toContain(expected);
    }
  });

  it("keeps the sidebar hidden below the lg breakpoint", () => {
    const { container } = render(
      <AppShell ctx={makeCtx()}>
        <p>page content</p>
      </AppShell>,
    );
    const aside = container.querySelector("aside");
    const classes = aside?.className ?? "";
    expect(classes).toContain("hidden");
    expect(classes).toContain("lg:flex");
  });

  it("offers the same links in the mobile drawer (parity with the sidebar)", () => {
    const { container } = render(
      <AppShell ctx={makeCtx()}>
        <p>page content</p>
      </AppShell>,
    );

    const drawer = container.querySelector("details");
    expect(drawer, "the mobile navigation drawer must exist").not.toBeNull();
    expect(drawer?.className).toContain("lg:hidden");

    const drawerLinks = within(drawer as HTMLElement).getAllByRole("link");
    const drawerHrefs = drawerLinks.map((link) => link.getAttribute("href"));
    for (const expected of EXPECTED_HREFS) {
      expect(drawerHrefs, `mobile drawer is missing ${expected}`).toContain(expected);
    }
  });

  it("toggles the drawer from a labelled summary button", () => {
    render(
      <AppShell ctx={makeCtx()}>
        <p>page content</p>
      </AppShell>,
    );

    const summary = document.querySelector("summary");
    expect(summary, "the drawer needs a summary toggle").not.toBeNull();
    // The summary carries the menu label for assistive technology…
    expect(summary?.getAttribute("aria-label")).toBe("nav.menu");

    const drawer = summary?.closest("details");
    expect(drawer).not.toBeNull();
    expect(drawer?.open).toBe(false);

    // …and a click opens it natively — no client-side JavaScript required.
    summary?.click();
    expect(drawer?.open).toBe(true);
  });

  it("renders page content and the sign-out control", () => {
    render(
      <AppShell ctx={makeCtx()}>
        <p>page content</p>
      </AppShell>,
    );
    expect(screen.getByText("page content")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "action.signOut" })).toBeInTheDocument();
  });
});
