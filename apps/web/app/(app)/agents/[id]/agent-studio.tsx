"use client";

/**
 * Agent Studio (Phase 2) — one page for the whole agent lifecycle:
 * configure → preview → test → publish → correct → publish again.
 *
 * Tab architecture mirrors the owner's mental model, not the database:
 * Overview (what it is), Instructions (who it is), Script & playbook (what it
 * says), Rules (what it must/must not do), Effective prompt (what actually
 * reaches the model), Examples (taught answers), Playground (test it),
 * Versions (what is live vs draft).
 *
 * Every write goes through a server action; every failure shows the API's own
 * message. Nothing here claims success it did not get from the API.
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, useTransition } from "react";

import { DeleteForm, PublishForm } from "./agent-actions";
import { ExamplesPanel, PlaygroundPanel } from "./studio-playground";
import { StudioSimulations } from "./studio-simulations";
import { VoicePlaygroundPanel } from "./studio-voice";
import { BusinessFactsCard } from "./business-facts";
import {
  Card,
  CardBody,
  CardHeader,
  DataTable,
  EmptyState,
  HonestyBanner,
  Pill,
} from "@/components/ui";
import { Field, inputClass } from "@/components/form-controls";
import { getAgentVersionAction, patchAgentAction, rollbackAgentAction } from "@/app/actions/agents";
import { type Locale, translator } from "@/lib/dictionaries";
import { formatDateTime, formatDuration, humanise } from "@/lib/format";
import type {
  AgentDetail,
  AgentVersionPublic,
  ExamplePublic,
  PromptPreview,
} from "@/lib/types";

type TabKey =
  | "overview"
  | "instructions"
  | "playbook"
  | "rules"
  | "prompt"
  | "examples"
  | "playground"
  | "voice"
  | "versions";

const TABS: TabKey[] = [
  "overview",
  "instructions",
  "playbook",
  "rules",
  "prompt",
  "examples",
  "playground",
  "voice",
  "versions",
];

/** Configure keeps the editing tabs; testing moved to Voice & Test (V2 §5). */
const CONFIGURE_TABS: TabKey[] = [
  "overview",
  "instructions",
  "playbook",
  "rules",
  "prompt",
  "examples",
  "versions",
];

const SECTION_LABEL_KEY: Record<SectionKey, string> = {
  configure: "studio.sectionConfigure",
  voice_test: "studio.sectionVoiceTest",
  activity: "studio.sectionActivity",
};

const VOICE_MODE_LABEL_KEY: Record<VoiceTestMode, string> = {
  chat: "studio.modeChat",
  live: "studio.modeLive",
  simulations: "studio.modeSimulations",
};

/**
 * Human language labels (V2 §4): never a bare code chip, never a flag.
 * Falls back to the raw code for a language without a display name.
 */
function languageLabel(code: string, t: (key: string) => string): string {
  const base = code.split("-")[0].split("_")[0].toLowerCase();
  const key = `lang.${base}`;
  try {
    const label = t(key);
    return label === key ? code : label;
  } catch {
    return code;
  }
}

const TAB_LABEL_KEY: Record<TabKey, string> = {
  overview: "studio.tabOverview",
  instructions: "studio.tabInstructions",
  playbook: "studio.tabPlaybook",
  rules: "studio.tabRules",
  prompt: "studio.tabPrompt",
  examples: "studio.tabExamples",
  playground: "studio.tabPlayground",
  voice: "studio.tabVoice",
  versions: "studio.tabVersions",
};

const INSTRUCTION_FIELDS: Array<{ key: string; label: string }> = [
  { key: "professional_role", label: "Professional role" },
  { key: "business_identity", label: "Business identity" },
  { key: "objective", label: "Conversation objective" },
  { key: "personality", label: "Personality" },
  { key: "formality", label: "Formality" },
  { key: "tone", label: "Tone of voice" },
  { key: "response_length", label: "Preferred response length" },
  { key: "sales_approach", label: "Sales approach" },
  { key: "support_approach", label: "Technical-support approach" },
  { key: "closing_behavior", label: "Closing behaviour" },
];

const PLAYBOOK_FIELDS: Array<{ key: string; label: string }> = [
  { key: "opening", label: "Opening" },
  { key: "required_questions", label: "Required questions" },
  { key: "qualification", label: "Customer qualification" },
  { key: "objection_handling", label: "Objection handling" },
  { key: "troubleshooting", label: "Troubleshooting steps" },
  { key: "follow_up", label: "Follow-up questions" },
  { key: "closing", label: "Closing" },
  { key: "callback_conditions", label: "Callback conditions" },
  { key: "required_confirmations", label: "Required confirmations" },
];

export type SectionKey = "configure" | "voice_test" | "activity";
export type VoiceTestMode = "chat" | "live" | "simulations";

