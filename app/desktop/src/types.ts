export interface Backend {
  port: number | null;
  token: string;
  status: "starting" | "ready" | "error" | "stopping";
  error: string | null;
}

export interface Health {
  ok: boolean; data_mode: string; allow_mock: boolean; language: string; data_dir: string;
  version?: string; started_at?: number; db_path?: string; docs_dir?: string | null;
}
export interface Course { id: number; name: string; created_at: string; lessons: number; materials: number; last_lesson?: string | null; last_notes?: string | null }
export interface ActivityEvent { ts: number; kind: string; title: string; detail: string; course: string; session_id: string | null; course_id: number | null }

/** Log screen: every model call (succeeded or failed) and every task still to do. A task that has not started has no model yet. */
export type LogStatus = "all" | "ok" | "failed" | "todo";
export type LogRange = "1h" | "24h" | "7d" | "all";
export interface LogCall {
  id: string; type: "call"; ts: number; status: "ok" | "failed"; provider: string; provider_label: string; model: string; key: string; model_label: string;
  stage: string; agent: string | null; agent_label: string | null; task_id: number | null; session_id: string | null; session_title: string | null;
  seconds: number | null; in_tokens: number | null; out_tokens: number | null; total_tokens: number | null; http_status: number | null;
  error: string | null; error_class: string | null; error_code: string | null; attempt: number | null; fallback_from: string | null; is_mock: boolean; usage_source: string | null;
}
export interface LogTask {
  id: string; type: "task"; ts: number; status: string; status_label: string; group: "todo" | "failed" | "cancelled"; task_id: number; kind: string;
  agent: string | null; agent_label: string | null; session_id: string | null; session_title: string | null; attempts: number; max_attempts: number;
  retry_in_s: number | null; error: string | null; error_code: string | null; model: string | null; model_label: string | null;
  created_at: number; started_at: number | null; finished_at: number | null;
}
export type LogEntry = LogCall | LogTask;
export interface LogModel {
  key: string; provider: string; provider_label: string; model: string; label: string; calls: number; ok: number; failed: number; tokens: number;
  avg_s: number | null; last_ts: number; last_error: string | null; share: number; is_mock: boolean;
}
export interface LogFeed {
  now: number; range: LogRange; status: LogStatus; latest_call_id: number; counts: Record<LogStatus, number>;
  queue: { running: number; queued: number; waiting: number; failed: number }; models: LogModel[];
  pulse: { start: number; end: number; step_s: number; buckets: { t: number; ok: number; failed: number }[] };
  entries: LogEntry[]; total: number; has_more: boolean;
}
export interface RecentLesson { id: string; title: string; state: string; started_at: string | null; recorded_seconds: number; course_id: number; course: string; blocks: number; notes_updated: string | null }
export interface Overview {
  counts: { courses: number; lessons: number; completed: number; materials: number; notes: number };
  queue: { pending: number; running: number; failed: number; waiting: number };
  last_notes_update: string | null; recording_session: string | null; recent_lessons: RecentLesson[]; activity: ActivityEvent[];
}
export interface NoteLibraryItem {
  id: string; title: string; state: string; started_at: string | null; recorded_seconds: number; course_id: number; course: string | null;
  notes_version: number; blocks: number; rich: number; edited: number; updated_at: string | null; headings: string[]; preview: string; exported_at: number | null;
}
export interface ChatMessage {
  id: number; role: "user" | "assistant"; text: string; image_ids: number[]; created_at: number; model: string | null; is_mock: number; task_id: number | null;
  reply_to: number | null; status: "queued" | "processing" | "waiting" | "answered" | "failed" | "cancelled"; status_label: string; error: string;
}
export interface TraceTask {
  id: number; kind: string; agent: string | null; model: string | null; state: string; status: string; status_label: string; attempts: number;
  started_at: number | null; finished_at: number | null; error_code: string | null; last_error: string | null; wait_reason: string | null; not_before: number; source_refs: string[];
  parent_id: number | null;        // the task whose result created this one: the real hand-off between agents
  created_at?: number | null;
}
/** One real model call saved by the gateway. Tokens are null when the provider did not report them. */
export interface TraceCall {
  ts: number; provider: string; model: string; stage: string; ok: number; seconds: number | null; agent: string | null; task_id: number | null;
  error_code: string | null; in_tokens: number | null; out_tokens: number | null; fallback_from: string | null;
}
/** A real hand-off derived by the backend from task relations (parent_id or audio refs). Never invented by the interface. */
export interface Handoff {
  id: string; from_task: number; to_task: number; from_kind: string; to_kind: string; from_agent: string | null; to_agent: string | null;
  payload: string; detail: string; at: number | null; status: string; status_label: string; from_state: string; to_state: string;
}
export interface AttemptRow {
  id: number; ts: number; agent: string | null; provider: string; model: string; stage: string; task_id: number | null; attempt: number | null; seq: number | null;
  ok: boolean; is_mock: boolean; http_status: number | null; error_code: string | null; seconds: number | null;
  in_tokens: number | null; out_tokens: number | null; total_tokens: number | null; usage_source: "measured" | "none" | string;
  neurons: number | null; neurons_source: string | null; fallback_from: string | null;
  error_class?: string | null; error?: string | null; request_chars?: number | null;
}
export interface UsageAgg {
  attempts: number; ok: number; failed: number; in_tokens: number; out_tokens: number; calls_with_tokens: number; calls_without_tokens: number;
  n429: number; n503: number; other_http_errors: number; network_errors: number; neurons_measured: number; neurons_estimated: number;
  seconds: number; avg_seconds: number | null;
  timeouts: number; invalid_outputs: number; fallbacks: number; tasks: number;
  calls_per_task: number | null; success_rate: number | null; avg_in_tokens: number | null;
}
/** One agent, over everything the app recorded (every attempt toward a model, failed ones included). */
export interface AgentStats extends UsageAgg { last_ts: number; last_ok: boolean; last_model: string; last_error_class: string | null }
/** Router9 account state, read from Router9 itself (plan, credits, prepaid balance, 4-hour window), never from the app's own count. Credits are not tokens and not Neurons. */
export interface Router9Account {
  provider: "router9"; unit: "credits"; configured: boolean; verified: boolean; verified_at: number | null; billing_error: { message?: string } | null;
  plan: string | null; free_plan: boolean;
  /** "declared": plan Free and prepaid balance 0 come from the user's own written declaration (Router9 does not let an API key read them); "provider": read from Router9. */
  plan_source: "provider" | "declared" | null; declaration: { at: number; expires_at: number } | null; web_only: boolean; confirm_phrase: string;
  credits: { allowance: number | null; remaining: number | null; used: number | null; reset_at: number | null; reset_label: string | null; source: string; stop_below: number };
  prepaid: { balance_credits: number | null; used_credits: number | null; declared?: boolean };
  window: { limit: number; safe_limit: number; remaining: number | null; reset_at: number | null; sent_local_4h: number; oldest_sent: number | null };
  access: Record<string, { status: string; at?: number; http?: number | null; detail?: string | null }>;
  models: Record<string, unknown>; last_error: { http?: number | null; message?: string; at?: number } | null;
  allowed: boolean; code: string; blocked_reason: string; wait_s: number | null; status: string; tone: "ok" | "warn" | "err" | ""; warning: string;
}
/** BlazeAPI account state: free tokens of the day as BlazeAPI reports them (or this app's own count, said in `allowance.source`), request rate, and what BlazeAPI's public model list says about each watched model. Tokens are not credits and not Neurons. */
export interface BlazeModelState {
  listed: boolean; is_free?: boolean; price_in?: number | null; price_out?: number | null; min_plan?: string | null; free_until?: string | null;
  available?: boolean | null; available_for_account?: boolean | null; status?: string | null; unavailable_reason?: string | null;
  context_window?: number | null; max_output?: number | null; zdr?: boolean | null; data_stored?: boolean | null;
}
export interface BlazeAccount {
  provider: "blazeapi" | "bazaarlink"; unit: "tokens" | "requests"; configured: boolean; verified: boolean; verified_at: number | null; billing_error: { message?: string } | null;
  plan: string | null; free_plan: boolean | null; balance: number | null;
  allowance: { unit: "tokens" | "requests"; limit: number; used: number; remaining: number; stop_at: number; source: string; reset_at: number; local_tokens_today: number };
  window: { limit: number; safe_limit: number; sent_last_minute: number };
  access: Record<string, { status: string; at?: number }>; models: Record<string, BlazeModelState>;
  last_error: { http?: number | null; class?: string | null; at?: number } | null; billing_alert: { billing?: string | null; plan?: string | null; at?: number } | null;
  allowed: boolean; code: string; blocked_reason: string; wait_s: number | null; status: string; tone: "ok" | "warn" | "err" | ""; warning: string;
}
export type AccountSnapshot = Router9Account | BlazeAccount;
/** Result of the explicit access test: `sent` false means the guard blocked it and no request left the app (`blocked.reason` says why). */
export interface Router9Verify {
  account: AccountSnapshot;
  test: null | { ok: boolean; sent: boolean; http?: number | null; error_class?: string; message?: string; text?: string; in_tokens?: number | null; out_tokens?: number | null; latency_s?: number; blocked?: { code: string; reason: string; wait_s: number | null } };
}
/** A provider measured in tokens that is neither Cloudflare (Neurons) nor Google: its own usage, never added to the others. `account` exists only for providers with an account guard (Router9, in credits). */
export interface OtherProviderUsage {
  provider: string; display: string; enabled: boolean; unit: string; status: string; today: UsageAgg; account?: AccountSnapshot;
  /** Status computed now by the backend (not the configuration note in `status`). */
  headline: { text: string; tone: "ok" | "warn" | "err" | "mute" }; key_stored: boolean | null;
  reset: { seconds: number | null; label: string }; by_agent: (UsageAgg & { agent: string })[];
  models: (UsageAgg & { model: string; display: string; free_tier: string | null; limits: ModelLimits; rpd_used: number; rpd_remaining: number | null; status: string; tone: string })[];
}
export interface ModelLimits { rpm?: number; tpm?: number; rpd?: number; source?: "user" | "registry" }
export interface GeminiModelUsage extends UsageAgg {
  model: string; display: string; free_tier: string | null; deprecated: boolean; limits: ModelLimits;
  rpm_used: number; tpm_used: number; tpm_includes_estimates: boolean; rpd_used: number; rpd_stop_at: number | null; rpd_remaining: number | null;
  rpd_remaining_before_stop: number | null; status: string; tone: "ok" | "warn" | "err" | "mute";
  cooldown: { label: string; seconds_left: number; until: number } | null;
  last_error: { code: string | null; http: number | null; at: number } | null;
}
/** One line per provider for the quota box next to the profile. Units are never added together: Neurons, requests, credits, tokens. */
export interface QuotaSummaryItem {
  id: string; name: string; enabled: boolean; unit: string; used: number | null; limit: number | null; percent: number | null;
  tone: "ok" | "warn" | "err" | "mute"; detail: string; note?: string | null; reset_seconds: number | null;
}
export interface UsageDashboard {
  now: number;
  cloudflare: {
    enabled: boolean; configured: boolean; neurons: NeuronQuotaInfo | null; reset: { seconds: number; label: string };
    today: UsageAgg; models: (UsageAgg & { model: string; display: string })[]; by_agent: (UsageAgg & { agent: string })[];
  };
  gemini: {
    enabled: boolean; gate: GateInfo; present: boolean; reset: { seconds: number; label: string }; safety: number;
    today: UsageAgg; models: GeminiModelUsage[]; by_agent: (UsageAgg & { agent: string })[];
  };
  others: OtherProviderUsage[];
  agents: Record<string, AgentStats>;
  calls: AttemptRow[];
}
export interface AgentModelOption {
  provider: string; model: string; key: string; display: string; free_tier: boolean; free_tier_basis?: "account" | "verified"; limits: ModelLimits;
  benchmark: { state: "passed" | "trial" | "partial" | "not_evaluated" | "failed" | "deprecated"; label: string; unstable: boolean; availability: string; latency_s: number | null };
  notes: string; selectable: boolean; blocked_reason: string | null; usable_now: boolean; unavailable_reason: string | null;
}
export interface AgentChainItem { key: string; provider: string; model: string; display: string; reason: string | null; trial?: boolean }
export interface AgentConfig {
  id: string; label: string; stage: string | null; need: "audio" | "image" | "text" | null; required: boolean; why_required: string; effect_off: string;
  enabled: boolean; chain: AgentChainItem[]; responsibility: string; task: string | null; priority: number | null;
  ceiling: number | null; max_requests_day: number | null; default_ceiling: number | null; deterministic: boolean; models: AgentModelOption[];
  stats: AgentStats | null;
}
export interface AgentDraft { enabled: boolean; chain: string[]; ceiling?: number | null; max_requests_day?: number | null }
/** Orchestrator setting chosen per profile. Values left out mean "default". */
export type OrchValues = Record<string, number>;
export interface OrchKnob { id: string; label: string; unit: string; min: number; max: number; integer: boolean; help: string; default: number }
export interface UserProfile { key: string; name: string; base: string | null; created_at: number; updated_at: number | null; orchestrator: OrchValues; orchestrator_effective: OrchValues; agents_off: string[] }
export interface AgentsConfigInfo {
  profile: string | null; profiles: Record<string, { label: string; description: string; kind: "preset" | "user" }>;
  custom: { base: string; agents: Record<string, AgentDraft>; updated_at: number } | null;
  user_profiles: UserProfile[]; max_user_profiles: number; name_max: number;
  orchestrator: { knobs: OrchKnob[]; values: OrchValues; effective: OrchValues; note: string };
  system: { id: string; label: string; reason: string }[]; agents: AgentConfig[];
  presets: Record<string, Record<string, AgentDraft>>; max_chain: number; gate: GateInfo;
}
export interface AgentsValidation { errors: string[]; warnings: string[]; effects: string[] }
export interface DbAudit { path: string; size_bytes: number; at: string; journal_mode?: string; migrations?: { applied: number[]; expected: number[] }; problems?: { severity: string; code: string; detail: string }[] }
export interface Material { id: number; kind: "pdf" | "pptx" | "image"; name: string; pages: number | null; chars: number; status?: string; added_at?: number | null }
export interface MaterialPreview { id: number; name: string; kind: string; pages: number | null; status: string; added_at: number | null; chars: number; text: string; path: string }
export interface Lesson {
  id: string; title: string; state: string; started_at: string | null; ended_at: string | null;
  recorded_seconds: number; course_id: number; course: string; blocks: number;
}
export interface AgentState {
  state: string; queued: number; running: number; failed: number; last_error: string | null;
  wait?: string | null; wait_label?: string | null;
}
export interface SessionStatus {
  id: string; state: "created" | "recording" | "stopping" | "processing" | "reviewing" | "completed" | "interrupted";
  title: string; topic: string; recorded_seconds: number; recording_error: string | null; mock_used: boolean;
  chunks: Record<string, number>; notes_version: number;
  wait_label?: string | null;
  phases?: { id: string; label: string }[]; phase?: string | null;   // what the app is doing now: Listening, Transcribing, ...
  completeness?: { required_pending: number; review_pending: number; untranscribed_chunks: number; fully_complete: boolean };
  agents: Record<"recording" | "transcription" | "writing" | "vision" | "quality", AgentState>;
}
export interface Segment { start_s: number; end_s: number; text: string; is_mock: number }
export interface Block {
  id: string; heading: string; markdown: string; origin: "ai" | "user"; locked: number; uncertain: number; is_mock: number; position: number;
  elements: RichElement[] | null;      // null = text-only block (markdown); otherwise typed elements validated by the backend
}
export interface GraphSeries { label: string; kind: "expression" | "points"; style?: "line" | "scatter"; expr?: string; points: [number, number | null][] }
export interface DiagramLayout {
  width: number; height: number;
  nodes: { id: string; label: string; lines: string[]; x: number; y: number; w: number; h: number; group?: string | null }[];
  edges: { from: string; to: string; label?: string | null; x1: number; y1: number; x2: number; y2: number; lx: number; ly: number }[];
}
export type RichElement =
  | { type: "paragraph"; text: string }
  | { type: "heading"; text: string; level: number }
  | { type: "definition"; term: string; text: string; at?: number }
  | { type: "equation"; latex: string; label?: string; explanation?: string }
  | { type: "derivation"; title?: string; steps: { latex: string; comment?: string }[] }
  | { type: "worked_example"; title?: string; problem: string; steps: { text: string; latex?: string }[]; result?: string }
  | { type: "graph"; title?: string; x_label?: string; y_label?: string; x_min: number; x_max: number; series: GraphSeries[];
      basis: "illustrative" | "lecture_data" | "lecture_formula"; sources?: string[]; caption?: string }
  | { type: "diagram"; title?: string; layout: DiagramLayout; basis: "illustrative" | "lecture"; sources?: string[]; caption?: string }
  | { type: "table"; caption?: string; columns: string[]; rows: string[][] }
  | { type: "emphasis"; text: string; kind: "important" | "exam" | "warning" | "hint"; attribution: "professor" | "slide" | "assistant"; at?: number }
  | { type: "quotation"; text: string; speaker: "professor" | "slide" | "unknown"; at: number }
  | { type: "sources"; refs: string[] }
  | { type: "summary"; points: string[] }
  | { type: "uncertainty"; text: string; reason?: string; at?: number };
