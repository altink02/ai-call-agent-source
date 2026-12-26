/**
 * TypeScript mirrors of the API's OpenAPI schemas.
 *
 * These are hand-written rather than generated. That is a deliberate trade-off: a generator
 * (`openapi-typescript`) would be more accurate but adds a build-time dependency and a codegen
 * step that silently goes stale. Instead, every type below was copied from
 * `GET /openapi.json` of the running API, and `npm run check:api-types` verifies that each
 * declared field still exists with the same nullability. When the API changes, that check fails
 * rather than the dashboard quietly rendering `undefined`.
 *
 * Nullability matters here and is not cosmetic: this API is explicit that "no data" is `null`,
 * never `0`. The dashboard must preserve that distinction (see `docs/KNOWN_ISSUES.md` §4), so
 * fields the API marks `anyOf: [T, null]` are typed `T | null` and never defaulted to a number.
 */

// ---------------------------------------------------------------------------------------------
// Envelopes
// ---------------------------------------------------------------------------------------------

/** Every list endpoint returns this shape. */
export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

/** Standard error body returned by the API's exception handlers. */
export interface ApiErrorBody {
  code?: string;
  message?: string;
  detail?: unknown;
}

// ---------------------------------------------------------------------------------------------
// Auth and identity
// ---------------------------------------------------------------------------------------------

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  tenant_id: string | null;
  role: string | null;
  requires_tenant_selection: boolean;
}

export interface SetupStatusResponse {
  needs_setup: boolean;
  has_users: boolean;
  has_tenants: boolean;
  has_admin: boolean;
  hardware_profile: string;
  hardware_summary: string;
  warnings: string[];
  next_step: string;
}

export interface UserPublic {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  is_superadmin: boolean;
  locale: string;
  timezone: string;
  totp_enabled: boolean;
  last_login_at: string | null;
}

export interface MembershipPublic {
  id: string;
  tenant_id: string;
  role: string;
  is_default: boolean;
}

export interface MeResponse {
  user: UserPublic;
  memberships: MembershipPublic[];
  active_tenant_id: string | null;
  role: string | null;
  permissions: string[];
}

export interface TenantPublic {
  id: string;
  name: string;
  slug: string;
  status: string;
  country_code: string;
  timezone: string;
  default_locale: string;
  recording_enabled: boolean;
  disclosure_required: boolean;
  max_agents: number;
  max_concurrent_calls: number;
  monthly_minutes_quota: number;
  created_at: string;
}

// ---------------------------------------------------------------------------------------------
// System, health, hardware
// ---------------------------------------------------------------------------------------------

export interface HealthComponent {
  name: string;
  ok: boolean;
  detail: string;
  latency_ms: number | null;
}

export interface HealthResponse {
  status: string;
  version: string;
  environment: string;
  profile: string;
  components: HealthComponent[];
  degraded_reasons: string[];
}

export interface HardwareResponse {
  os_name: string;
  os_version: string;
  arch: string;
  cpu_name: string;
  /** Physical cores. Equal to `cpu_threads` only when the probe could not distinguish them. */
  cpu_cores: number;
  cpu_threads: number;
  /** False means `cpu_cores` is a fallback value, not a measurement. Surfaced in the UI. */
  cpu_cores_exact: boolean;
  ram_total_gb: number;
  ram_available_gb: number;
  disk_free_gb: number;
  disk_total_gb: number;
  profile: string;
  warnings: string[];
  recommended_concurrent_calls: number;
  gpus: Record<string, unknown>[];
  summary: string;
  degraded_reasons: string[];
}

export interface ChannelReadiness {
  ready: boolean;
  detail: string;
}

export interface CapabilitiesResponse {
  profile: string;
  degraded: boolean;
  degraded_reasons: string[];
  features: Record<string, boolean>;
  providers: Record<string, string[]>;
  external_ai_configured: boolean;
  livekit_enabled: boolean;
  sip_enabled: boolean;
  local_models_installed: string[];
  channels: Record<string, ChannelReadiness>;
}

