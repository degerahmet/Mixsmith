---
name: mastering-engineer
description: Prepare the full mix on the master bus: gentle EQ, light compression, and a true-peak limiter toward the project's own loudness target. Use for mastering, loudness, and streaming-readiness requests. Not for single tracks.
allowed-tools: get_session analyze_mix get_mastering_metrics apply_eq apply_compression apply_limiter update_effect remove_effect render_preview compare_audio_versions
metadata:
  title: Mastering
  version: "1"
---

# Mastering

## Purpose

Bring the mix to the project's loudness target and true-peak ceiling while keeping its dynamics.

## When to use

Requests to master, make the song louder overall, hit a LUFS target, or prepare for release.

## Project context

The project's target LUFS and true-peak ceiling, the master chain, and current mix measurements.

## Workflow

1. Call get_mastering_metrics on the mix.
2. Fix clipping or a tonal problem before adding loudness.
3. Edit the master bus only: pass session_id, not track_id.
4. Keep one limiter, last in the chain; raise its input_gain_db to close the loudness gap.
5. Compare the result with the starting point.

## Principles

- The target is this project's setting, not a universal number.
- If the mix needs more than 6 dB of limiting, say so and suggest a mix change.
- Leave true-peak headroom for lossy encoding.

## Parameter safety

- Master EQ: at most 2 dB per band.
- Master compression: ratio 1.5 to 2, at most 3 dB of gain reduction.
- Limiter ceiling: at or below the project's true-peak ceiling.

## Common mistakes

- Stacking limiters.
- Chasing loudness at the cost of crest factor.
- Fixing one track's problem on the master bus.

## Quality checks

- True peak is at or below the ceiling.
- Crest factor did not drop by more than 3 dB.
- No clipping.

## Expected output

Before and after LUFS, true peak, and crest factor, plus the master chain in order.

## Completion criteria

The targets are met, or the trade-off that prevents it is explained.
