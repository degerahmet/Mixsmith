// These mirror the Pydantic schemas in backend/app/schemas.

export type SampleRate = 44100 | 48000 | 88200 | 96000;
export type BitDepth = 16 | 24 | 32;
export type ExportFormat = "wav" | "flac";
export type AIProvider = "none" | "codex" | "ollama";
export type WorkspaceFolderName = "originals" | "references" | "previews" | "exports" | "session";

export interface ProjectSettings {
  sample_rate: SampleRate;
  bit_depth: BitDepth;
  target_lufs: number;
  true_peak_ceiling_db: number;
  export_format: ExportFormat;
  ai_provider: AIProvider;
  ollama_model: string | null;
  /** Picks the genre preferences of the Personal Sound Profile. */
  genre: string | null;
}

export interface AudioSession {
  id: number;
  project_id: string;
  name: string;
  notes: string | null;
  sample_rate: number;
  bit_depth: number;
  tempo_bpm: number | null;
  /** Bumped by every change to the session, its tracks, or its master bus. */
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceFolder {
  name: WorkspaceFolderName;
  path: string;
  description: string;
}

export interface Project {
  id: string;
  name: string;
  description: string | null;
  settings: ProjectSettings;
  workspace_path: string;
  session_count: number;
  created_at: string;
  updated_at: string;
}

export interface ProjectDetail extends Project {
  sessions: AudioSession[];
  folders: WorkspaceFolder[];
}

export interface ProjectInput {
  name: string;
  description: string | null;
}

export interface AudioSessionInput {
  name: string;
  notes?: string | null;
  tempo_bpm?: number | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface SystemInfo {
  app: string;
  version: string;
  environment: string;
  data_dir: string;
  projects_dir: string;
  database: string;
  ffmpeg_available: boolean;
}

// Audio engine (backend/app/schemas/audio.py and backend/app/audio/*).

export type AudioFormat = "wav" | "flac" | "mp3" | "aiff";
export type WriteFormat = "wav" | "flac" | "aiff";

interface EffectBase {
  enabled: boolean;
}

export interface EQBand {
  kind: "peak" | "low_shelf" | "high_shelf";
  frequency_hz: number;
  gain_db: number;
  q: number;
  enabled: boolean;
}

export type Effect = EffectBase &
  (
    | { type: "gain"; gain_db: number }
    | { type: "pan"; pan: number }
    | { type: "highpass" | "lowpass"; frequency_hz: number; slope_db_per_octave: number }
    | { type: "eq"; bands: EQBand[] }
    | {
        type: "compressor";
        threshold_db: number;
        ratio: number;
        attack_ms: number;
        release_ms: number;
        makeup_gain_db: number;
        mix: number;
        link_channels: boolean;
      }
    | {
        type: "limiter";
        ceiling_db: number;
        input_gain_db: number;
        release_ms: number;
        lookahead_ms: number;
        true_peak: boolean;
      }
    | {
        type: "reverb";
        room_size: number;
        damping: number;
        wet_level: number;
        dry_level: number;
        width: number;
      }
    | {
        type: "saturation";
        drive_db: number;
        mix: number;
        output_gain_db: number;
        oversampling: 1 | 2 | 4;
      }
    | { type: "stereo_width"; width: number; mono_below_hz: number | null }
    | {
        type: "deesser";
        frequency_hz: number;
        threshold_db: number;
        ratio: number;
        max_reduction_db: number;
        attack_ms: number;
        release_ms: number;
      }
    | {
        type: "gate";
        threshold_db: number;
        hysteresis_db: number;
        reduction_db: number;
        attack_ms: number;
        hold_ms: number;
        release_ms: number;
      }
    | {
        type: "delay";
        time_ms: number;
        feedback: number;
        wet_level: number;
        low_cut_hz: number;
        high_cut_hz: number;
        ping_pong: boolean;
      }
    | {
        type: "chorus";
        rate_hz: number;
        depth_ms: number;
        delay_ms: number;
        mix: number;
        width: number;
      }
    | {
        type: "multiband";
        low_crossover_hz: number;
        high_crossover_hz: number;
        low_threshold_db: number;
        low_ratio: number;
        low_gain_db: number;
        mid_threshold_db: number;
        mid_ratio: number;
        mid_gain_db: number;
        high_threshold_db: number;
        high_ratio: number;
        high_gain_db: number;
        attack_ms: number;
        release_ms: number;
      }
    | {
        type: "sidechain";
        /** stored_filename of the track that triggers it. */
        source: string | null;
        threshold_db: number;
        ratio: number;
        max_reduction_db: number;
        attack_ms: number;
        release_ms: number;
      }
  );

/** What to send for a new effect: the type plus any settings to override. */
export type EffectInput = { type: Effect["type"] } & Record<string, unknown>;

export interface Track {
  id: number;
  session_id: number;
  position: number;
  name: string;
  role: string | null;
  source_filename: string;
  stored_filename: string;
  file_path: string;
  format: AudioFormat;
  codec: string;
  sample_rate: number;
  channels: number;
  frames: number;
  duration_seconds: number;
  bit_depth: number | null;
  file_size: number;
  sha256: string;
  start_offset_seconds: number;
  gain_db: number;
  pan: number;
  mute: boolean;
  solo: boolean;
  effects: Effect[];
  /** The bus the track goes through, or null for the master. */
  output_bus: string | null;
  sends: Send[];
  automation: LevelChange[];
  /** The same as [seconds, dB] corners with straight lines between them. */
  level_curve: LevelCurve;
  analyzed: boolean;
  created_at: string;
  updated_at: string;
}

/** One stretch of the timeline where a track is louder or softer, on top of its fader. */
export interface LevelChange {
  start_seconds: number;
  end_seconds: number;
  gain_db: number;
  fade_seconds: number;
}

export type LevelCurve = [seconds: number, db: number][];

/** A copy of a track, after its fader and pan, sent to a bus. */
export interface Send {
  bus: string;
  level_db: number;
}

/** A group that tracks go through, or an effect that tracks send to. It feeds the master. */
export interface Bus {
  id: string;
  name: string;
  gain_db: number;
  mute: boolean;
  effects: Effect[];
}

export interface BusUpdate {
  name?: string;
  gain_db?: number;
  mute?: boolean;
  effects?: (Effect | EffectInput)[];
}

export interface NamedSection {
  name: string;
  start_seconds: number;
  end_seconds: number;
}

/** Estimated from the sound. `null` where nothing clear was found. */
export interface SongStructure {
  duration_seconds: number;
  tempo: { bpm: number; confidence: number; alternatives: number[] } | null;
  key: { name: string; confidence: number; alternatives: string[] } | null;
  sections: { start_seconds: number; end_seconds: number; label: string; level_db: number }[];
}

export interface StructureRead {
  /** `null` until it was asked for, and after the tracks changed. */
  estimate: SongStructure | null;
  /** The user's sections, or the estimated ones. */
  sections: NamedSection[];
  edited: boolean;
}

export interface TrackImportResult {
  tracks: Track[];
  warnings: string[];
}

export interface TrackUpdate {
  name?: string;
  role?: string | null;
  position?: number;
  start_offset_seconds?: number;
  gain_db?: number;
  pan?: number;
  mute?: boolean;
  solo?: boolean;
  effects?: (Effect | EffectInput)[];
  output_bus?: string | null;
  sends?: Send[];
  automation?: LevelChange[];
}

export interface MasterBus {
  gain_db: number;
  effects: Effect[];
}

export interface MasterBusInput {
  gain_db: number;
  effects: (Effect | EffectInput)[];
}

export interface WaveformPeaks {
  sample_rate: number;
  frames: number;
  channels: number;
  buckets: number;
  min: number[][];
  max: number[][];
}

export interface LoudnessStats {
  integrated_lufs: number | null;
  loudness_range_lu: number | null;
  max_momentary_lufs: number | null;
  max_short_term_lufs: number | null;
}

export interface LevelStats {
  rms_dbfs: number;
  sample_peak_dbfs: number;
  true_peak_dbtp: number;
  crest_factor_db: number;
  plr_db: number | null;
  psr_db: number | null;
  dc_offset: number;
  channels: { rms_dbfs: number; sample_peak_dbfs: number }[];
}

export interface SpectrumBand {
  center_hz: number;
  low_hz: number;
  high_hz: number;
  level_db: number;
}

export interface Spectrum {
  bands_per_octave: number;
  bands: SpectrumBand[];
  centroid_hz: number;
  rolloff_hz: number;
  tilt_db_per_octave: number;
  energy_distribution: Record<string, number>;
}

export interface ClippingReport {
  has_clipping: boolean;
  threshold_dbfs: number;
  clipped_samples: number;
  clip_events: number;
  intersample_overs: number;
  events: { channel: number; start_seconds: number; samples: number }[];
}

export interface StereoReport {
  channels: number;
  is_mono: boolean;
  correlation: number;
  min_window_correlation: number;
  negative_correlation_ratio: number;
  side_to_mid_db: number;
  balance_db: number;
}

export interface SilenceReport {
  threshold_dbfs: number;
  min_duration_seconds: number;
  is_silent: boolean;
  leading_seconds: number;
  trailing_seconds: number;
  silent_ratio: number;
  regions: { start_seconds: number; end_seconds: number }[];
}

export interface AnalysisReport {
  sample_rate: number;
  channels: number;
  frames: number;
  duration_seconds: number;
  loudness: LoudnessStats;
  levels: LevelStats;
  spectrum: Spectrum;
  clipping: ClippingReport;
  stereo: StereoReport;
  silence: SilenceReport;
}

export interface MaskingPair {
  track_a: number;
  track_b: number;
  name_a: string;
  name_b: string;
  score: number;
  time_overlap_ratio: number;
  bands: { center_hz: number; level_a_db: number; level_b_db: number }[];
}

export interface MaskingReport {
  bands_per_octave: number;
  level_tolerance_db: number;
  pairs: MaskingPair[];
}

export type RenderKind = "preview" | "export";
export type RenderStatus = "queued" | "running" | "done" | "failed";

export interface RenderInput {
  kind?: RenderKind;
  format?: WriteFormat;
  sample_rate?: SampleRate;
  bit_depth?: BitDepth;
  channels?: 1 | 2;
  start_seconds?: number;
  duration_seconds?: number | null;
  tail_seconds?: number;
}

export interface Render {
  id: string;
  session_id: number;
  kind: RenderKind;
  status: RenderStatus;
  format: WriteFormat;
  sample_rate: number;
  bit_depth: number;
  channels: number;
  start_seconds: number;
  duration_seconds: number | null;
  tail_seconds: number;
  file_name: string | null;
  file_path: string | null;
  error: string | null;
  analysis: AnalysisReport | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

// Vocal separation (backend/app/schemas/separation.py)

export interface SeparationSupport {
  available: boolean;
  problem: string | null;
  setup_command: string;
  /** The setup is fetching the model right now. */
  downloading: boolean;
  model: string;
  model_license: string;
  model_source: string;
  download_bytes: number;
  max_seconds: number;
}

export interface Separation {
  id: string;
  session_id: number;
  track_id: number | null;
  track_name: string;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  /** 0 to 1, or null until the model has loaded. */
  progress: number | null;
  model: string;
  error: string | null;
  vocals_track_id: number | null;
  instrumental_track_id: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

// Assistants (backend/app/agents and app/schemas/assistant.py)

export type ProviderId = "codex" | "ollama";
export type Inference = "local" | "cloud";
export type AgentErrorCode =
  | "not_installed"
  | "unavailable"
  | "unsupported_version"
  | "not_authenticated"
  | "consent_required"
  | "rate_limited"
  | "model_not_found"
  | "invalid_request"
  | "context_overflow"
  | "tool_loop_limit"
  | "timeout"
  | "cancelled"
  | "out_of_memory"
  | "provider_error";

export interface ProviderInfo {
  id: ProviderId;
  name: string;
  inference: Inference;
  summary: string;
  data_notice: string;
}

export interface ProviderAvailability {
  available: boolean;
  installed: boolean;
  version: string | null;
  location: string | null;
  authenticated: boolean | null;
  auth_method: string | null;
  error_code: AgentErrorCode | null;
  message: string | null;
  capabilities: Record<string, boolean>;
  checked_at: string;
}

export interface ProviderStatus {
  info: ProviderInfo;
  availability: ProviderAvailability;
}

export interface CodexConfig {
  executable: string | null;
  model: string | null;
  cloud_consent: boolean;
  consented_at: string | null;
  turn_timeout_seconds: number;
}

export interface OllamaConfig {
  base_url: string;
  model: string | null;
  context_tokens: number;
  max_tool_rounds: number;
  max_tool_calls: number;
  tool_calling: "auto" | "off";
  temperature: number;
  request_timeout_seconds: number;
}

export interface AssistantConfig {
  codex: CodexConfig;
  ollama: OllamaConfig;
  agent: AgentConfig;
}

export interface AssistantConfigUpdate {
  codex?: Partial<Omit<CodexConfig, "consented_at">>;
  ollama?: Partial<OllamaConfig>;
  agent?: AgentConfig;
}

export interface AssistantOverview {
  providers: ProviderStatus[];
  config: AssistantConfig;
}

export interface ModelInfo {
  name: string;
  display_name: string | null;
  family: string | null;
  parameter_size: string | null;
  size_bytes: number | null;
  context_length: number | null;
  supports_tools: boolean | null;
  is_llama: boolean;
}

export interface ModelList {
  provider: ProviderId;
  supported: boolean;
  models: ModelInfo[];
  message: string | null;
}

export interface ToolCallRecord {
  call_id: string;
  name: string;
  arguments: Record<string, unknown>;
  ok: boolean | null;
  summary: string | null;
}

export interface AssistantError {
  code: AgentErrorCode;
  message: string;
  retryable: boolean;
}

export type RunState =
  | "preparing_context"
  | "analyzing"
  | "planning"
  | "executing_tool"
  | "rendering"
  | "evaluating"
  | "awaiting_review"
  | "completed"
  | "cancelled"
  | "failed";

/** What a run's changes did, measured on two renders of the same stretch of the mix. */
export interface RunPreview {
  before_render_id: string | null;
  after_render_id: string | null;
  before_revision: number;
  after_revision: number;
  start_seconds: number;
  duration_seconds: number;
  affected_tracks: { id: number; name: string }[];
  changes: string[];
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  checks: { name: string; passed: boolean; message: string }[];
  passed: boolean | null;
  problem: string | null;
}

export interface AssistantRun {
  id: string;
  conversation_id: string;
  project_id: string;
  session_id: number | null;
  provider: ProviderId;
  model: string | null;
  state: RunState;
  active: boolean;
  intents: string[];
  skills: string[];
  selected_track_ids: number[];
  base_revision: number | null;
  output_revision: number | null;
  changes: { tool: string; track_id: number | null; text: string }[];
  preview: RunPreview | null;
  decision: "accepted" | "rejected" | null;
  can_undo: boolean;
  error: AssistantError | null;
  iterations: number;
  tool_calls: number;
  input_tokens: number | null;
  output_tokens: number | null;
  created_at: string;
  finished_at: string | null;
}

export interface ConversationMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  run_id: string | null;
  status: "completed" | "cancelled" | "failed" | null;
  selected_track_ids: number[];
  tool_calls: ToolCallRecord[];
  notices: string[];
  error: AssistantError | null;
  /** Tokens the provider reported for this reply; null when it reported none. */
  input_tokens: number | null;
  output_tokens: number | null;
}

/** Token counts as the provider reported them; null is "not reported", not zero. */
export interface TokenUsage {
  input_tokens: number | null;
  output_tokens: number | null;
}

export interface ConversationSummary {
  id: string;
  project_id: string;
  provider: ProviderId;
  model: string | null;
  title: string;
  message_count: number;
  running: boolean;
  created_at: string;
  updated_at: string;
}

export interface Conversation extends ConversationSummary {
  summary: string | null;
  messages: ConversationMessage[];
  /** Runs that changed the session or are still active. */
  runs: AssistantRun[];
  active_run_id: string | null;
}

export interface ConversationInput {
  provider?: ProviderId;
  model?: string;
  title?: string;
}

export interface MessageInput {
  content: string;
  /** Sending the same id again returns the run it already started. */
  client_id: string;
  session_id?: number;
  selected_track_ids: number[];
}

export interface MessageAccepted {
  message: ConversationMessage;
  run: AssistantRun;
  duplicate: boolean;
}

export interface Preference {
  id: string;
  text: string;
  status: "proposed" | "confirmed";
  /** null: every project. */
  project_id: string | null;
  created_at: string;
}

interface RunEventData {
  "run.started": { provider: ProviderId; model: string | null; inference: Inference };
  "state.changed": { state: RunState };
  "skill.selected": {
    intents: string[];
    skills: { name: string; title: string }[];
    track_ids: number[];
  };
  "context.ready": { tokens: number; budget: number; summarized: boolean; reduced: string[] };
  "message.delta": { text: string };
  "message.completed": { text: string };
  "tool.started": { call_id: string; name: string; arguments: Record<string, unknown> };
  "tool.completed": { call_id: string; name: string; summary: string };
  "tool.failed": { call_id: string; name: string; summary: string; error_code: string | null };
  "render.started": { render_id: string; side: "before" | "after" };
  "render.progress": { render_id: string; side: "before" | "after"; elapsed_seconds: number };
  "render.completed": { render_id: string; side: "before" | "after" };
  "evaluation.completed": { passed: boolean };
  "preview.ready": { preview: RunPreview };
  /** Tokens of the run so far. Codex reports only at the end. */
  "usage.updated": TokenUsage;
  "preference.proposed": { id: string; text: string };
  notice: { level: "info" | "warning"; message: string };
  "run.completed": { state: RunState; changes: number; usage?: TokenUsage };
  "run.cancelled": { state: RunState; changes: number; usage?: TokenUsage };
  "run.failed": {
    state: RunState;
    changes: number;
    usage?: TokenUsage;
    error: AssistantError;
  };
}

/** One server-sent event of a run. `seq` grows within a run and never repeats. */
export type RunEvent = {
  [Type in keyof RunEventData]: {
    run_id: string;
    seq: number;
    type: Type;
    data: RunEventData[Type];
    created_at: string;
  };
}[keyof RunEventData];

// Agent orchestration (mirrors app/schemas/agent.py and app/agents/schemas.py)

export type AIProviderMode = "auto" | "local" | "advanced";
export type ApprovalMode = "review" | "automatic_preview" | "analysis_only";
export type HardwareProfileName = "low_memory" | "balanced" | "performance";
export type ExecutionProvider = "deterministic" | "local" | "advanced";
export type ExecutionPriority = "high" | "normal" | "low";
export type ExecutionOutcome = "success" | "issues" | "not_applied" | "partial";
export type TaskComplexity = "trivial" | "simple" | "moderate" | "complex";
export type TaskCategory =
  "analysis" | "explanation" | "mixing" | "mastering" | "export" | "preview";

export type ExecutionState =
  | "pending"
  | "analyzing"
  | "classifying"
  | "routing"
  | "planning"
  | "validating"
  | "awaiting_approval"
  | "executing"
  | "evaluating"
  | "refining"
  | "completed"
  | "failed"
  | "cancelled";

/** States in which no worker holds the execution (it is finished or waiting for you). */
export const RESTING_EXECUTION_STATES: readonly ExecutionState[] = [
  "awaiting_approval",
  "completed",
  "failed",
  "cancelled",
];

/** Saved runtime overrides; null means "use the startup default". */
export interface AgentConfig {
  mode?: AIProviderMode | null;
  approval_mode?: ApprovalMode | null;
  hardware_profile?: HardwareProfileName | null;
  allow_cloud_escalation?: boolean | null;
  local_model?: string | null;
}

export interface AgentExecutionCreate {
  request: string;
  session_id?: number;
  mode?: AIProviderMode;
  approval_mode?: ApprovalMode;
  priority?: ExecutionPriority;
}

export interface TaskClassification {
  category: TaskCategory;
  complexity: TaskComplexity;
  intent: string;
  deterministic: boolean;
  needs_mutation: boolean;
  affected_track_ids: number[];
  required_analysis: string[];
  score: number;
  reasons: string[];
  features: Record<string, unknown>;
  unsupported: string | null;
  source: "rules" | "rules+local_model";
}

export interface RoutingDecision {
  provider: ExecutionProvider;
  model: string | null;
  mode: AIProviderMode;
  kind: "initial" | "escalation";
  escalated_from: ExecutionProvider | null;
  reason: string;
  warnings: string[];
  considered: Record<string, unknown>;
  decided_at: string;
}

export interface PlanStep {
  id: string;
  tool: string;
  arguments: Record<string, unknown>;
  depends_on: string[];
  purpose: string | null;
}

export interface ExpectedOutcome {
  target_lufs: number | null;
  lufs_tolerance_lu: number;
  max_true_peak_dbtp: number | null;
  max_loudness_change_lu: number | null;
  notes: string | null;
}

export interface ValidationRequirements {
  prevent_clipping: boolean;
  true_peak_ceiling_dbtp: number;
  preserve_stereo_integrity: boolean;
  max_crest_factor_drop_db: number;
  max_unexpected_loudness_change_lu: number;
  evaluate: boolean;
}

export interface ApprovalRequirements {
  required: boolean;
  reason: string | null;
  approval_mode: ApprovalMode;
  session_changing_steps: string[];
  steps_needing_approval: string[];
}

export interface ExecutionConstraints {
  max_steps: number;
  max_tool_calls: number;
  timeout_seconds: number;
  allowed_tools: string[];
  analysis_window_seconds: number;
}

export interface AnalysisSummary {
  scope: string;
  label: string;
  metrics: Record<string, unknown>;
  issues: string[];
}

export interface ProcessingPlan {
  id: string;
  project_id: string;
  session_id: number;
  expected_revision: number;
  request: string;
  provider: ExecutionProvider;
  model: string | null;
  classification: TaskClassification;
  objective: string;
  summary: string;
  analysis: AnalysisSummary[];
  steps: PlanStep[];
  expected: ExpectedOutcome;
  validation: ValidationRequirements;
  approval: ApprovalRequirements;
  constraints: ExecutionConstraints;
  attempt: number;
  refines: string | null;
  created_at: string;
}

export interface ValidationIssue {
  code: string;
  message: string;
  step_id: string | null;
  field: string | null;
  severity: "error" | "policy";
}

export interface ValidationReport {
  valid: boolean;
  issues: ValidationIssue[];
  checked_revision: number | null;
  order: string[];
  checked_at: string;
}

export interface StepResult {
  step_id: string;
  tool: string;
  status: "completed" | "failed" | "skipped" | "cancelled";
  arguments: Record<string, unknown>;
  changes_session: boolean;
  revision_before: number | null;
  revision_after: number | null;
  summary: string;
  result: Record<string, unknown> | null;
  error: { code: string; message: string } | null;
  cached: boolean;
  started_at: string | null;
  duration_ms: number | null;
}

export interface EvaluationCheck {
  name: string;
  passed: boolean;
  message: string;
  measured: number | null;
  limit: number | null;
}

/** Technical measurements only: whether targets were met, not whether it sounds better. */
export interface EvaluationReport {
  passed: boolean;
  checks: EvaluationCheck[];
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  regressions: string[];
  recommend_refinement: boolean;
  note: string;
}

export interface ExecutionResult {
  outcome: ExecutionOutcome;
  summary: string;
  model_summary: string | null;
  applied: boolean;
  warnings: string[];
  degraded: boolean;
  preview_render_id: string | null;
  reverted_at: string | null;
}

export interface ExecutionError {
  code: string;
  message: string;
  retryable: boolean;
  details: Record<string, unknown>;
}

export interface ExecutionCounters {
  iterations: number;
  refinements: number;
  tool_calls: number;
  provider_calls: number;
  escalations: number;
}

export interface AgentExecutionSummary {
  id: string;
  project_id: string;
  session_id: number | null;
  request: string;
  mode: AIProviderMode;
  approval_mode: ApprovalMode;
  priority: ExecutionPriority;
  state: ExecutionState;
  provider: ExecutionProvider | null;
  model: string | null;
  outcome: ExecutionOutcome | null;
  summary: string | null;
  created_at: string;
  finished_at: string | null;
  duration_ms: number | null;
}

export interface AgentExecution extends AgentExecutionSummary {
  classification: TaskClassification | null;
  routing: RoutingDecision[];
  analysis: AnalysisSummary[];
  plan: ProcessingPlan | null;
  plan_count: number;
  validation: ValidationReport | null;
  validation_failures: ValidationReport[];
  steps: StepResult[];
  evaluation: EvaluationReport | null;
  result: ExecutionResult | null;
  error: ExecutionError | null;
  counters: ExecutionCounters;
  base_revision: number | null;
  output_revision: number | null;
  revertible: boolean;
  queue_position: number | null;
  started_at: string | null;
  updated_at: string;
}

export interface AgentExecutionList {
  items: AgentExecutionSummary[];
  total: number;
  offset: number;
  limit: number;
}

export interface ExecutionPlanRead {
  execution_id: string;
  state: ExecutionState;
  plan: ProcessingPlan | null;
  plans: ProcessingPlan[];
  validation: ValidationReport | null;
}

export interface ExecutionRoutingRead {
  execution_id: string;
  classification: TaskClassification | null;
  decisions: RoutingDecision[];
}

export type ExecutionEventType =
  | "agent.started"
  | "agent.queued"
  | "agent.state.changed"
  | "agent.analysis.started"
  | "agent.analysis.completed"
  | "agent.task.classified"
  | "agent.provider.selected"
  | "agent.provider.escalated"
  | "agent.provider.retry"
  | "agent.plan.created"
  | "agent.plan.validated"
  | "agent.plan.rejected"
  | "agent.approval.required"
  | "agent.approval.granted"
  | "agent.tool.started"
  | "agent.tool.completed"
  | "agent.tool.failed"
  | "agent.render.started"
  | "agent.render.completed"
  | "agent.evaluation.completed"
  | "agent.refinement.started"
  | "agent.resources.waiting"
  | "agent.reverted"
  | "agent.completed"
  | "agent.failed"
  | "agent.cancelled";

export interface ExecutionEvent {
  seq: number;
  type: ExecutionEventType;
  execution_id: string;
  project_id: string;
  state: ExecutionState;
  message: string;
  provider: ExecutionProvider | null;
  model: string | null;
  tool: string | null;
  duration_ms: number | null;
  progress: number | null;
  data: Record<string, unknown>;
  timestamp: string;
}

export interface ExecutionEventList {
  execution_id: string;
  state: ExecutionState;
  events: ExecutionEvent[];
  /** Pass as `after` to get only newer events. */
  last_seq: number;
}

export interface ModelCapabilities {
  provider: ProviderId;
  model: string | null;
  installed: boolean;
  structured_output: boolean;
  tools: boolean | null;
  thinking: boolean | null;
  context_length: number | null;
  size_bytes: number | null;
  notes: string[];
}

export interface AgentProviderRoleStatus {
  role: "local" | "advanced";
  provider: ProviderId;
  inference: "local" | "cloud";
  enabled: boolean;
  available: boolean;
  model: string | null;
  message: string | null;
  capabilities: ModelCapabilities | null;
  may_escalate: boolean | null;
}

export interface EffectiveAgentConfig {
  mode: AIProviderMode;
  approval_mode: ApprovalMode;
  hardware_profile: HardwareProfileName;
  allow_cloud_escalation: boolean;
  cloud_consent: boolean;
  codex_enabled: boolean;
  local_model: string;
  keep_alive: string;
  limits: Record<string, number>;
  profile: Record<string, unknown>;
  overrides: AgentConfig;
}

export interface AgentStatus {
  config: EffectiveAgentConfig;
  providers: AgentProviderRoleStatus[];
  resources: Record<string, unknown>;
  queue: Record<string, unknown>;
}

// Version history (backend/app/schemas/revision.py)

export type RevisionDecision = "accepted" | "rejected";

export interface RevisionMetrics {
  render_id: string;
  integrated_lufs: number | null;
  loudness_range_lu: number | null;
  true_peak_dbtp: number | null;
  sample_peak_dbfs: number | null;
  crest_factor_db: number | null;
  plr_db: number | null;
  clipped_samples: number | null;
  stereo_correlation: number | null;
  duration_seconds: number | null;
}

export interface RevisionPreview {
  /** "missing": it was rendered, but the file is gone and can be rendered again. */
  state: "none" | "rendering" | "ready" | "missing" | "failed";
  render_id: string | null;
  duration_seconds: number | null;
  error: string | null;
}

export interface Revision {
  id: string;
  session_id: number;
  number: number;
  parent_id: string | null;
  parent_number: number | null;
  kind: "baseline" | "import" | "edit" | "restore";
  author: "user" | "agent";
  label: string | null;
  summary: string;
  changes: string[];
  explanation: string | null;
  metrics: RevisionMetrics | null;
  decision: RevisionDecision | null;
  execution_id: string | null;
  is_current: boolean;
  on_current_branch: boolean;
  track_count: number;
  preview: RevisionPreview;
  created_at: string;
  updated_at: string;
}

export interface RevisionPage {
  items: Revision[];
  total: number;
  /** Pass as `expected_revision` when restoring. */
  session_revision: number;
}

export interface RevisionUpdate {
  label?: string | null;
  decision?: RevisionDecision | null;
}

export interface RestoreInput {
  expected_revision: number;
  request_id?: string;
  skip_missing?: boolean;
}

export interface RestoreResult {
  revision: Revision;
  session_revision: number;
  missing_tracks: string[];
}

export interface RevisionComparison {
  a: Revision;
  b: Revision;
  changes: string[];
  metrics: { name: string; a: number | null; b: number | null; delta: number | null }[];
  playable: boolean;
  reason: string | null;
  loudness_match: {
    available: boolean;
    reason: string | null;
    attenuate: "a" | "b" | null;
    db: number;
  };
}

export interface CleanupResult {
  dry_run: boolean;
  render_ids: string[];
  files: number;
  bytes: number;
}

// Feedback and the Personal Sound Profile (backend/app/schemas/feedback.py)

export type SoundDimension =
  | "vocal_presence"
  | "vocal_warmth"
  | "bass"
  | "dynamics"
  | "compression"
  | "reverb"
  | "stereo_width";
export type FeedbackTarget = "message" | "render" | "revision";
export type FeedbackRating = "like" | "dislike";
export type Wish = `${SoundDimension}:${"more" | "less"}`;

export interface FeedbackInput {
  rating: FeedbackRating;
  kind: "creative" | "technical";
  comment: string;
  wishes: Wish[];
  /** Required for messages. */
  conversation_id?: string;
}

export interface Feedback extends Required<FeedbackInput> {
  id: string;
  project_id: string;
  target_type: FeedbackTarget;
  target_id: string;
  created_at: string;
  updated_at: string;
}

export type PreferenceScope = "global" | "genre" | "project";

export interface PreferenceInput {
  dimension: SoundDimension;
  /** From -2 (much less) to 2 (much more). */
  amount: number;
  scope: PreferenceScope;
  project_id?: string;
  genre?: string;
  note?: string;
}

export interface SoundPreference {
  id: number;
  scope: PreferenceScope;
  project_id: string | null;
  project_name: string | null;
  genre: string | null;
  dimension: SoundDimension;
  amount: number;
  note: string;
  source: "manual" | "feedback";
  created_at: string;
  updated_at: string;
}

export interface PreferenceSuggestion {
  scope: "global" | "project";
  project_id: string | null;
  project_name: string | null;
  dimension: SoundDimension;
  amount: number;
  evidence: string[];
  reason: string;
}

export interface SoundProfile {
  preferences: SoundPreference[];
  suggestions: PreferenceSuggestion[];
}

// Importing projects

export type ImportKind = "mix" | "stems" | "project";
export type ImportFormat = "audio" | "reaper" | "dawproject" | "ableton";

export interface ImportFinding {
  level: "kept" | "changed" | "lost";
  area: string;
  message: string;
  track: string | null;
}

/** An effect or instrument of the source project. Listed for reference, never loaded. */
export interface SourcePlugin {
  name: string;
  format: string;
  vendor: string | null;
  enabled: boolean;
  /** True when Mixsmith rebuilt it with its own effects. */
  mapped: boolean;
  parameters: Record<string, number | boolean | string>;
}

export interface ImportTrack {
  name: string;
  group: string | null;
  status: "ready" | "partial" | "missing";
  start_offset_seconds: number;
  duration_seconds: number;
  gain_db: number;
  pan: number;
  mute: boolean;
  solo: boolean;
  clips: number;
  /** True when clips become one new stem. False: the original file is used as it is. */
  rendered: boolean;
  plugins: SourcePlugin[];
}

export interface MissingAsset {
  reference: string;
  tracks: string[];
  candidates: string[];
}

export interface ImportedFile {
  path: string;
  size: number;
  duration_seconds: number | null;
  sample_rate: number | null;
  channels: number | null;
  error: string | null;
}

export interface ImportInspection {
  id: string;
  kind: ImportKind;
  format: ImportFormat;
  application: string;
  version: string | null;
  suggested_name: string;
  tempo: number | null;
  time_signature: string | null;
  sample_rate: number;
  duration_seconds: number;
  tracks: ImportTrack[];
  missing: MissingAsset[];
  files: ImportedFile[];
  findings: ImportFinding[];
  ready: boolean;
}

export interface ImportCommitInput {
  name: string;
  relink: Record<string, string>;
  allow_missing: boolean;
}

export interface ImportReport {
  kind: ImportKind;
  format: ImportFormat;
  application: string;
  version: string | null;
  source_name: string;
  tempo: number | null;
  time_signature: string | null;
  findings: ImportFinding[];
  plugins: Record<string, SourcePlugin[]>;
  master_plugins: SourcePlugin[];
  missing: string[];
}

export interface ImportResult {
  project_id: string;
  session_id: number;
  track_count: number;
  report: ImportReport;
  warnings: string[];
}
