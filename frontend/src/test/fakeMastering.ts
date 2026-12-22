/** Mastering endpoints on top of the in-memory backend. Measurements here are made up. */
import { vi } from "vitest";

import type {
  ChainStage,
  Mastering,
  MasteringCandidate,
  PremasterReport,
} from "../api/masteringTypes";
import { FakeBackend, SESSION } from "./fakeBackend";

const NOW = "2026-01-01T10:00:00Z";

export function report(lufs: number | null, seconds = 60): PremasterReport {
  return {
    analysis_version: 2,
    base: {
      sample_rate: 48000,
      channels: 2,
      frames: 48000 * seconds,
      duration_seconds: seconds,
      loudness: {
        integrated_lufs: lufs,
        loudness_range_lu: 5,
        max_momentary_lufs: lufs,
        max_short_term_lufs: lufs,
      },
      levels: {
        rms_dbfs: -20,
        sample_peak_dbfs: -3,
        true_peak_dbtp: -2.5,
        crest_factor_db: 14,
        plr_db: 12,
        psr_db: null,
        dc_offset: 0,
        channels: [],
      },
      spectrum: {
        bands_per_octave: 1,
        bands: [
          { center_hz: 100, low_hz: 70, high_hz: 140, level_db: -20 },
          { center_hz: 1000, low_hz: 700, high_hz: 1400, level_db: -30 },
        ],
        centroid_hz: 2000,
        rolloff_hz: 8000,
        tilt_db_per_octave: -4,
        energy_distribution: {},
      },
      clipping: {
        has_clipping: false,
        threshold_dbfs: 0,
        clipped_samples: 0,
        clip_events: 0,
        intersample_overs: 0,
        events: [],
      },
      stereo: {
        channels: 2,
        is_mono: false,
        correlation: 0.6,
        min_window_correlation: 0.4,
        negative_correlation_ratio: 0,
        side_to_mid_db: -8,
        balance_db: 0,
      },
      silence: {
        threshold_dbfs: -60,
        min_duration_seconds: 0.5,
        is_silent: false,
        leading_seconds: 0,
        trailing_seconds: 0,
        silent_ratio: 0,
        regions: [],
      },
    },
    bands: {},
    timeline: Array.from({ length: seconds - 2 }, (_, i) => ({
      time_seconds: i + 3,
      short_term_lufs: lufs,
    })),
    slices: [{ start_seconds: 0, true_peak_dbtp: -2.5, correlation: 0.6 }],
    sections: [],
    transient_density: 2,
    median_crest_factor_db: 13,
    mono_sum_change_db: -1,
    warnings: [],
  };
}

const chain: ChainStage[] = [
  {
    id: "eq-1",
    stage: "corrective_eq",
    effect: { type: "highpass", enabled: true, frequency_hz: 25, order: 2 } as never,
    reason: "Removes rumble below 25 Hz.",
  },
  {
    id: "lim-1",
    stage: "limiting",
    effect: {
      type: "limiter",
      enabled: true,
      input_gain_db: 3,
      ceiling_db: -1,
      release_ms: 100,
      lookahead_ms: 5,
      oversampling: 4,
    } as never,
    reason: "Holds true peaks at the ceiling.",
  },
];

export class FakeMastering {
  readonly backend = new FakeBackend();
  item: Mastering | null;
  /** Every change request: "METHOD path-after-the-project" and its body. */
  sent: { call: string; body: Record<string, unknown> }[] = [];
  refuse: { status: number; detail: string } | null = null;

