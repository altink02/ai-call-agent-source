"use client";

import { useActionState } from "react";

import { type FormState, loginAction, setupAction } from "@/app/actions/session";
import { type Locale, translator } from "@/lib/dictionaries";

/**
 * Sign-in and first-run setup forms.
 *
 * These receive a **locale**, not a translator function. That is not a style choice: Next.js
 * refuses to serialise a function across the server/client boundary ("Functions cannot be passed
 * directly to Client Components unless you explicitly expose it by marking it with 'use server'").
 * The build does not catch it — it only fails at request time, with a 500 on the login page. The
 * dictionaries are static data, so the client builds its own translator from the locale string.
 */

const inputClass =
  "w-full rounded-lg border border-line-strong bg-surface-overlay px-3 py-2 text-sm text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none";

const labelClass = "mb-1.5 block text-xs font-medium text-ink-secondary";

const buttonClass =
  "w-full rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-surface-base transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50";

function ErrorNote({ state, locale }: { state: FormState; locale: Locale }) {
  if (!state.error) return null;
  const t = translator(locale);
  const message = state.unreachable ? t("login.unreachable") : state.error;
  return (
    <p
      role="alert"
      className="rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-xs leading-relaxed text-ink-secondary"
    >
      {message}
    </p>
  );
}

export function LoginForm({
  next,
  expired,
  locale,
}: {
  next: string;
  expired: boolean;
  locale: Locale;
}) {
  const t = translator(locale);
  const [state, action, pending] = useActionState(loginAction, {
    error: null,
    unreachable: false,
  });

  return (
    <form action={action} className="space-y-4">
      {expired && !state.error ? (
        <p className="rounded-lg border border-warn/30 bg-warn-soft px-3 py-2 text-xs text-ink-secondary">
          {t("state.sessionExpiredHint")}
        </p>
      ) : null}

      <input type="hidden" name="next" value={next} />

      <div>
        <label className={labelClass} htmlFor="email">
          {t("login.email")}
        </label>
        <input
          id="email"
          name="email"
          type="email"
          autoComplete="username"
          required
          autoFocus
          className={inputClass}
        />
      </div>

      <div>
        <label className={labelClass} htmlFor="password">
          {t("login.password")}
        </label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete="current-password"
          required
          className={inputClass}
        />
      </div>

      <ErrorNote state={state} locale={locale} />

      <button type="submit" disabled={pending} className={buttonClass}>
        {pending ? t("login.submitting") : t("action.signIn")}
      </button>
    </form>
  );
}

export function SetupForm({ locale }: { locale: Locale }) {
  const t = translator(locale);
  const [state, action, pending] = useActionState(setupAction, {
    error: null,
    unreachable: false,
  });

  return (
    <form action={action} className="space-y-4">
      <div>
        <label className={labelClass} htmlFor="full_name">
          {t("setup.fullName")}
        </label>
        <input id="full_name" name="full_name" required autoFocus className={inputClass} />
      </div>

      <div>
        <label className={labelClass} htmlFor="email">
          {t("login.email")}
        </label>
        <input id="email" name="email" type="email" autoComplete="username" required className={inputClass} />
      </div>

      <div>
        <label className={labelClass} htmlFor="password">
          {t("login.password")}
        </label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete="new-password"
          required
          minLength={12}
          className={inputClass}
        />
        {/* The API enforces its own policy; stating the requirement here avoids a round trip. */}
        <p className="mt-1 text-[11px] text-ink-muted">
          At least 12 characters. Must not contain the email name or a common password.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div>
          <label className={labelClass} htmlFor="organization_name">
            {t("setup.orgName")}
          </label>
          <input id="organization_name" name="organization_name" required className={inputClass} />
        </div>
        <div>
          <label className={labelClass} htmlFor="organization_slug">
            {t("setup.orgSlug")}
          </label>
          <input
            id="organization_slug"
            name="organization_slug"
            required
            pattern="[a-z0-9-]+"
            className={inputClass}
            placeholder="acme-gmbh"
          />
        </div>
      </div>

      <div>
        <label className={labelClass} htmlFor="country_code">
          {t("setup.country")}
        </label>
        <select id="country_code" name="country_code" defaultValue="DE" className={inputClass}>
          <option value="DE">Germany (DE)</option>
          <option value="AT">Austria (AT)</option>
          <option value="CH">Switzerland (CH)</option>
          <option value="XK">Kosovo (XK)</option>
          <option value="AL">Albania (AL)</option>
          <option value="GB">United Kingdom (GB)</option>
          <option value="US">United States (US)</option>
        </select>
      </div>

      <ErrorNote state={state} locale={locale} />

      <button type="submit" disabled={pending} className={buttonClass}>
        {pending ? t("setup.creating") : t("setup.create")}
      </button>
    </form>
  );
}
