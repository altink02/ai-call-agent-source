/**
 * The application shell: sidebar navigation, header and sign-out.
 *
 * Server Component. Sign-out is a `<form>` posting directly to a Server Action, so it works with
 * JavaScript disabled — appropriate for an operations tool where an operator may need to get out
 * of a stuck session.
 */

import Link from "next/link";
import type { ReactNode } from "react";

import { logoutAction } from "@/app/actions/session";
import { LocaleSwitcher } from "@/components/locale-switcher";
import { NavLink } from "@/components/nav-link";
import { Pill } from "@/components/ui";
import { apiBaseUrl } from "@/lib/api";
import type { AppContext } from "@/lib/context";

interface NavItem {
  href: string;
  label: string;
}

/**
 * No counts are shown next to nav entries.
 *
 * That is a deliberate choice, not an omission: the shell renders on every route, so putting list
 * totals here would add an API round trip to every navigation and would make the whole sidebar
 * fail whenever one of those endpoints is slow. Counts belong on the page that owns the data.
 */
export function AppShell({ ctx, children }: { ctx: AppContext; children: ReactNode }) {
  const { t, me, meError, locale } = ctx;

  /**
   * Exactly the six owner-facing navigation groups, in order:
   * Home | Agents | Conversations | Customers | Calendar | Settings.
   *
   * (ARENA MASTER PROMPT V2 §3.) Customers is a hub whose secondary views are
   * Contacts, Tickets, Callbacks and Campaigns; Calendar holds availability and
   * appointments. Sub-pages live one level down and are linked from their
   * group's landing page (knowledge under Agents; providers/tools/system under
   * Settings) so the sidebar never offers a dead link. The legacy URLs
   * `/contacts` and `/campaigns` keep working — they remain the full management
   * pages behind the Customers hub. This flat six is pinned by the tests.
   */
  const items: NavItem[] = [
    { href: "/", label: t("nav.home") },
    { href: "/agents", label: t("nav.agents") },
    { href: "/calls", label: t("nav.conversations") },
    { href: "/customers", label: t("nav.customers") },
    { href: "/calendar", label: t("nav.calendar") },
    { href: "/settings", label: t("nav.settings") },
  ];

  /** The nav itself, shared by the desktop sidebar and the mobile drawer. */
  const navGroups = (
    <>
      <div>
        <div className="space-y-0.5">
          {items.map((item) => (
            <NavLink key={item.href} href={item.href} label={item.label} />
          ))}
        </div>
      </div>
    </>
  );

  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-60 shrink-0 flex-col border-r border-line-subtle bg-surface-raised lg:flex">
        <div className="border-b border-line-subtle px-4 py-4">
          <Link href="/" className="block">
            <span className="block text-sm font-semibold tracking-tight text-ink-primary">
              {t("app.name")}
            </span>
            <span className="mt-0.5 block text-[11px] text-ink-muted">{t("app.tagline")}</span>
          </Link>
        </div>

        <nav className="flex-1 space-y-5 overflow-y-auto px-3 py-4" aria-label={t("nav.menu")}>
          {navGroups}
        </nav>

        <div className="border-t border-line-subtle px-4 py-3">
          <p className="text-[10px] tracking-wide text-ink-muted uppercase">{t("system.apiBase")}</p>
          <p className="mt-0.5 truncate font-mono text-[11px] text-ink-secondary" title={apiBaseUrl}>
            {apiBaseUrl}
          </p>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-line-subtle bg-surface-raised px-4 py-3 lg:px-6">
          <div className="flex min-w-0 items-center gap-3">
            {/*
              Mobile navigation. The sidebar is `hidden lg:flex`, so below `lg` this drawer is
              the ONLY way to reach any page — without it the dashboard is a dead end on a
              phone. It is a native `<details>` element rather than a client component: the
              shell stays a Server Component, the toggle works with JavaScript disabled, and
              the browser handles Escape/blur semantics for free.
            */}
            <details className="group relative lg:hidden">
              <summary
                className="flex cursor-pointer list-none items-center gap-2 rounded-md border border-line-strong bg-surface-overlay px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink-primary [&::-webkit-details-marker]:hidden"
                aria-label={t("nav.menu")}
              >
                <svg
                  aria-hidden="true"
                  viewBox="0 0 16 16"
                  className="h-3.5 w-3.5"
                  fill="currentColor"
                >
                  <path d="M2 4h12v1.6H2V4zm0 3.2h12v1.6H2V7.2zm0 3.2h12V12H2v-1.6z" />
                </svg>
                {t("nav.menu")}
              </summary>
              <div className="absolute left-0 top-full z-50 mt-2 w-60 rounded-lg border border-line-subtle bg-surface-raised p-3 shadow-lg">
                <nav className="space-y-5" aria-label={t("nav.menu")}>
                  {navGroups}
                </nav>
              </div>
            </details>

            <Link href="/" className="text-sm font-semibold text-ink-primary lg:hidden">
              {t("app.name")}
            </Link>
            {me ? (
              <div className="hidden min-w-0 items-center gap-2 sm:flex">
                <span className="truncate text-sm text-ink-secondary">{me.user.full_name}</span>
                <span className="truncate text-xs text-ink-muted">{me.user.email}</span>
                {me.role ? <Pill tone="accent">{me.role}</Pill> : null}
                {me.user.is_superadmin ? <Pill tone="info">superadmin</Pill> : null}
              </div>
            ) : (
              <Pill tone="danger">{t("state.error")}</Pill>
            )}
          </div>

          <div className="flex items-center gap-3">
            <LocaleSwitcher current={locale} />
            <form action={logoutAction}>
              <button
                type="submit"
                className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink-primary"
              >
                {t("action.signOut")}
              </button>
            </form>
          </div>
        </header>

        {meError ? (
          <div className="border-b border-danger/30 bg-danger-soft px-4 py-2.5 lg:px-6">
            <p className="text-xs text-ink-secondary">
              <span className="font-medium text-danger">{t("state.error")}: </span>
              {meError.message}
            </p>
          </div>
        ) : null}

        <main className="flex-1 px-4 py-6 lg:px-6">{children}</main>

        <footer className="border-t border-line-subtle px-4 py-4 lg:px-6">
          <p className="text-[11px] text-ink-muted">{t("footer.builtFor")}</p>
        </footer>
      </div>
    </div>
  );
}
