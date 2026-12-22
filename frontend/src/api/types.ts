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