export interface StudioProps {
  agent: AgentDetail;
  versions: AgentVersionPublic[];
  examples: ExamplePublic[];
  draftPrompt: PromptPreview | null;
  publishedPrompt: PromptPreview | null;
  locale: Locale;
  /** Deep-link target from Home's "Open agent test" (V2 §3/§5). */
  initialSection?: SectionKey;
  /** Most recent conversations for this agent (Activity section, V2 §5). */
  recentCalls?: Array<{
    id: string;
    direction: string;
    state: string;
    started_at: string | null;
    duration_seconds: number;
    outcome: string | null;
    language: string | null;
  }>;
  recentCallsError?: string | null;
}

export function AgentStudio(props: StudioProps) {
  const t = translator(props.locale);
  const [section, setSection] = useState<SectionKey>(props.initialSection ?? "configure");
  const [tab, setTab] = useState<TabKey>("overview");
  const [voiceMode, setVoiceMode] = useState<VoiceTestMode>("chat");

  const isPublished = props.agent.current_version_id !== null;

  // Remember the owner's selection so Home's shortcut returns to THIS agent
  // instead of picking an arbitrary first published demo agent (V2 §5).
  useEffect(() => {
    try {
      localStorage.setItem("aca.lastAgentId", props.agent.id);
    } catch {
      // storage may be unavailable (private mode) — the shortcut falls back
    }
  }, [props.agent.id]);

  return (
    <div className="space-y-6">
      {/* Compact header: identity + lifecycle status (V2 §5). */}
      <div className="flex flex-wrap items-center gap-3">
        <Link
          href="/agents"
          className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
        >
          ← {t("action.back")}
        </Link>
        <Link
          href={`/agents/${props.agent.id}/training`}
          data-testid="training-studio-link"
          className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
        >
          {t("training.title")}
        </Link>
        <h1 className="text-xl font-semibold tracking-tight text-ink-primary">
          {props.agent.name}
        </h1>
        <Pill tone={isPublished ? "ok" : "warn"}>
          {isPublished ? t("agents.published") : t("agents.notPublished")}
        </Pill>
        <Pill tone="neutral">{humanise(props.agent.direction)}</Pill>
        <span className="text-xs text-ink-muted">{t("studio.headerHint")}</span>
      </div>

      {!isPublished ? (
        <HonestyBanner
          title={t("agents.notPublished")}
          reasons={[t("agents.unpublishedWarning")]}
          tone="warn"
        />
      ) : null}

      {/* Primary sections: Configure | Voice & Test | Activity (V2 §5). */}
      <nav
        aria-label={t("studio.sections")}
        className="flex flex-wrap gap-1 border-b border-line-subtle pb-px"
      >
        {(["configure", "voice_test", "activity"] as SectionKey[]).map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => setSection(key)}
            data-section={key}
            aria-current={section === key ? "page" : undefined}
            className={`-mb-px rounded-t-md border-b-2 px-4 py-2 text-sm font-medium ${
              section === key
                ? "border-accent text-accent"
                : "border-transparent text-ink-muted hover:text-ink-secondary"
            }`}
          >
            {t(SECTION_LABEL_KEY[key] as Parameters<typeof t>[0])}
          </button>
        ))}
      </nav>

      {section === "configure" ? (
        <div className="space-y-5">
          <nav className="flex flex-wrap gap-1 border-b border-line-subtle pb-px">
            {CONFIGURE_TABS.map((key) => (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                data-tab={key}
                aria-current={tab === key ? "page" : undefined}
                className={`-mb-px rounded-t-md border-b-2 px-3 py-2 text-xs font-medium ${
                  tab === key
                    ? "border-accent text-accent"
                    : "border-transparent text-ink-muted hover:text-ink-secondary"
                }`}
              >
                {t(TAB_LABEL_KEY[key] as Parameters<typeof t>[0])}
              </button>
            ))}
          </nav>

          {tab === "overview" ? <OverviewTab {...props} /> : null}
          {tab === "instructions" ? <InstructionsTab {...props} /> : null}
          {tab === "playbook" ? <PlaybookTab {...props} /> : null}
          {tab === "rules" ? <RulesTab {...props} /> : null}
          {tab === "prompt" ? <PromptTab {...props} /> : null}
          {tab === "examples" ? <ExamplesPanel {...props} /> : null}
          {tab === "versions" ? <VersionsTab {...props} /> : null}
        </div>
      ) : null}

      {section === "voice_test" ? (
        <div className="space-y-5">
          <TestConfigStrip agent={props.agent} locale={props.locale} />

          <nav
            aria-label={t("studio.sectionVoiceTest")}
            className="flex flex-wrap gap-1 border-b border-line-subtle pb-px"
          >
            {(["chat", "live", "simulations"] as VoiceTestMode[]).map((key) => (
              <button
                key={key}
                type="button"
                onClick={() => setVoiceMode(key)}
                data-voice-mode={key}
                aria-current={voiceMode === key ? "page" : undefined}
                className={`-mb-px rounded-t-md border-b-2 px-4 py-2 text-sm font-medium ${
                  voiceMode === key
                    ? "border-accent text-accent"
                    : "border-transparent text-ink-muted hover:text-ink-secondary"
                }`}
              >
                {t(VOICE_MODE_LABEL_KEY[key] as Parameters<typeof t>[0])}
              </button>
            ))}
          </nav>

          {voiceMode === "chat" ? <PlaygroundPanel {...props} /> : null}
          {voiceMode === "live" ? <VoicePlaygroundPanel agent={props.agent} /> : null}
          {voiceMode === "simulations" ? (
            <StudioSimulations agentId={props.agent.id} locale={props.locale} />
          ) : null}
        </div>
      ) : null}

      {section === "activity" ? <ActivityPanel {...props} /> : null}
    </div>
  );
}

