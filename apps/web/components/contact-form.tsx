"use client";

import { useActionState, useEffect, useState } from "react";

import { type ContactFormState, createContactAction } from "@/app/actions/contacts";
import { Field, FormError, FormSuccess, SubmitButton, inputClass } from "@/components/form-controls";
import { type Locale, translator } from "@/lib/dictionaries";

/**
 * Create-contact form.
 *
 * The contacts page had no create affordance at all — the API supported
 * POST /contacts the whole time. The panel opens by default when the list is
 * empty (the moment you would look for it) and can be toggled afterwards.
 * Validation lives server-side; the API's message is shown verbatim.
 */
export function ContactForm({
  locale,
  initiallyOpen,
}: {
  locale: Locale;
  initiallyOpen: boolean;
}) {
  const t = translator(locale);
  const [open, setOpen] = useState(initiallyOpen);
  const [state, action] = useActionState<ContactFormState, FormData>(createContactAction, {
    error: null,
    fieldErrors: {},
    created: false,
  });

  // After a successful create, show the confirmation and close the panel so the
  // next contact starts from a clean form.
  useEffect(() => {
    if (state.created) setOpen(false);
  }, [state.created]);

  const translate = (key: string): string => {
    try {
      return t(key as Parameters<typeof t>[0]);
    } catch {
      return key;
    }
  };

  if (!open) {
    return (
      <div className="flex items-center justify-end gap-3">
        {state.created ? (
          <FormSuccess message={t("contacts.created")} />
        ) : null}
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-surface-base transition-opacity hover:opacity-90"
        >
          + {t("contacts.new")}
        </button>
      </div>
    );
  }

  return (
    <form action={action} className="rounded-xl border border-line-subtle bg-surface-raised p-4">
      <div className="mb-3 flex items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-ink-primary">{t("contacts.formTitle")}</h2>
        <button
          type="button"
          onClick={() => setOpen(false)}
          className="text-xs text-ink-muted hover:text-ink-secondary"
        >
          ✕
        </button>
      </div>

      <FormError error={state.error} translate={translate} />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Field
          label={t("contacts.form.first")}
          htmlFor="first_name"
          error={
            state.fieldErrors.first_name ? translate(state.fieldErrors.first_name) : null
          }
        >
          <input id="first_name" name="first_name" maxLength={120} className={inputClass} />
        </Field>
        <Field
          label={t("contacts.form.last")}
          htmlFor="last_name"
          error={state.fieldErrors.last_name ? translate(state.fieldErrors.last_name) : null}
        >
          <input id="last_name" name="last_name" maxLength={120} className={inputClass} />
        </Field>
        <Field
          label={t("contacts.form.phone")}
          htmlFor="phone"
          hint={t("contacts.form.phoneHint")}
          error={state.fieldErrors.phone ? translate(state.fieldErrors.phone) : null}
        >
          <input
            id="phone"
            name="phone"
            required
            minLength={3}
            maxLength={40}
            placeholder="+49 170 1234567"
            className={inputClass}
          />
        </Field>
        <Field label={t("contacts.form.language")} htmlFor="language">
          <select id="language" name="language" defaultValue="de" className={inputClass}>
            <option value="de">Deutsch</option>
            <option value="sq">Shqip</option>
            <option value="en">English</option>
          </select>
        </Field>
        <Field label={t("contacts.form.company")} htmlFor="company">
          <input id="company" name="company" maxLength={200} className={inputClass} />
        </Field>
      </div>

      <div className="mt-4">
        <SubmitButton pendingLabel="…">{t("contacts.form.submit")}</SubmitButton>
      </div>
    </form>
  );
}
