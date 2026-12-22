/** Mastering types. Mirrors backend/app/schemas/mastering.py and app/audio/{mastering,premaster}.py. */
import type { AnalysisReport, Effect, EffectInput } from "./types";

export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";
export type MasterFormat = "wav" | "flac" | "mp3";
export type StageName =
  | "input_gain"
  | "corrective_eq"
  | "dynamics"
  | "tonal_enhancement"
  | "stereo"
  | "final_eq"
  | "limiting";

export interface BandMeasure {
  low_hz: number;
  high_hz: number;
  share: number;
  relative_db: number;
  correlation: number | null;
}

export interface PremasterReport {
  analysis_version: number;
  base: AnalysisReport;
  /** null for bands above the file's Nyquist frequency. */
  bands: Record<string, BandMeasure | null>;
  /** Short-term loudness; each time is the end of its 3 second window. */
  timeline: { time_seconds: number; short_term_lufs: number | null }[];
  slices: { start_seconds: number; true_peak_dbtp: number; correlation: number | null }[];
  sections: {
    kind: string;
    start_seconds: number;
    end_seconds: number;
    short_term_lufs: number | null;
    crest_factor_db: number;
  }[];
  transient_density: number;
  median_crest_factor_db: number | null;
  mono_sum_change_db: number | null;
  warnings: string[];
}

export interface MasteringTargets {
  /** null leaves loudness alone: only the ceiling is enforced. */
  integrated_lufs: number | null;
  true_peak_dbtp: number;
  loudness_tolerance_lu: number;
  max_limiter_reduction_db: number;
  max_crest_loss_db: number;
}

export interface BasicControls {
  loudness: number;
  warmth: number;
  brightness: number;
  bass: number;
  punch: number;
  stereo_width: number;
  dynamics: number;
  /** null keeps the profile's own intensity. */
  intensity: number | null;
}

export interface ReferenceOptions {
  tonal_intensity: number;
  match_loudness: boolean;
  match_dynamics: boolean;
  match_stereo: boolean;
  max_correction_db: number;
}

export interface ChainStage {
  id: string;
  stage: StageName;
  effect: Effect;
  reason: string;
}

export interface MasteringConfig {
  schema_version: 1;
  profile: string;
  targets: MasteringTargets;
  chain: ChainStage[];
}

export interface MasteringProfile {
  name: string;
  description: string;
  target_lufs: number;
  true_peak_ceiling_db: number;
  intensity: number;
  built_in: boolean;
}

export interface Finding {
  check: string;
  status: "passed" | "warning" | "failed" | "unavailable";
  message: string;
  measured: number | null;
  limit: number | null;
}

export interface GainReduction {
  stage_id: string;
  type: string;
  max_db: number;
  mean_active_db: number;
  active_ratio: number;
  /** Largest reduction per equal slice of the rendered audio. */
  history_db: number[];
}

export interface LoudnessOutcome {
  status:
    "on_target" | "limited_by_constraints" | "not_requested" | "not_measurable" | "not_adjusted";
  message: string;
  steps: {
    iteration: number;
    limiter_input_gain_db: number;
    integrated_lufs: number | null;
    true_peak_dbtp: number;
    limiter_reduction_db: number;
  }[];
}

export interface MasterExport {
  id: string;
  candidate_id: string;
  status: JobStatus;
  stage: string | null;
  error: string | null;
  format: MasterFormat;
  sample_rate: number;
  bit_depth: number | null;
  file_name: string;
  file_path: string;
  verification: {
    sample_rate: number;
    bit_depth: number | null;
    channels: number;
    duration_seconds: number;
    integrated_lufs: number | null;
    true_peak_dbtp: number;
    sample_peak_dbfs: number;
    clipped_samples: number;
    file_size: number;
    sha256: string;
  } | null;
  warnings: string[];
  created_at: string;
  finished_at: string | null;
}

export interface MasteringCandidate {
  id: string;
  mastering_id: string;
  name: string;
  status: JobStatus;
  stage: string | null;
  error: string | null;
  /** Both set for a region preview, whose measurements cover only that region. */
  start_seconds: number | null;
  duration_seconds: number | null;
  source_revision: number | null;
  settings_revision: number;
  outdated: boolean;
  config: MasteringConfig;
  explanation: string;
  analysis: PremasterReport | null;
  evaluation: { status: "passed" | "warning" | "failed"; findings: Finding[] } | null;
  gain_reduction: GainReduction[];
  loudness: LoudnessOutcome | null;
  finalized_at: string | null;
  processing_seconds: number | null;
  exports: MasterExport[];
  created_at: string;
  finished_at: string | null;
}

export interface MasteringSummary {
  id: string;
  project_id: string;
  name: string;
  status: "preparing" | "ready" | "failed";
  error: string | null;
  source_kind: "session" | "render" | "track";
  source_session_id: number | null;
  source_render_id: string | null;
  source_track_id: number | null;
  source_revision: number | null;
  /** Why the source is out of date, or null while it is current. */
  stale: string | null;
  profile: string;
  reference_file: string | null;
  revision: number;
  candidate_count: number;
  created_at: string;
  updated_at: string;
}

export interface Mastering extends MasteringSummary {
  source_info: {
    format: string;
    codec: string;
    sample_rate: number;
    channels: number;
    bit_depth: number | null;
    duration_seconds: number;
    sha256: string;
  } | null;
  source_analysis: PremasterReport | null;
  controls: BasicControls;
  reference_options: ReferenceOptions;
  config: MasteringConfig | null;
  can_undo: boolean;
  candidates: MasteringCandidate[];
}

export interface MasteringCreateInput {
  name?: string;
  session_id?: number;
  render_id?: string;
  track_id?: number;
  profile?: string;
  controls?: BasicControls;
  targets?: MasteringTargets;
  reference_file?: string;
  reference_options?: ReferenceOptions;
}

export interface GenerateInput {
  profile?: string;
  controls?: BasicControls;
  targets?: MasteringTargets;
  reference_file?: string;
  clear_reference?: boolean;
  reference_options?: ReferenceOptions;
}

/** One change to a mastering session's settings. */
export type MasteringEdit =
  | ({ kind: "generate" } & GenerateInput)
  | ({ kind: "targets" } & MasteringTargets)
  | { kind: "config"; config: MasteringConfig }
  | { kind: "add"; effect: EffectInput; stage: StageName }
  | { kind: "update"; id: string; changes: Record<string, unknown> }
  | { kind: "remove"; id: string }
  | { kind: "reset"; id: string }
  | { kind: "order"; order: string[] }
  | { kind: "undo" };

export interface MasterExportInput {
  format: MasterFormat;
  sample_rate?: number;
  bit_depth?: number;
  file_name?: string;
  title?: string;
  artist?: string;
  album?: string;
  accept_stale?: boolean;
}

export interface ReferenceFile {
  file_name: string;
  format: string;
  file_size: number;
}

export interface ReferenceComparison {
  source_lufs: number | null;
  reference_lufs: number | null;
  /** Source minus reference, each relative to its own total. */
  tonal_differences: { band: string; difference_db: number }[];
  dynamic_differences: Record<string, number | null>;
  stereo_differences: Record<string, number | null>;
  recommendations: string[];
}
