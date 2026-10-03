import type { ReactNode } from "react";

import { AppShell } from "@/components/app-shell";
import { requireSession } from "@/lib/context";

/**
 * Layout for every authenticated route.
 *
 * The route group `(app)` exists purely to scope this layout: it does not appear in any URL. This
 * is where authentication is enforced for the whole dashboard, so no page can forget it.
 *
 * `requireSession()` redirects to `/login` when there is no session or the API rejects it, and
 * returns a context with `meError` set when the API is merely unreachable. That distinction is
 * preserved all the way into the shell, which renders an inline banner rather than a blank page.
 */
export default async function AppLayout({ children }: { children: ReactNode }) {
  const ctx = await requireSession();
  return <AppShell ctx={ctx}>{children}</AppShell>;
}