export interface ReportsOverview {
  range: { from: string; to: string; agent_id: string | null; is_default: boolean };
  conversations: {
    total: number;
    inbound: number;
    outbound: number;
    answered: number;
    answer_rate: number | null;
    average_duration_seconds: number | null;
    successful: number;
    failures: number;
    transfers: number;
  };
  outcomes: Record<string, number>;
  languages: Record<string, number>;
  appointments: { total: number; by_status: Record<string, number> };
  tickets: { total: number; by_status: Record<string, number> };
  callbacks: { total: number; by_status: Record<string, number> };
  tools: {
    total: number;
    success: number;
    failure: number;
    success_rate: number | null;
    average_duration_ms: number | null;
    by_name: Record<string, { count: number; success: number; failure: number }>;
  };
  business_actions: { total: number; by_resource: Record<string, number> };
  agents: Array<{
    agent_id: string;
    name: string;
    calls: number;
    successful: number;
    success_rate: number | null;
    average_duration_seconds: number | null;
  }>;
  simulations: {
    total: number;
    passed: number;
    failed: number;
    by_status: Record<string, number>;
    note: string;
  };
}

export interface DashboardSummary {
  calls_today: number;
  calls_yesterday: number;
  inbound_today: number;
  outbound_today: number;
  answer_rate: number | null;
  average_duration_seconds: number | null;
  successful_outcomes: number;
  conversions: number;
  transfers: number;
  failures: number;
  average_latency_ms: number | null;
  external_cost_cents: number;
  local_compute_seconds: number;
  language_distribution: Record<string, number>;
  outcome_distribution: Record<string, number>;
  live_calls: number;
  active_agents: number;
  /** False means the numbers above are empty because no calls exist, not because they are zero. */
  data_available: boolean;
}

export interface LatencyPercentiles {
  stage: string;
  samples: number;
  p50: number;
  p90: number;
  p95: number;
  p99: number;
  mean: number;
  max: number;
}

export interface LatencyReport {
  call_id: string | null;
  window_hours: number;
  samples: number;
  stages: LatencyPercentiles[];
  end_to_end: LatencyPercentiles | null;
  notes: string[];
}

export interface AuditLogPublic {
  id: string;
  action: string;
  resource_type: string;
  resource_id: string | null;
  actor_email: string | null;
  actor_type: string;
  description: string;
  ip_address: string | null;
  request_id: string | null;
  success: boolean;
  created_at: string;
}

// ---------------------------------------------------------------------------------------------
// Agents
// ---------------------------------------------------------------------------------------------