  constructor(overrides: Partial<Mastering> | null = {}) {
    this.item = overrides && {
      id: "m1",
      project_id: this.backend.projectId,
      name: "Main mix master",
      status: "ready",
      error: null,
      source_kind: "session",
      source_session_id: SESSION,
      source_render_id: null,
      source_track_id: null,
      source_revision: 3,
      stale: null,
      profile: "balanced",
      reference_file: null,
      revision: 1,
      candidate_count: 0,
      created_at: NOW,
      updated_at: NOW,
      source_info: {
        format: "wav",
        codec: "PCM_24",
        sample_rate: 48000,
        channels: 2,
        bit_depth: 24,
        duration_seconds: 60,
        sha256: "0",
      },
      source_analysis: report(-20),
      controls: {
        loudness: 0,
        warmth: 0,
        brightness: 0,
        bass: 0,
        punch: 0,
        stereo_width: 0,
        dynamics: 0,
        intensity: null,
      },
      reference_options: {
        tonal_intensity: 0.5,
        match_loudness: false,
        match_dynamics: false,
        match_stereo: false,
        max_correction_db: 3,
      },
      config: {
        schema_version: 1,
        profile: "balanced",
        targets: {
          integrated_lufs: -14,
          true_peak_dbtp: -1,
          loudness_tolerance_lu: 0.5,
          max_limiter_reduction_db: 4,
          max_crest_loss_db: 4,
        },
        chain,
      },
      can_undo: false,
      candidates: [],
      ...overrides,
    };
  }

  candidate(extra: Partial<MasteringCandidate> = {}): MasteringCandidate {
    const item = this.item!;
    const made: MasteringCandidate = {
      id: `cand${item.candidates.length + 1}`,
      mastering_id: item.id,
      name: `Balanced ${item.candidates.length + 1}`,
      status: "done",
      stage: null,
      error: null,
      start_seconds: null,
      duration_seconds: null,
      source_revision: 3,
      settings_revision: item.revision,
      outdated: false,
      config: item.config!,
      explanation: "Profile: Balanced.",
      analysis: report(-14),
      evaluation: {
        status: "warning",
        findings: [
          {
            check: "limiting",
            status: "warning",
            message: "The limiter reduced peaks by up to 5.0 dB.",
            measured: 5,
            limit: 4,
          },
        ],
      },
      gain_reduction: [],
      loudness: null,
      finalized_at: null,
      processing_seconds: 1,
      exports: [],
      created_at: `2026-01-01T10:0${item.candidates.length + 1}:00Z`,
      finished_at: NOW,
      ...extra,
    };
    item.candidates.push(made);
    return made;
  }

  install() {
    this.backend.install();
    const rest = globalThis.fetch;
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
      const answer = this.handle(String(input), init);
      return answer ? Promise.resolve(answer) : rest(input, init);
    });
    return this;
  }

  private handle(url: string, init?: RequestInit): Response | null {
    const { pathname } = new URL(url, "http://localhost");
    if (pathname === "/api/mastering/profiles") {
      return Response.json(
        ["balanced", "warm", "reference_match"].map((name) => ({
          name,
          description: `About ${name}`,
          target_lufs: -14,
          true_peak_ceiling_db: -1,
          intensity: 0.6,
          built_in: true,
        })),
      );
    }
    const project = `/api/projects/${this.backend.projectId}`;
    const path = pathname.startsWith(project) ? pathname.slice(project.length) : "";
    if (!/^\/(mastering|references)/.test(path)) return null;
    const method = init?.method ?? "GET";
    if (method !== "GET") {
      const body = typeof init?.body === "string" ? init.body : "{}";
      this.sent.push({ call: `${method} ${path}`, body: JSON.parse(body) as never });
      if (this.refuse) {
        const { status, detail } = this.refuse;
        this.refuse = null;
        return Response.json({ detail }, { status });
      }
      if (path.endsWith("/candidates")) return Response.json(this.candidate(), { status: 202 });
      this.item ??= new FakeMastering().item!;
      this.item = { ...this.item, revision: this.item.revision + 1 };
      return Response.json(this.item);
    }
    if (path.endsWith("/waveform")) {
      const flat = [[0, 0]];
      return Response.json({
        sample_rate: 48000,
        frames: 100,
        channels: 1,
        buckets: 2,
        min: flat,
        max: flat,
      });
    }
    if (path.endsWith("/file")) return new Response("audio");
    if (path === "/references") return Response.json([]);
    if (path === "/mastering") return Response.json(this.item ? [this.item] : []);
    return Response.json(this.item);
  }
}