/**
 * Persistent test-configuration strip (V2 §5): the effective language, model,
 * voice and draft/published source this agent's tests will actually use.
 */
function TestConfigStrip({ agent, locale }: { agent: AgentDetail; locale: Locale }) {
  const t = translator(locale);
  const isPublished = agent.current_version_id !== null;
  return (
    <div
      className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-lg border border-line-subtle bg-surface-overlay px-4 py-2.5 text-xs"
      data-testid="test-config-strip"
    >
      <span className="text-ink-muted">
        {t("studio.stripLanguage")}:{" "}
        <span className="font-medium text-ink-primary">
          {languageLabel(agent.default_language, t as (key: string) => string)}
        </span>
      </span>
      <span className="text-ink-muted">
        {t("studio.stripModel")}:{" "}
        <span className="font-mono font-medium text-ink-primary">
          {agent.llm_model_key ?? t("studio.stripModelDefault")}
        </span>
      </span>
      <span className="text-ink-muted">
        {t("studio.stripVoice")}:{" "}
        <span className="font-mono font-medium text-ink-primary">
          {agent.voice_id ?? t("studio.stripVoiceDefault")}
        </span>
      </span>
      <span className="text-ink-muted">
        {t("studio.stripSource")}:{" "}
        <Pill tone={isPublished ? "ok" : "warn"}>
          {isPublished ? t("playground.configPublished") : t("playground.configDraft")}
        </Pill>
      </span>
      <span className="text-ink-muted">{t("studio.stripHint")}</span>
    </div>
  );
}

/**
 * Activity (V2 §5): this agent's recent conversations with outcomes — the
 * owner's "what has it actually done?" view, linked to the full history.
 */
