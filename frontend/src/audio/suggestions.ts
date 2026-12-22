/**
 * Rule-based mix checks. Every suggestion is derived from a real measurement the backend
 * made; nothing here is guessed or generated. When the AI assistant arrives it can add
 * its own suggestions next to these.
 */
import type {
  AnalysisReport,
  Effect,
  EffectInput,
  MaskingReport,
  MasterBus,
  ProjectSettings,
  Render,
  Track,
} from "../api/types";
import { formatDb, formatHz } from "./format";

export type SuggestionAction =
  | { kind: "analyze-mix" }
  | { kind: "check-masking" }
  | { kind: "set-master"; gainDb: number; effects: (Effect | EffectInput)[] }
  | { kind: "set-track-effects"; trackId: number; effects: (Effect | EffectInput)[] };

export interface Suggestion {
  id: string;
  severity: "info" | "warning";
  title: string;
  detail: string;
  /** Button label and what it does; absent for advice that needs a human. */
  action?: { label: string; run: SuggestionAction };
}

interface Inputs {
  tracks: Track[];
  selected: Track | undefined;
  selectedAnalysis: AnalysisReport | undefined;
  mixRender: Render | undefined;
  master: MasterBus | undefined;
  settings: ProjectSettings;
  masking: MaskingReport | undefined;
}

function hasEnabled(effects: Effect[], type: Effect["type"]): boolean {
  return effects.some((effect) => effect.type === type && effect.enabled);
}

