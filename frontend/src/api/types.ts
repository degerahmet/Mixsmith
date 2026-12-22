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
}

export interface AudioSession {
  id: number;
  project_id: string;
  name: string;
  notes: string | null;
  sample_rate: number;
  bit_depth: number;
  tempo_bpm: number | null;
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
    | { type: "saturation"; drive_db: number; mix: number; output_gain_db: number }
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
  analyzed: boolean;
  created_at: string;
  updated_at: string;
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