function ActivityPanel({
  agent,
  locale,
  recentCalls,
  recentCallsError,
}: StudioProps) {
  const t = translator(locale);
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          title={t("activity.title")}
          subtitle={t("activity.subtitle")}
          action={
            <Link
              href="/calls"
              className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
            >
              {t("action.viewAll")} →
            </Link>
          }
        />
        <CardBody className="px-0 py-0">
          {recentCallsError ? (
            <p className="px-4 py-3 text-xs text-danger">{recentCallsError}</p>
          ) : !recentCalls || recentCalls.length === 0 ? (
            <div className="px-4 py-3">
              <EmptyState title={t("activity.empty")} hint={t("activity.emptyHint")} />
            </div>
          ) : (
            <ul className="divide-y divide-line-subtle">
              {recentCalls.map((call) => (
                <li
                  key={call.id}
                  className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5"
                >
                  <span className="flex min-w-0 flex-wrap items-center gap-2 text-xs">
                    <span className="font-medium text-ink-primary">
                      {call.started_at ? formatDateTime(call.started_at, locale) : "—"}
                    </span>
                    <Pill tone="neutral">{humanise(call.direction)}</Pill>
                    {call.language ? (
                      <Pill tone="neutral">
                        {languageLabel(call.language, t as (key: string) => string)}
                      </Pill>
                    ) : null}
                  </span>
                  <span className="flex items-center gap-3 text-xs text-ink-secondary">
                    {call.outcome ? <Pill tone="accent">{call.outcome}</Pill> : null}
                    <span className="tabular">
                      {formatDuration(call.duration_seconds, locale)}
                    </span>
                    <Pill tone={call.state === "completed" ? "neutral" : "info"}>
                      {call.state}
                    </Pill>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </CardBody>
      </Card>

      <p className="text-[11px] text-ink-muted">{t("activity.testRunsNote")}</p>
      <span className="sr-only">{agent.name}</span>
    </div>
  );
}

/** Shared save wrapper: runs a patch, surfaces the API message, refreshes props. */
function useSave(agentId: string) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);

  const save = (patch: Record<string, unknown>, done?: () => void) => {
    startTransition(async () => {
      const result = await patchAgentAction(agentId, patch);
      if (!result.ok) {
        setNote({ ok: false, text: result.error ?? "Error" });
        return;
      }
      setNote({ ok: true, text: "studio.saved" });
      router.refresh();
      done?.();
    });
  };

  return { save, pending, note };
}

function SaveNote({
  note,
  t,
}: {
  note: { ok: boolean; text: string } | null;
  t: (key: "studio.saved") => string;
}) {
  if (!note) return null;
  const text = note.ok ? t("studio.saved") : note.text;
  return (
    <p
      className={`text-xs ${note.ok ? "text-ok" : "text-danger"}`}
      role="status"
    >
      {text}
    </p>
  );
}

// --------------------------------------------------------------------------------------
// Overview
// --------------------------------------------------------------------------------------

function OverviewTab({ agent, locale }: StudioProps) {
  const t = translator(locale);
  const { save, pending, note } = useSave(agent.id);

  const [name, setName] = useState(agent.name);
  const [description, setDescription] = useState(agent.description ?? "");
  const [facts, setFacts] = useState(agent.company_facts ?? "");
  const [model, setModel] = useState(agent.llm_model_key ?? "");
  const [language, setLanguage] = useState(agent.default_language);
  const [temperature, setTemperature] = useState(String(agent.temperature));
  const [maxTokens, setMaxTokens] = useState(String(agent.max_tokens));

  const hasModel = Boolean(agent.llm_model_key);
  const isPublished = agent.current_version_id !== null;

  const readiness: Array<{ label: string; ok: boolean }> = [
    { label: t("studio.needModel"), ok: hasModel },
    { label: t("studio.needPublish"), ok: isPublished },
  ];

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader
          title={t("studio.business")}
          subtitle={t("studio.purpose")}
        />
        <CardBody className="space-y-3">
          <Field label={t("agents.name")}>
            <input className={inputClass} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label={t("studio.purpose")}>
            <textarea
              className={inputClass}
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </Field>
          <Field label="Business facts">
            <textarea
              className={inputClass}
              rows={4}
              value={facts}
              onChange={(e) => setFacts(e.target.value)}
              placeholder="What the company sells, prices, coverage…"
            />
          </Field>
          <SaveNote note={note} t={t} />
          <button
            type="button"
            disabled={pending}
            onClick={() =>
              save({
                name: name.trim() || agent.name,
                description,
                company_facts: facts,
              })
            }
            className="rounded-md bg-accent px-4 py-2 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
          >
            {t("studio.save")}
          </button>
        </CardBody>
      </Card>

      <div className="space-y-6">
        <Card>
          <CardHeader title={t("studio.readiness")} />
          <CardBody className="space-y-3">
            <ul className="space-y-2">
              {readiness.map((item) => (
                <li key={item.label} className="flex items-center gap-2 text-sm">
                  <Pill tone={item.ok ? "ok" : "warn"}>
                    {item.ok ? "✓" : "…"}
                  </Pill>
                  <span className={item.ok ? "text-ink-secondary" : "text-ink-primary"}>
                    {item.label}
                  </span>
                </li>
              ))}
            </ul>
            <Link
              href="#playground"
              onClick={(e) => {
                e.preventDefault();
                document.querySelector<HTMLButtonElement>('[data-tab="playground"]')?.click();
              }}
              className="inline-block text-xs font-medium text-accent hover:underline"
            >
              {t("studio.testAgent")} →
            </Link>
          </CardBody>
        </Card>

        <Card>
          <CardHeader title={t("studio.model")} subtitle={t("playground.modelOverrideHint")} />
          <CardBody className="space-y-3">
            <div className="flex gap-2">
              <input
                className={inputClass}
                value={model}
                onChange={(e) => setModel(e.target.value)}
                placeholder="qwen3-1.7b-q4_k_m"
                spellCheck={false}
              />
              <button
                type="button"
                disabled={pending}
                onClick={() => save({ llm_model_key: model.trim() || null })}
                className="shrink-0 rounded-md border border-line-strong bg-surface-overlay px-3 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
              >
                {t("studio.save")}
              </button>
            </div>
            <Link
              href="/settings/models"
              className="inline-block text-xs font-medium text-accent hover:underline"
            >
              {t("playground.gotoModels")} →
            </Link>
            {/* Phase 3 §5: generation parameters without editing source. */}
            <div className="grid grid-cols-2 gap-2 border-t border-line-subtle pt-3">
              <Field label={t("studio.temperature")}>
                <input
                  type="number"
                  min={0}
                  max={2}
                  step={0.1}
                  className={inputClass}
                  value={temperature}
                  onChange={(e) => setTemperature(e.target.value)}
                />
              </Field>
              <Field label={t("studio.maxTokens")}>
                <input
                  type="number"
                  min={16}
                  max={4096}
                  step={16}
                  className={inputClass}
                  value={maxTokens}
                  onChange={(e) => setMaxTokens(e.target.value)}
                />
              </Field>
            </div>
            <button
              type="button"
              disabled={pending}
              onClick={() =>
                save({
                  temperature: Number(temperature),
                  max_tokens: Number(maxTokens),
                })
              }
              className="rounded-md border border-line-strong bg-surface-overlay px-3 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
            >
              {t("studio.save")}
            </button>
          </CardBody>
        </Card>

        <Card>
          <CardHeader title={t("studio.language")} />
          <CardBody className="space-y-3">
            <select
              className={inputClass}
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
            >
              <option value="de">Deutsch (de-DE)</option>
              <option value="sq">Shqip (sq-AL)</option>
              <option value="en">English (en-US)</option>
            </select>
            <SaveNote note={note} t={t} />
            <button
              type="button"
              disabled={pending}
              onClick={() => save({ default_language: language })}
              className="rounded-md border border-line-strong bg-surface-overlay px-4 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
            >
              {t("studio.save")}
            </button>
          </CardBody>
        </Card>
        <BusinessFactsCard agent={agent} locale={locale} />
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------------------
// Instructions (plain form + advanced JSON)
// --------------------------------------------------------------------------------------

function InstructionsTab({ agent, locale }: StudioProps) {
  const t = translator(locale);
  const { save, pending, note } = useSave(agent.id);
  const initial = (agent.instructions ?? {}) as Record<string, string>;

  const [values, setValues] = useState<Record<string, string>>(() => {
    const seeded: Record<string, string> = {};
    for (const f of INSTRUCTION_FIELDS) seeded[f.key] = String(initial[f.key] ?? "");
    return seeded;
  });
  const [advanced, setAdvanced] = useState(JSON.stringify(agent.instructions ?? {}, null, 2));
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [jsonError, setJsonError] = useState<string | null>(null);

  const savePlain = () => {
    const instructions: Record<string, string> = {};
    for (const [k, v] of Object.entries(values)) if (v.trim()) instructions[k] = v.trim();
    // Preserve keys the form does not know about (added via the advanced editor).
    for (const [k, v] of Object.entries(agent.instructions ?? {})) {
      if (!(k in instructions) && !values[k]) instructions[k] = String(v);
    }
    save({ instructions });
  };

  const saveAdvanced = () => {
    try {
      const parsed = JSON.parse(advanced) as Record<string, unknown>;
      setJsonError(null);
      save({ instructions: parsed });
    } catch {
      setJsonError(t("studio.fixJson"));
    }
  };

  return (
    <Card>
      <CardHeader
        title={t("studio.tabInstructions")}
        subtitle={t("studio.instructionsHint")}
        action={
          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
          >
            {t("studio.advanced")}
          </button>
        }
      />
      <CardBody className="space-y-4">
        {showAdvanced ? (
          <div className="space-y-2">
            <textarea
              className={`${inputClass} font-mono text-[11px]`}
              rows={14}
              value={advanced}
              onChange={(e) => setAdvanced(e.target.value)}
              spellCheck={false}
            />
            {jsonError ? <p className="text-xs text-danger">{jsonError}</p> : null}
            <SaveNote note={note} t={t} />
            <button
              type="button"
              disabled={pending}
              onClick={saveAdvanced}
              className="rounded-md bg-accent px-4 py-2 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
            >
              {t("studio.save")}
            </button>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            {INSTRUCTION_FIELDS.map((f) => (
              <Field key={f.key} label={f.label}>
                <input
                  className={inputClass}
                  value={values[f.key] ?? ""}
                  onChange={(e) =>
                    setValues((prev) => ({ ...prev, [f.key]: e.target.value }))
                  }
                />
              </Field>
            ))}
            <div className="md:col-span-2">
              <SaveNote note={note} t={t} />
              <button
                type="button"
                disabled={pending}
                onClick={savePlain}
                className="rounded-md bg-accent px-4 py-2 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
              >
                {t("studio.save")}
              </button>
            </div>
          </div>
        )}
      </CardBody>
    </Card>
  );
}

// --------------------------------------------------------------------------------------
// Script & playbook
// --------------------------------------------------------------------------------------

function PlaybookTab({ agent, locale }: StudioProps) {
  const t = translator(locale);
  const { save, pending, note } = useSave(agent.id);
  const playbook = (agent.playbook ?? {}) as Record<string, unknown>;

  const toText = (v: unknown): string =>
    Array.isArray(v)
      ? v.map((x) => String(x)).join("\n")
      : typeof v === "string"
        ? v
        : "";

  const [values, setValues] = useState<Record<string, string>>(() => {
    const seeded: Record<string, string> = {};
    for (const f of PLAYBOOK_FIELDS) seeded[f.key] = toText(playbook[f.key]);
    return seeded;
  });

  const savePlain = () => {
    const next: Record<string, string[]> = {};
    for (const [k, raw] of Object.entries(playbook)) {
      if (Array.isArray(raw)) next[k] = raw.map(String); // preserve unknown keys
    }
    for (const [k, text] of Object.entries(values)) {
      const lines = text
        .split("\n")
        .map((l) => l.trim())
        .filter(Boolean);
      if (lines.length > 0) next[k] = lines;
      else delete next[k];
    }
    save({ playbook: next });
  };

  const hasAny = Object.keys(playbook).length > 0;

  return (
    <Card>
      <CardHeader title={t("studio.tabPlaybook")} subtitle={t("studio.playbookHint")} />
      <CardBody className="space-y-4">
        {!hasAny ? (
          <p className="text-xs text-ink-muted">{t("studio.playbookEmpty")}</p>
        ) : null}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {PLAYBOOK_FIELDS.map((f) => (
            <Field key={f.key} label={f.label}>
              <textarea
                className={inputClass}
                rows={3}
                value={values[f.key] ?? ""}
                onChange={(e) =>
                  setValues((prev) => ({ ...prev, [f.key]: e.target.value }))
                }
                placeholder={"one step per line"}
              />
            </Field>
          ))}
        </div>
        <SaveNote note={note} t={t} />
        <button
          type="button"
          disabled={pending}
          onClick={savePlain}
          className="rounded-md bg-accent px-4 py-2 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
        >
          {t("studio.save")}
        </button>
      </CardBody>
    </Card>
  );
}

// --------------------------------------------------------------------------------------
// Rules & restrictions
// --------------------------------------------------------------------------------------

function RulesTab({ agent, locale }: StudioProps) {
  const t = translator(locale);
  const { save, pending, note } = useSave(agent.id);
  const rules = (agent.agent_rules ?? {}) as Record<string, unknown>;

  const toText = (v: unknown): string =>
    Array.isArray(v) ? v.map((x) => String(x)).join("\n") : typeof v === "string" ? v : "";

  const [required, setRequired] = useState(toText(rules.required_behaviors));
  const [forbidden, setForbidden] = useState(toText(rules.forbidden_actions));

  const saveRules = () => {
    const next: Record<string, string[]> = {};
    for (const [k, v] of Object.entries(rules)) {
      if (k !== "required_behaviors" && k !== "forbidden_actions" && Array.isArray(v)) {
        next[k] = v.map(String);
      }
    }
    const req = required.split("\n").map((l) => l.trim()).filter(Boolean);
    const forb = forbidden.split("\n").map((l) => l.trim()).filter(Boolean);
    if (req.length) next.required_behaviors = req;
    if (forb.length) next.forbidden_actions = forb;
    save({ agent_rules: next });
  };

  return (
    <Card>
      <CardHeader title={t("studio.tabRules")} subtitle={t("studio.rulesNote")} />
      <CardBody className="space-y-4">
        <Field label={t("studio.rulesRequired")}>
          <textarea
            className={inputClass}
            rows={5}
            value={required}
            onChange={(e) => setRequired(e.target.value)}
            placeholder={"one behaviour per line"}
          />
        </Field>
        <Field label={t("studio.rulesForbidden")}>
          <textarea
            className={inputClass}
            rows={5}
            value={forbidden}
            onChange={(e) => setForbidden(e.target.value)}
            placeholder={"one forbidden action per line"}
          />
        </Field>
        <SaveNote note={note} t={t} />
        <button
          type="button"
          disabled={pending}
          onClick={saveRules}
          className="rounded-md bg-accent px-4 py-2 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
        >
          {t("studio.save")}
        </button>
      </CardBody>
    </Card>
  );
}

// --------------------------------------------------------------------------------------
// Effective prompt preview
// --------------------------------------------------------------------------------------

function PromptTab({ draftPrompt, publishedPrompt, locale }: StudioProps) {
  const t = translator(locale);
  const [source, setSource] = useState<"draft" | "published">("draft");

  const shown = source === "draft" ? draftPrompt : publishedPrompt;

  return (
    <Card>
      <CardHeader
        title={t("studio.tabPrompt")}
        action={
          <div className="flex gap-1">
            <button
              type="button"
              onClick={() => setSource("draft")}
              className={`rounded-md px-3 py-1.5 text-xs font-medium ${
                source === "draft"
                  ? "bg-accent text-white"
                  : "border border-line-strong bg-surface-overlay text-ink-secondary"
              }`}
            >
              {t("studio.promptDraft")}
            </button>
            <button
              type="button"
              onClick={() => setSource("published")}
              disabled={!publishedPrompt}
              title={publishedPrompt ? undefined : t("studio.promptNoPublished")}
              className={`rounded-md px-3 py-1.5 text-xs font-medium disabled:opacity-40 ${
                source === "published"
                  ? "bg-accent text-white"
                  : "border border-line-strong bg-surface-overlay text-ink-secondary"
              }`}
            >
              {t("studio.promptPublished")}
            </button>
          </div>
        }
      />
      <CardBody className="space-y-3">
        {!shown ? (
          <p className="text-xs text-ink-muted">{t("studio.promptNoPublished")}</p>
        ) : (
          <>
            <div className="flex flex-wrap gap-3 text-[11px] text-ink-muted">
              <span>
                {t("studio.promptHash")}:{" "}
                <span className="font-mono">{shown.prompt_hash.slice(0, 12)}</span>
              </span>
              {shown.config_version != null ? (
                <span>
                  {t("studio.promptVersion")}: v{shown.config_version}
                </span>
              ) : null}
              <span>
                {shown.approved_examples} {t("studio.promptExamples")}
              </span>
              <span>≈ {shown.estimated_tokens} tokens</span>
            </div>
            <pre className="max-h-[32rem] overflow-auto rounded-lg border border-line-subtle bg-surface-overlay p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-ink-secondary">
              {shown.system_prompt}
            </pre>
            {shown.diagnostics ? (
              <PromptDiagnosticsPanel diagnostics={shown.diagnostics} locale={locale} />
            ) : null}
          </>
        )}
      </CardBody>
    </Card>
  );
}

// --------------------------------------------------------------------------------------
// Prompt diagnostics (Phase 3 §4) — advanced, collapsed by default
// --------------------------------------------------------------------------------------

function PromptDiagnosticsPanel({
  diagnostics,
  locale,
}: {
  diagnostics: NonNullable<import("@/lib/types").PromptPreview["diagnostics"]>;
  locale: Locale;
}) {
  const t = translator(locale);
  const [open, setOpen] = useState(false);

  return (
    <div className="rounded-lg border border-line-subtle bg-surface-overlay p-3">
      <button
        type="button"
        className="flex w-full items-center justify-between text-left text-xs font-medium text-ink-secondary"
        onClick={() => setOpen((v) => !v)}
      >
        <span>{t("studio.promptDiagnostics")}</span>
        <span aria-hidden>{open ? "−" : "+"}</span>
      </button>
      {open ? (
        <div className="mt-2 space-y-2 text-[11px] text-ink-secondary">
          <div className="flex flex-wrap gap-3">
            <span>
              {t("studio.diagMode")}: {diagnostics.mode}
            </span>
            <span>
              {t("studio.diagPromptTokens")}: ≈{diagnostics.estimated_prompt_tokens}
            </span>
            <span>
              {t("studio.diagToolSchemas")}: {diagnostics.tool_count} ≈
              {diagnostics.tool_schema_tokens}
            </span>
            <span>
              {t("studio.diagHistory")}: ≈{diagnostics.history_tokens}
            </span>
            {diagnostics.context_budget_tokens != null ? (
              <span>
                {t("studio.diagBudget")}: {diagnostics.context_budget_tokens}
              </span>
            ) : null}
          </div>
          <table className="w-full font-mono">
            <tbody>
              {diagnostics.sections.map((section) => (
                <tr key={section.label} className="border-t border-line-subtle">
                  <td className="py-0.5 pr-4">{section.label}</td>
                  <td className="py-0.5 text-right">≈{section.tokens}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="text-ink-muted">{t("studio.diagHint")}</p>
        </div>
      ) : null}
    </div>
  );
}

// --------------------------------------------------------------------------------------
// Versions: list, compare (hash), restore, publish
// --------------------------------------------------------------------------------------

/** Fields an owner actually edits — compared between the live draft and a
 * stored version. Bookkeeping columns (ids, timestamps) are noise, not diffs. */
const COMPARE_KEYS = [
  "greeting",
  "ending",
  "system_prompt",
  "company_facts",
  "business_facts",
  "instructions",
  "playbook",
  "agent_rules",
  "default_language",
  "supported_languages",
  "address_form",
  "albanian_variant",
  "response_style",
  "temperature",
  "max_tokens",
  "llm_model_key",
  "custom_vocabulary",
  "disclosure_required",
  "disclosure_text",
] as const;

function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

function diffDraftAgainst(
  agent: AgentDetail,
  config: Record<string, unknown>,
): Array<{ key: string; draft: string; saved: string }> {
  const draft = agent as unknown as Record<string, unknown>;
  return COMPARE_KEYS.map((key) => ({
    key,
    draft: displayValue(draft[key]),
    saved: displayValue(config[key]),
  })).filter((row) => row.draft !== row.saved);
}

function VersionsTab({
  agent,
  versions,
  draftPrompt,
  publishedPrompt,
  locale,
}: StudioProps) {
  const t = translator(locale);
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [compare, setCompare] = useState<{
    versionNumber: number;
    rows: Array<{ key: string; draft: string; saved: string }>;
  } | null>(null);
  const [compareNote, setCompareNote] = useState<string | null>(null);

  const loadCompare = (versionId: string, versionNumber: number) => {
    setCompareNote(null);
    startTransition(async () => {
      const result = await getAgentVersionAction(agent.id, versionId);
      if (!result.ok || !result.config) {
        setCompare(null);
        setCompareNote(result.error ?? "Error");
        return;
      }
      setCompare({
        versionNumber,
        rows: diffDraftAgainst(agent, result.config),
      });
    });
  };

  const restore = (versionId: string) => {
    startTransition(async () => {
      const result = await rollbackAgentAction(agent.id, versionId);
      if (!result.ok) setNote({ ok: false, text: result.error ?? "Error" });
      else {
        setNote({ ok: true, text: t("studio.saved") });
        router.refresh();
      }
    });
  };

  const sorted = [...versions].sort((a, b) => b.version_number - a.version_number);
  const draftHash = draftPrompt?.prompt_hash ?? null;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title={t("studio.tabVersions")} subtitle={t("agents.publishHint")} />
          <CardBody>
            <PublishForm agentId={agent.id} locale={locale} />
          </CardBody>
        </Card>

        <Card>
          <CardHeader title={t("agents.delete")} />
          <CardBody>
            <DeleteForm agentId={agent.id} locale={locale} />
          </CardBody>
        </Card>
      </div>

      {draftHash && publishedPrompt ? (
        <Card>
          <CardHeader title="Draft vs published" />
          <CardBody className="text-xs text-ink-secondary">
            <div className="flex flex-wrap gap-6">
              <div>
                <div className="text-ink-muted">{t("studio.promptDraft")}</div>
                <div className="font-mono">{draftHash.slice(0, 12)}</div>
              </div>
              <div>
                <div className="text-ink-muted">{t("studio.promptPublished")}</div>
                <div className="font-mono">{publishedPrompt.prompt_hash.slice(0, 12)}</div>
              </div>
              <div>
                <div className="text-ink-muted">Status</div>
                <div>
                  {draftHash === publishedPrompt.prompt_hash ? (
                    <Pill tone="ok">identical</Pill>
                  ) : (
                    <Pill tone="warn">draft differs</Pill>
                  )}
                </div>
              </div>
            </div>
          </CardBody>
        </Card>
      ) : null}

      {note ? (
        <p className={`text-xs ${note.ok ? "text-ok" : "text-danger"}`} role="status">
          {note.text}
        </p>
      ) : null}
      {compareNote ? (
        <p className="text-xs text-danger" role="status">
          {compareNote}
        </p>
      ) : null}

      {compare ? (
        <Card>
          <CardHeader
            title={`${t("studio.compare")} · v${compare.versionNumber}`}
            subtitle={
              compare.rows.length === 0 ? t("studio.compareNoChanges") : undefined
            }
            action={
              <button
                type="button"
                onClick={() => setCompare(null)}
                className="rounded-md border border-line-strong px-2.5 py-1 text-[11px] font-medium text-ink-secondary hover:bg-surface-hover"
              >
                {t("studio.compareClose")}
              </button>
            }
          />
          <CardBody>
            {compare.rows.length === 0 ? null : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs uppercase text-ink-muted">
                    <th className="py-1">{t("studio.compareField")}</th>
                    <th className="py-1">{t("studio.compareDraft")}</th>
                    <th className="py-1">v{compare.versionNumber}</th>
                  </tr>
                </thead>
                <tbody>
                  {compare.rows.map((row) => (
                    <tr key={row.key} className="border-t border-line align-top">
                      <td className="py-1.5 font-mono text-xs text-ink-primary">{row.key}</td>
                      <td className="py-1.5 whitespace-pre-wrap text-ink-primary">{row.draft}</td>
                      <td className="py-1.5 whitespace-pre-wrap text-ink-secondary">{row.saved}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </CardBody>
        </Card>
      ) : null}

      <Card>
        <CardBody className="px-0 py-0">
          <DataTable<AgentVersionPublic>
            getKey={(row) => row.id}
            rows={sorted}
            empty={<EmptyState title={t("agents.noVersions")} hint={t("agents.publishHint")} />}
            columns={[
              {
                key: "version",
                header: t("agents.version"),
                cell: (row) => (
                  <span className="tabular font-medium text-ink-primary">
                    v{row.version_number}
                  </span>
                ),
              },
              {
                key: "label",
                header: t("agents.label"),
                cell: (row) => (row.label ? <Pill tone="accent">{row.label}</Pill> : null),
              },
              {
                key: "live",
                header: t("label.status"),
                cell: (row) =>
                  row.is_published ? <Pill tone="ok">live</Pill> : <Pill tone="neutral">superseded</Pill>,
              },
              {
                key: "hash",
                header: t("agents.promptHash"),
                cell: (row) => (
                  <span className="font-mono text-[11px] text-ink-muted" title={row.prompt_hash}>
                    {row.prompt_hash.slice(0, 10)}
                    {draftHash && row.prompt_hash === draftHash ? (
                      <span className="ml-1 text-accent">= draft</span>
                    ) : null}
                  </span>
                ),
              },
              {
                key: "created",
                header: t("label.created"),
                align: "right",
                cell: (row) => (
                  <span className="text-xs">{formatDateTime(row.created_at, locale)}</span>
                ),
              },
              {
                key: "actions",
                header: "",
                align: "right",
                cell: (row) => (
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      disabled={pending}
                      onClick={() => loadCompare(row.id, row.version_number)}
                      className="rounded-md border border-line-strong bg-surface-overlay px-2.5 py-1 text-[11px] font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
                    >
                      {t("studio.compare")}
                    </button>
                    {row.is_published ? null : (
                      <button
                        type="button"
                        disabled={pending}
                        onClick={() => restore(row.id)}
                        className="rounded-md border border-line-strong bg-surface-overlay px-2.5 py-1 text-[11px] font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
                      >
                        Restore
                      </button>
                    )}
                  </div>
                ),
              },
            ]}
          />
        </CardBody>
      </Card>
    </div>
  );
}
