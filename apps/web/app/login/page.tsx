import { redirect } from "next/navigation";

import { LoginForm, SetupForm } from "@/app/login/forms";
import { Card, CardBody, CardHeader, ErrorPanel, Pill } from "@/components/ui";
import { anonymous, apiBaseUrl, apiGet } from "@/lib/api";
import { getTranslator } from "@/lib/i18n";
import { getSession } from "@/lib/session";
import type { MeResponse, SetupStatusResponse } from "@/lib/types";

/**
 * Sign-in and first-run setup.
 *
 * The page decides which form to show from `GET /auth/setup-status`, which the API exposes
 * unauthenticated specifically so a fresh installation can be bootstrapped. It never assumes:
 * if the API is unreachable the page says so instead of showing a form that cannot work.
 */
export default async function LoginPage(props: PageProps<"/login">) {
  const params = await props.searchParams;
  const { locale, t } = await getTranslator();

  // Already signed in? Only redirect when the API still accepts the token. A cookie that merely
  // exists is not a session: a stale cookie (for example from an older database) would otherwise
  // bounce between `/` (API says 401 -> redirect to /login) and `/login` (cookie exists -> redirect
  // to /) forever — the ERR_TOO_MANY_REDIRECTS loop.
  const session = await getSession();
  const sessionValid = session
    ? (
        await apiGet<MeResponse>("/auth/me", {
          accessToken: session.accessToken,
          tenantId: session.tenantId,
        })
      ).ok
    : false;
  if (sessionValid) redirect("/");

  const nextParam = params.next;
  const next = typeof nextParam === "string" && nextParam.startsWith("/") ? nextParam : "/";
  const expired = params.reason === "expired" || (session !== null && !sessionValid);

  const status = await apiGet<SetupStatusResponse>("/auth/setup-status", anonymous);

  if (!status.ok) {
    return (
      <Shell>
        <ErrorPanel
          title={t("state.error")}
          message={status.message}
          status={status.status}
          code={status.code}
        />
        <p className="mt-4 text-center font-mono text-[11px] text-ink-muted">{apiBaseUrl}</p>
      </Shell>
    );
  }

  const setup = status.data;

  return (
    <Shell>
      {setup.needs_setup ? (
        <Card>
          <CardHeader
            title={t("setup.title")}
            subtitle={t("setup.subtitle")}
            action={<Pill tone="warn">{setup.hardware_profile}</Pill>}
          />
          <CardBody>
            <div className="mb-5 rounded-lg border border-line-subtle bg-surface-overlay px-3 py-2.5">
              <p className="text-[10px] font-semibold tracking-wide text-ink-muted uppercase">
                {t("setup.detected")}
              </p>
              <p className="mt-1 text-xs leading-relaxed text-ink-secondary">
                {setup.hardware_summary}
              </p>
            </div>

            {setup.warnings.length > 0 ? (
              <ul className="mb-5 space-y-1">
                {setup.warnings.map((warning) => (
                  <li key={warning} className="flex gap-2 text-xs text-ink-muted">
                    <span aria-hidden className="text-warn">
                      •
                    </span>
                    <span>{warning}</span>
                  </li>
                ))}
              </ul>
            ) : null}

            <SetupForm locale={locale} />
          </CardBody>
        </Card>
      ) : (
        <Card>
          <CardHeader title={t("login.title")} subtitle={t("login.subtitle")} />
          <CardBody>
            <LoginForm next={next} expired={expired} locale={locale} />
          </CardBody>
        </Card>
      )}

      <p className="mt-4 text-center font-mono text-[11px] text-ink-muted">{apiBaseUrl}</p>
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center px-4 py-12">
      <div className="w-full max-w-md">{children}</div>
    </div>
  );
}
