"use client";

import { useActionState, useState } from "react";

import { type AgentFormState, createAgentAction } from "@/app/actions/agents";
import {
  Checkbox,
  Field,
  FormError,
  SubmitButton,
  inputClass,
  labelClass,
} from "@/components/form-controls";
import { type Locale, translator } from "@/lib/dictionaries";
import type { TemplateInfo } from "@/lib/types";

/**
 * Create-agent form.
 *
 * The template selector is the important part: it drives what the API fills in. Choosing a template
 * populates the greeting, the system prompt and the suggested tool bindings server-side, so the
 * operator does not have to write a prompt to get a working agent. The preview panel shows what the
 * selected template will give them, using the template catalogue's own text — the dashboard does
 * not paraphrase it, because the template descriptions are written for the person choosing.
 */
export function NewAgentForm({
  locale,
  templates,
}: {
  locale: Locale;
  templates: TemplateInfo[];
}) {
  const t = translator(locale);
  const [state, action] = useActionState<AgentFormState, FormData>(createAgentAction, {
    error: null,
    fieldErrors: {},
  });

  const [templateKey, setTemplateKey] = useState("custom_blank");
  const selected = templates.find((template) => template.key === templateKey);

  /** `FormError` needs a lookup that tolerates the API's own messages. */
  const translate = (key: string): string => {
    try {
      return t(key as Parameters<typeof t>[0]);
    } catch {
      return key;
    }
  };

  const greetingFor = (template: TemplateInfo | undefined): string => {
    if (!template) return "";
    if (locale === "de") return template.greeting_de;
    if (locale === "sq") return template.greeting_sq;
    return template.greeting_en;
  };

  return (
    <form action={action} className="space-y-6">
      <FormError error={state.error} translate={translate} />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <div className="space-y-5 lg:col-span-2">
          <Field
            label={t("agents.name")}
            htmlFor="name"
            error={state.fieldErrors.name ? translate(state.fieldErrors.name) : null}
          >
            <input
              id="name"
              name="name"
              required
              maxLength={200}
              autoFocus
              placeholder="Kundenservice Acme"
              className={inputClass}
            />
          </Field>

          <Field label={t("agents.description")} htmlFor="description">
            <textarea
              id="description"
              name="description"
              rows={2}
              maxLength={4000}
              className={inputClass}
            />
          </Field>

          <Field
            label={t("agents.template")}
            htmlFor="template"
            hint={selected ? selected.description : undefined}
          >
            <select
              id="template"
              name="template"
              value={templateKey}
              onChange={(event) => setTemplateKey(event.target.value)}
              className={inputClass}
            >
              {templates.map((template) => (
                <option key={template.key} value={template.key}>
                  {template.name} · {template.direction}
                </option>
              ))}
            </select>
          </Field>

          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
            <Field label={t("agents.direction")} htmlFor="direction">
              <select
                id="direction"
                name="direction"
                defaultValue={selected?.direction ?? "inbound"}
                key={selected?.direction ?? "inbound"}
                className={inputClass}
              >
                <option value="inbound">inbound</option>
                <option value="outbound">outbound</option>
                <option value="both">both</option>
              </select>
            </Field>

            <Field label={t("agents.timezone")} htmlFor="timezone">
              <input
                id="timezone"
                name="timezone"
                defaultValue="Europe/Berlin"
                className={inputClass}
              />
            </Field>
          </div>

          <fieldset className="space-y-3">
            <legend className={labelClass}>{t("agents.supportedLanguages")}</legend>
            <p className="text-[11px] text-ink-muted">{t("agents.supportedLanguagesHint")}</p>
            <div className="flex flex-wrap gap-4">
              {(["de", "sq", "en"] as const).map((code) => (
                <Checkbox
                  key={code}
                  name={`lang_${code}`}
                  label={code === "de" ? "Deutsch" : code === "sq" ? "Shqip" : "English"}
                  defaultChecked
                />
              ))}
            </div>
            {state.fieldErrors.languages ? (
              <p role="alert" className="text-[11px] text-danger">
                {translate(state.fieldErrors.languages)}
              </p>
            ) : null}
          </fieldset>

          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
            <Field
              label={t("agents.defaultLanguage")}
              htmlFor="default_language"
              error={
                state.fieldErrors.default_language
                  ? translate(state.fieldErrors.default_language)
                  : null
              }
            >
              <select
                id="default_language"
                name="default_language"
                defaultValue={selected?.default_language ?? "de"}
                key={`lang-${selected?.default_language ?? "de"}`}
                className={inputClass}
              >
                <option value="de">Deutsch</option>
                <option value="sq">Shqip</option>
                <option value="en">English</option>
              </select>
            </Field>

            <Field label={t("agents.addressForm")} htmlFor="address_form">
              <select id="address_form" name="address_form" defaultValue="Sie" className={inputClass}>
                <option value="Sie">Sie (formal)</option>
                <option value="Du">Du (informal)</option>
              </select>
            </Field>
          </div>

          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
            <Field label={t("agents.albanianVariant")} htmlFor="albanian_variant">
              <select
                id="albanian_variant"
                name="albanian_variant"
                defaultValue="auto"
                className={inputClass}
              >
                <option value="auto">auto</option>
                <option value="standard">standard (Tosk)</option>
                <option value="kosovo">kosovo (Gheg)</option>
              </select>
            </Field>

            <Field label={t("agents.maxCallSeconds")} htmlFor="max_call_seconds">
              <input
                id="max_call_seconds"
                name="max_call_seconds"
                type="number"
                min={30}
                max={7200}
                defaultValue={600}
                className={inputClass}
              />
            </Field>
          </div>

          <Field
            label={t("agents.greeting")}
            htmlFor="greeting"
            hint={t("agents.greetingHint")}
          >
            <textarea
              id="greeting"
              name="greeting"
              rows={3}
              maxLength={4000}
              placeholder={greetingFor(selected)}
              className={inputClass}
            />
          </Field>

          <fieldset className="space-y-3">
            <legend className={labelClass}>{t("agents.settings")}</legend>
            <Checkbox
              name="language_switch_enabled"
              label={t("agents.languageSwitch")}
              defaultChecked
            />
            <Checkbox name="disclosure_required" label={t("agents.disclosureRequired")} defaultChecked />
          </fieldset>

          <Field label={t("agents.recordingMode")} htmlFor="recording_mode">
            <select
              id="recording_mode"
              name="recording_mode"
              defaultValue="off"
              className={inputClass}
            >
              <option value="off">off</option>
              <option value="mixed">mixed</option>
              <option value="separate">separate</option>
            </select>
          </Field>
        </div>

        {/* Template preview — the catalogue's own text, not a paraphrase. */}
        <aside className="lg:col-span-1">
          <div className="sticky top-4 space-y-4 rounded-xl border border-line-subtle bg-surface-raised p-4">
            <div>
              <p className="text-[10px] font-semibold tracking-wider text-ink-muted uppercase">
                {t("agents.template")}
              </p>
              <p className="mt-1 text-sm font-medium text-ink-primary">
                {selected?.name ?? "—"}
              </p>
              <p className="mt-1 text-xs leading-relaxed text-ink-secondary">
                {selected?.description}
              </p>
            </div>

            {selected && selected.suggested_tools.length > 0 ? (
              <div>
                <p className="mb-1.5 text-[10px] font-semibold tracking-wider text-ink-muted uppercase">
                  {t("agents.suggestedTools")}
                </p>
                <ul className="space-y-0.5">
                  {selected.suggested_tools.slice(0, 12).map((tool) => (
                    <li key={tool} className="font-mono text-[11px] text-ink-muted">
                      {tool}
                    </li>
                  ))}
                </ul>
                {selected.suggested_tools.length > 12 ? (
                  <p className="mt-1 text-[11px] text-ink-muted">
                    +{selected.suggested_tools.length - 12}
                  </p>
                ) : null}
              </div>
            ) : null}

            {greetingFor(selected) ? (
              <div>
                <p className="mb-1.5 text-[10px] font-semibold tracking-wider text-ink-muted uppercase">
                  {t("agents.greeting")}
                </p>
                <p className="text-xs leading-relaxed text-ink-secondary italic">
                  {greetingFor(selected)}
                </p>
              </div>
            ) : null}
          </div>
        </aside>
      </div>

      <div className="flex items-center gap-3 border-t border-line-subtle pt-5">
        <SubmitButton pendingLabel={t("agents.creating")}>{t("agents.create")}</SubmitButton>
        <a
          href="/agents"
          className="rounded-lg border border-line-strong bg-surface-overlay px-4 py-2 text-sm font-medium text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink-primary"
        >
          {t("action.cancel")}
        </a>
      </div>
    </form>
  );
}