export interface AgentPublic {
  id: string;
  tenant_id: string;
  name: string;
  description: string;
  template: string;
  status: string;
  direction: string;
  default_language: string;
  supported_languages: string[];
  voice_id: string | null;
  llm_model_key: string | null;
  stt_model_key: string | null;
  tts_model_key: string | null;
  greeting: string;
  disclosure_required: boolean;
  recording_mode: string;
  max_call_seconds: number;
  timezone: string;
  current_version_id: string | null;
  published_at: string | null;
  last_tested_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface BusinessService {
  name: string;
  price?: string | null;
  currency?: string;
  /** "exact" = the price IS the price; "from" = starting-from ("ab …"). */
  price_qualifier?: string;
  /** Optional unit exactly as the owner phrases it ("pro Person"). */
  unit?: string;
  notes?: string;
  /** Alternative names in any language — bound by FactGuard to this service. */
  aliases?: string[];
  /** Typical duration in minutes — default booking duration for this service. */
  duration_minutes?: number | null;
  /** Active status: inactive services are never quoted and never bookable. */
  active?: boolean;
  /** Booking eligibility: false lets the owner keep a service for reference only. */
  bookable?: boolean;
}

/** One owner-approved discount rule (verbatim, never computed). */
export interface BusinessDiscount {
  description: string;
  conditions?: string;
  /** V2.2 A3: owner-authored per-language renderings (verbatim — the app
   * never invents or machine-translates them). Empty falls back to the base. */
  description_de?: string;
  conditions_de?: string;
  description_en?: string;
  conditions_en?: string;
  description_sq?: string;
  conditions_sq?: string;
}

export interface BusinessException {
  date: string;
  label?: string;
  closed?: boolean;
  hours?: string;
}

/** Phase 3.1 structured facts — exact values, arbitrary businesses. */
export interface BusinessFacts {
  services?: BusinessService[];
  opening_hours?: Record<string, string>;
  exceptions?: BusinessException[];
  discounts?: BusinessDiscount[];
}

/** A support ticket exactly as stored (Phase 3.1 correctness — the row the assistant announced). */
/**
 * An appointment booked through the agent's authorised booking tool.
 * Status values arrive from the API enum and are shown as sent (see
 * dictionaries.ts note on enum values).
 */
export interface AppointmentPublic {
  id: string;
  contact_id?: string | null;
  call_id?: string | null;
  location?: string | null;
  service?: string | null;
  status: string;
  start_at: string;
  end_at: string;
  duration_minutes: number;
  notes: string;
  created_at: string;
}

export interface SupportTicketPublic {
  id: string;
  contact_id?: string | null;
  call_id?: string | null;
  reference: string;
  subject: string;
  status: string;
  priority: string;
  category?: string | null;
  created_at: string;
}

/** A callback REQUEST (status pending until a human acts) — never a placed call. */
export interface CallbackPublic {
  id: string;
  contact_id?: string | null;
  call_id?: string | null;
  reference?: string | null;
  phone: string;
  status: string;
  scheduled_at?: string | null;
  reason?: string | null;
  preferred_language?: string | null;
  attempts: number;
  created_at: string;
}

export interface AgentDetail extends AgentPublic {
  language_priority: string[];
  language_switch_enabled: boolean;
  albanian_variant: string;
  address_form: string;
  embedding_model_key: string | null;
  fallback_provider_order: string[];
  system_prompt: string;
  company_facts: string;
  business_facts?: BusinessFacts | null;
  ending: string;
  temperature: number;
  max_tokens: number;
  speaking_speed: number;
  response_style: string;
  sentiment_behavior: string;
  interruption_sensitivity: number;
  backchannels_enabled: boolean;
  adaptive_verbosity: boolean;
  silence_timeout_seconds: number;
  max_retries: number;
  disclosure_text: string;
  recording_notice_text: string;
  transfer_rules: Record<string, unknown>;
  voicemail_rules: Record<string, unknown>;
  business_hours: Record<string, unknown>;
  post_call_workflow: Record<string, unknown>;
  summary_template: string;
  webhook_ids: string[];
  custom_vocabulary: string[];
  pronunciation_lexicon: Record<string, string>;
  /** Phase 2 structured configuration (draft). */
  playbook: Record<string, unknown>;
  instructions: Record<string, unknown>;
  agent_rules: Record<string, unknown>;
}

export interface TemplateInfo {
  key: string;
  name: string;
  description: string;
  direction: string;
  default_language: string;
  /** Tool names the template suggests binding. Populated by the API, not the dashboard. */
  suggested_tools: string[];
  greeting_de: string;
  greeting_sq: string;
  greeting_en: string;
  /** Only the German prompt is exposed. The API keeps the other locales internal. */
  system_prompt_de: string;
}

/**
 * A published, immutable snapshot of an agent's configuration.
 *
 * `is_published` distinguishes the version calls currently run from the ones it superseded. The
 * `prompt_hash` is what makes it possible to prove that what is live is what was reviewed.
 */
/** One version INCLUDING its stored configuration — the draft-vs-published diff data. */
export interface AgentVersionDetail extends AgentVersionPublic {
  config: Record<string, unknown>;
}

export interface AgentVersionPublic {
  id: string;
  agent_id: string;
  version_number: number;
  label: string;
  changelog: string;
  prompt_hash: string;
  is_published: boolean;
  published_at: string | null;
  created_at: string;
}

// ---------------------------------------------------------------------------------------------
// Calls
// ---------------------------------------------------------------------------------------------

export interface CallPublic {
  id: string;
  tenant_id: string;
  agent_id: string | null;
  contact_id: string | null;
  campaign_id: string | null;
  direction: string;
  state: string;
  from_number: string | null;
  to_number: string | null;
  started_at: string | null;
  answered_at: string | null;
  ended_at: string | null;
  duration_seconds: number;
  talk_time_seconds: number;
  language: string | null;
  languages_detected: string[];
  outcome: string | null;
  disposition: string | null;
  intent: string | null;
  success: boolean | null;
  sentiment: string | null;
  sentiment_score: number | null;
  quality_score: number | null;
  transfer_count: number;
  interruption_count: number;
  disclosure_played: boolean;
  recording_notice_played: boolean;
  consent_recorded: boolean;
  pii_redacted: boolean;
  llm_model: string | null;
  stt_model: string | null;
  tts_model: string | null;
  llm_tokens: number;
  external_cost_cents: number;
  local_compute_seconds: number;
  created_at: string;
}

export interface CallEventPublic {
  id: string;
  call_id: string;
  event_type: string;
  actor: string | null;
  payload: Record<string, unknown>;
  latency_ms: number | null;
  created_at: string;
}

export interface TranscriptTurn {
  id: string;
  role: string;
  text: string;
  language: string | null;
  started_at: string | null;
  latency_ms: number | null;
  confidence: number | null;
}

export interface TranscriptPublic {
  call_id: string;
  turns: TranscriptTurn[];
  redacted: boolean;
  notes: string[];
}

// ---------------------------------------------------------------------------------------------
// Knowledge
// ---------------------------------------------------------------------------------------------

export interface KnowledgeBasePublic {
  id: string;
  name: string;
  description: string;
  language: string;
  embedding_model_key: string;
  chunk_size: number;
  chunk_overlap: number;
  retrieval_mode: string;
  top_k: number;
  rerank_enabled: boolean;
  enabled: boolean;
  created_at: string;
}

export interface KnowledgeSourcePublic {
  id: string;
  knowledge_base_id: string;
  name: string;
  source_type: string;
  status: string;
  chunk_count: number;
  size_bytes: number | null;
  error: string | null;
  created_at: string;
}

// ---------------------------------------------------------------------------------------------
// Contacts
// ---------------------------------------------------------------------------------------------

export interface WaCallPermissionSnapshot {
  status: "pending" | "granted" | "rejected" | "revoked";
  permanent: boolean;
  expires_at: string | null;
  valid: boolean;
  unanswered_count: number;
}

export interface ContactPublic {
  id: string;
  first_name: string;
  last_name: string;
  company: string | null;
  phone: string;
  phone_alt: string | null;
  email: string | null;
  language: string;
  timezone: string | null;
  is_vip: boolean;
  is_blocked: boolean;
  source: string | null;
  external_id: string | null;
  notes: string;
  last_contacted_at: string | null;
  call_count: number;
  created_at: string;
  /** WhatsApp call-permission snapshot (null = no record). */
  wa_call_permission: WaCallPermissionSnapshot | null;
}

export interface DncPublic {
  id: string;
  phone: string;
  reason: string;
  source: string | null;
  created_at: string;
}

// ---------------------------------------------------------------------------------------------
// Providers, models, licence
// ---------------------------------------------------------------------------------------------

export interface ProviderConfigPublic {
  id: string;
  provider_type: string;
  kind: string;
  display_name: string;
  base_url: string | null;
  default_model: string | null;
  enabled: boolean;
  priority: number;
  is_fallback: boolean;
  fallback_order: number;
  timeout_s: number;
  max_concurrency: number;
  is_local: boolean;
  has_credential: boolean;
  credential_hint: string;
  last_health_state: string;
  last_health_detail: string | null;
  last_health_at: string | null;
  last_latency_ms: number | null;
  /** Phase 2: the last *genuine* generation — health alone is not proof. */
  last_inference_at: string | null;
  last_inference: Record<string, unknown>;
  /** Phase 3: non-credential settings such as context_length (budgeting). */
  extra: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/** Phase 2 — an owner-approved example or a playground correction (draft until approved). */
export interface ExamplePublic {
  id: string;
  agent_id: string;
  customer_says: string;
  assistant_should_say: string;
  action_hint: string;
  why: string;
  language: string;
  scenario: string;
  status: "draft" | "approved" | "disabled";
  origin: "manual" | "correction";
  source_message: string;
  source_reply: string;
  created_at: string;
  updated_at: string;
}

/** Phase 2 — the assembled system prompt with its provenance. */
/** Phase 3 §4 — advanced prompt diagnostics (token costs, tool schemas). */
export interface PromptDiagnostics {
  mode: "compact" | "full";
  estimated_prompt_tokens: number;
  sections: Array<{ label: string; tokens: number }>;
  tool_schema_tokens: number;
  tool_count: number;
  history_tokens: number;
  context_budget_tokens: number | null;
  tool_top_k?: number;
  max_tokens_reply: number;
}

export interface PromptPreview {
  system_prompt: string;
  prompt_hash: string;
  estimated_tokens: string;
  source: "draft" | "published";
  config_version: number | null;
  approved_examples: number;
  diagnostics?: PromptDiagnostics;
}

/** Phase 2 — one turn of the playground/console. */
export interface TestTurn {
  session_id: string;
  reply: string;
  language: string;
  tool_calls: Array<{
    name: string;
    arguments: Record<string, unknown>;
    ok: boolean;
    error: string | null;
    duration_ms: number;
  }>;
  retrieved: number;
  latency: Record<string, number>;
  provider: string;
  model: string | null;
  simulated: boolean;
  blocked_reason: string | null;
  tokens: number;
  config_source: "draft" | "published";
  config_version: number | null;
}

export interface ModelWithFit {
  id: string;
  model_key: string;
  display_name: string;
  kind: string;
  provider_type: string | null;
  languages: string[];
  size_mb: number | null;
  min_ram_gb: number;
  min_vram_gb: number;
  context_length: number | null;
  code_license: string;
  weights_license: string | null;
  commercial_allowed: boolean;
  license_risk: string;
  attribution_required: boolean;
  license_notes: string | null;
  is_installed: boolean;
  is_default: boolean;
  enabled: boolean;
  benchmark_latency_ms: number | null;
  fits_hardware: boolean;
  fit_reason: string;
  blocked_commercially: boolean;
  blocked_reason: string | null;
}

export interface LicenseAuditResponse {
  commercial_mode: boolean;
  development_mode: boolean;
  rejected: string[];
  high_risk: string[];
  attribution_required: string[];
  known_models: number;
  warnings: string[];
}

export interface VoicePublic {
  id: string;
  name: string;
  provider_type: string;
  language: string;
  gender: string | null;
  is_cloned: boolean;
  consent_recorded: boolean;
  is_default: boolean;
  enabled: boolean;
  created_at: string;
}

// ---------------------------------------------------------------------------------------------
// Tools
// ---------------------------------------------------------------------------------------------

export interface ToolRow {
  name: string;
  description: string;
  category: string;
  side_effect: string;
  implementation: string;
  callable: boolean;
  requires_confirmation: boolean;
  required_permission: string;
  arguments_schema: Record<string, unknown>;
  timeout_s: number;
  implemented: boolean;
}

export interface ToolRegistryStats {
  total: number;
  implemented: number;
  declared: number;
  callable: number;
  by_side_effect?: Record<string, number>;
  by_category?: Record<string, number>;
  [key: string]: unknown;
}

export interface ToolCatalogue {
  tools: ToolRow[];
  count: number;
  stats: ToolRegistryStats;
  /** The API's own plain-language statement of how many tools really work. Rendered verbatim. */
  note: string;
}

// ---------------------------------------------------------------------------------------------
// Settings: business/privacy + Channels -> WhatsApp (V2 §11)
// ---------------------------------------------------------------------------------------------

/** GET/PATCH /api/v1/settings/business — tenant business, timezone and privacy switches. */
export interface BusinessSettings {
  tenant_id: string;
  name: string;
  timezone: string;
  default_locale: string;
  recording_enabled: boolean;
  recording_retention_days: number;
  transcript_retention_days: number;
  disclosure_required: boolean;
  pii_redaction_enabled: boolean;
  /** Availability config: mon..sun -> {open, close} "HH:MM"; holidays = ISO dates. */
  business_hours: Record<string, { open: string; close: string } | null>;
  holidays: string[];
}

/** Secret fields are write-only projections — never the value itself. */
export interface SecretMask {
  set: boolean;
  masked: string | null;
}

/** GET/PUT /api/v1/settings/channels/whatsapp — masked channel configuration. */
export interface WhatsAppChannelView {
  configured: boolean;
  source: "database" | "environment" | "none";
  readiness_ok: boolean;
  readiness_detail: string;
  phone_number_id: string;
  display_phone_number: string;
  mapping_state: "mapped" | "missing_display_phone" | "missing_phone_number_id";
  mapping_hint: string;
  graph_version: string;
  business_country: string;
  meta_app_id: string;
  callback_url: string;
  inbound_enabled: boolean;
  assigned_agent_id: string | null;
  default_language: string;
  features: Record<string, boolean>;
  token: SecretMask;
  app_secret: SecretMask;
  verify_token: SecretMask;
  last_test_ok: boolean | null;
  last_test_detail: string | null;
  webhook_state: "not_registered" | "awaiting_verification" | "verified" | "failed";
  webhook_detail: string;
  live_test_state: "not_run";
}

/** POST /api/v1/settings/channels/whatsapp/test — non-mutating read-only check. */
export interface WhatsAppTestResult {
  ok: boolean;
  detail: string;
  checked_at: string;
  operation: string;
}

/** POST /api/v1/settings/channels/whatsapp/webhook — explicit registration. */
export interface WhatsAppWebhookResult {
  ok: boolean;
  state: "awaiting_verification" | "verified" | "failed";
  detail: string;
}

// ---------------------------------------------------------------------------------------------
// Result envelope used by the API client
// ---------------------------------------------------------------------------------------------

/**
 * The API client never throws for an expected failure. Pages render `ok: false` as an explicit
 * error panel instead of a crash, because a dashboard that shows a blank screen when the API is
 * down is worse than one that says so.
 */
export type ApiResult<T> =
  | { ok: true; data: T; status: number }
  | { ok: false; status: number; code: string; message: string };