export interface Finding { id: number; block_id: string | null; kind: string; detail: string; severity?: string | null; suggestion?: string | null; status?: string }
export interface RouteRow { provider: string; model: string; display: string; reason: string | null }
export interface AgentInfo {
  id: string; task: string; stage: string | null; responsibility: string; output: string; capability: string;
  timeout_s: number; max_attempts: number; quota_ceiling: number | null; concurrency: number; deterministic: boolean;
}
export interface Routing {
  profile: string | null; profiles: Record<string, { label: string; description: string }>;
  stages: Record<"stt" | "notes" | "vision" | "quality", RouteRow[]>; agents: AgentInfo[];
  agents_chains?: Record<string, { enabled: boolean; chain: RouteRow[] }>;     // the models each agent really uses now (Custom or preset)
}
export interface NotesPayload { version: number; blocks: Block[]; gaps: [number, number][]; findings: Finding[] }
export type PhotoPhase = "staged" | "queued" | "reading" | "waiting_for_quota" | "waiting_for_provider" | "retrying" | "done" | "failed";
export interface SessionImage {
  id: number; at_s: number; status: string; description: string; uncertain_json: string; is_mock: number;
  phase: PhotoPhase; phase_label: string; error: string; latex: string[]; uncertain: string[];
  release_in_s: number | null; added_at: number | null; used_in_notes: number;
  name: string; notes: { id: string; heading: string }[];     // original file name; note sections that cite this photo (img:N)
}
export interface ProviderRow { provider: string; model: string; stages: string[]; kind: string; usable: boolean; reason: string | null; status: string }
export interface QuotaRow { provider: string; unit: string; used: number; limit: number; percent: number }
export interface NeuronQuotaInfo {
  provider: string; account_label: string | null; plan: string; plan_confirmed: boolean; day: string; resets_at: string; resets_in_s: number;
  allocation: number; measured: number; estimated: number; reserved: number; unknown_calls: number; used: number; remaining: number;
  imported_measured: number; imported_estimated: number; external: number; reconciled: boolean;
  baseline: { dashboard_total: number; app_recorded: number; external: number; entered_at: number; day: string; note: string | null } | null;
  last_reconciled_at: number | null; last_reconciled_day: string | null;
  remaining_before_stop: number; percent: number; status: "ok" | "warning" | "discretionary_stopped" | "blocked" | "exhausted" | "no_account";
  status_label: string; thresholds: { warn: number; discretionary_stop: number; hard_stop: number }; by_agent: Record<string, number>; note: string;
}
export interface GateInfo { open: boolean; reason: string; message: string; project: string | null; attested_at: number | null; expires_at?: number; confirm_phrase?: string; key_stored?: boolean }
export interface ProvidersInfo {
  providers: ProviderRow[]; quota: QuotaRow[]; secrets: Record<string, { label: string; stored: boolean }>;
  metered: Record<string, NeuronQuotaInfo>; gates: { gemini: GateInfo; router9?: Router9Account; blazeapi?: BlazeAccount; bazaarlink?: BlazeAccount };
  switch?: Record<string, boolean>;       // user's on/off per provider; never opens the Gemini billing gate
}
export interface Devices { devices: { index: number; name: string; channels: number }[]; selected: number | null }

export interface UaBridge {
  getBackend(): Promise<Backend>;
  restartBackend(): Promise<Backend>;
  backendLog(): Promise<string[]>;
  onBackendStatus(cb: (b: Backend) => void): () => void;
  pickFiles(kind: "materials" | "images"): Promise<string[]>;
  saveMarkdown(name: string, content: string, assets?: Record<string, string>, binary?: Record<string, string>): Promise<string | null>;
  clipboardImage(): Promise<string | null>;
  copyText(t: string): Promise<void>;
  reveal(p: string): Promise<void>;
  pathForFile(f: File): string;
}
declare global {
  interface Window { ua?: UaBridge }
}