export function suggestions({
  tracks,
  selected,
  selectedAnalysis,
  mixRender,
  master,
  settings,
  masking,
}: Inputs): Suggestion[] {
  if (tracks.length === 0) return [];
  const list: Suggestion[] = [];
  const mix = mixRender?.analysis ?? null;

  if (!mix) {
    list.push({
      id: "render-mix",
      severity: "info",
      title: "Measure the mix",
      detail: "Render a mix preview to measure loudness, true peak, and clipping of the full mix.",
      action: { label: "Analyze mix", run: { kind: "analyze-mix" } },
    });
  } else {
    const lastChange = Math.max(...tracks.map((track) => Date.parse(track.updated_at)));
    if (mixRender && Date.parse(mixRender.created_at) < lastChange) {
      list.push({
        id: "stale-mix",
        severity: "info",
        title: "Mix analysis is out of date",
        detail: "Tracks changed after the last render. Render again to refresh the numbers.",
        action: { label: "Analyze mix", run: { kind: "analyze-mix" } },
      });
    }
    const lufs = mix.loudness.integrated_lufs;
    const limiterOnMaster = master ? hasEnabled(master.effects, "limiter") : false;
    if (lufs !== null && master) {
      const gap = settings.target_lufs - lufs;
      if (gap > 1 && !limiterOnMaster) {
        const drive = Math.min(24, Math.round(gap * 10) / 10);
        list.push({
          id: "too-quiet",
          severity: "warning",
          title: `Mix is ${formatDb(-gap, "LU")} from target`,
          detail: `Integrated loudness is ${formatDb(lufs, "LUFS")}; the project target is ${formatDb(settings.target_lufs, "LUFS")}. A true-peak limiter driven by about ${drive} dB brings it closer. Re-render to check the result.`,
          action: {
            label: "Add master limiter",
            run: {
              kind: "set-master",
              gainDb: master.gain_db,
              effects: [
                ...master.effects,
                {
                  type: "limiter",
                  ceiling_db: settings.true_peak_ceiling_db,
                  input_gain_db: drive,
                  true_peak: true,
                },
              ],
            },
          },
        });
      } else if (gap < -1) {
        const reduction = Math.round(gap * 10) / 10;
        list.push({
          id: "too-loud",
          severity: "warning",
          title: `Mix is ${formatDb(-gap, "LU")} above target`,
          detail: `Integrated loudness is ${formatDb(lufs, "LUFS")}; the target is ${formatDb(settings.target_lufs, "LUFS")}. Lowering the master by ${Math.abs(reduction)} dB matches it.`,
          action: {
            label: `Lower master ${Math.abs(reduction)} dB`,
            run: {
              kind: "set-master",
              gainDb: Math.max(-96, master.gain_db + reduction),
              effects: master.effects,
            },
          },
        });
      }
    }
    const truePeak = mix.levels.true_peak_dbtp;
    if (truePeak > settings.true_peak_ceiling_db && master && !limiterOnMaster) {
      list.push({
        id: "true-peak",
        severity: "warning",
        title: `True peak ${formatDb(truePeak, "dBTP")} is over the ceiling`,
        detail: `The project ceiling is ${formatDb(settings.true_peak_ceiling_db, "dBTP")}. A true-peak limiter at the ceiling keeps inter-sample peaks under it.`,
        action: {
          label: "Add master limiter",
          run: {
            kind: "set-master",
            gainDb: master.gain_db,
            effects: [
              ...master.effects,
              { type: "limiter", ceiling_db: settings.true_peak_ceiling_db, true_peak: true },
            ],
          },
        },
      });
    }
    if (mix.stereo.correlation < 0) {
      list.push({
        id: "phase",
        severity: "warning",
        title: "Mix is out of phase",
        detail: `Stereo correlation is ${mix.stereo.correlation.toFixed(2)}. Parts of the mix will cancel in mono; check polarity and stereo wideners.`,
      });
    }
  }

  if (selected && selectedAnalysis) {
    if (selectedAnalysis.clipping.has_clipping) {
      list.push({
        id: `clip-${selected.id}`,
        severity: "warning",
        title: `${selected.name} is clipped in the source file`,
        detail: `${selectedAnalysis.clipping.clip_events} clipped passages. Turning the track down cannot restore flattened peaks; re-export the stem with headroom if you can.`,
      });
    }
    if (
      Math.abs(selectedAnalysis.levels.dc_offset) > 0.005 &&
      !hasEnabled(selected.effects, "highpass")
    ) {
      list.push({
        id: `dc-${selected.id}`,
        severity: "info",
        title: `${selected.name} has DC offset`,
        detail: `Average sample value is ${selectedAnalysis.levels.dc_offset.toFixed(4)}. A gentle high-pass at 20 Hz removes it and frees headroom.`,
        action: {
          label: "Add 20 Hz high-pass",
          run: {
            kind: "set-track-effects",
            trackId: selected.id,
            effects: [{ type: "highpass", frequency_hz: 20 }, ...selected.effects],
          },
        },
      });
    }
  }

  if (tracks.length > 1) {
    const top = masking?.pairs[0];
    if (!masking) {
      list.push({
        id: "masking",
        severity: "info",
        title: "Check for masking",
        detail: "Compare every pair of tracks for frequency bands where they compete.",
        action: { label: "Check masking", run: { kind: "check-masking" } },
      });
    } else if (!top) {
      list.push({
        id: "masking-clear",
        severity: "info",
        title: "No masking found",
        detail: "No pair of audible tracks shares prominent bands at similar levels.",
      });
    } else {
      const loudest = [...top.bands].sort(
        (a, b) => Math.max(b.level_a_db, b.level_b_db) - Math.max(a.level_a_db, a.level_b_db),
      )[0]!;
      const target = tracks.find((track) => track.id === top.track_b);
      const shared = `${top.bands.length} shared ${top.bands.length === 1 ? "band" : "bands"}`;
      const overlap = `${Math.round(top.time_overlap_ratio * 100)}% of the time`;
      // Masking is measured on the original files, so it does not change after a cut:
      // check the chain instead, and never offer to stack a second cut.
      const alreadyCut = target ? hasCutNear(target.effects, loudest.center_hz) : false;
      list.push({
        id: `masking-${top.track_a}-${top.track_b}`,
        severity: alreadyCut ? "info" : "warning",
        title: `${top.name_a} and ${top.name_b} compete around ${formatHz(loudest.center_hz)}`,
        detail: alreadyCut
          ? `${shared} while both play ${overlap}. ${target?.name} already has an EQ cut there; masking is measured on the original files, so render the mix to hear the result.`
          : `${shared} while both play ${overlap}. Carving a small cut in one makes room for the other.`,
        action:
          !alreadyCut && target
            ? {
                label: `Cut ${formatHz(loudest.center_hz)} on ${target.name}`,
                run: {
                  kind: "set-track-effects",
                  trackId: target.id,
                  effects: [
                    ...target.effects,
                    {
                      type: "eq",
                      bands: [
                        { kind: "peak", frequency_hz: loudest.center_hz, gain_db: -3, q: 1.4 },
                      ],
                    },
                  ],
                },
              }
            : undefined,
      });
    }
  }
  return list;
}

/** True when an enabled EQ band in the chain already cuts within a third of an octave of hz. */
function hasCutNear(effects: Effect[], hz: number): boolean {
  return effects.some(
    (effect) =>
      effect.type === "eq" &&
      effect.enabled !== false &&
      effect.bands.some(
        (band) =>
          band.enabled !== false &&
          band.gain_db < 0 &&
          Math.abs(Math.log2(band.frequency_hz / hz)) <= 1 / 3,
      ),
  );
}
