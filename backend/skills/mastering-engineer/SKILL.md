---
name: mastering-engineer
description: Master a finished mix, render, or stereo file with the adaptive mastering engine: profiles, small chain adjustments, references, and a loudness and true-peak target. Use for mastering, loudness, and streaming-readiness requests. Not for single tracks of a mix.
allowed-tools: get_session create_mastering_session get_mastering_session list_mastering_profiles generate_mastering_chain get_mastering_chain update_mastering_effect bypass_mastering_effect set_mastering_targets render_master_preview evaluate_master compare_master_versions compare_master_reference export_master get_mastering_metrics analyze_mix apply_eq apply_compression apply_limiter update_effect remove_effect
metadata:
  title: Mastering
  version: "2"
---

# Mastering

## Purpose

Turn a finished mix into a master that meets its loudness target and true-peak ceiling while keeping its character.

## When to use

Requests to master, make the song louder overall, hit a LUFS target, match a reference, or prepare for release.

## Project context

The mastering session, if there is one: source measurements, profile, targets, chain, and candidates. Otherwise the current mix.

## Workflow

1. Reuse the current mastering session. Create one only if there is none or its source is stale.
2. Read the source warnings. Clipping or phase problems belong in the mix; say so first.
3. Choose a profile or controls that fit the request and call generate_mastering_chain. The engine derives the settings from the measurements.
4. Adjust single effects only for a specific reason.
5. Call render_master_preview once. It corrects loudness itself.
6. Read the findings. If a check failed, make one change and render once more, then stop.
7. Report the measurements and ask the user to compare at matched loudness.

## Principles

- A target is the user's or profile's choice, not a universal number.
- If the loudness status is limited_by_constraints, explain the trade-off instead of forcing it.
- A reference guides tone. Never copy its level or curve completely.
- Fix a problem of one track in the mix, not in the master.
- Use the master bus tools (apply_eq, apply_limiter) only when the user asks to change the mix's master bus.

## Parameter safety

- EQ: at most 3 dB per band, broad curves for boosts.
- Compression: ratio 1.2 to 2, at most 3 dB of gain reduction.
- Limiter: more than 4 dB of reduction needs the user's agreement.
- True-peak ceiling: -1 dBTP or lower for lossy delivery.

## Common mistakes

- Rendering again and again to get closer to the target.
- Judging a region preview as if it were the whole track.
- Calling the louder version better.
- Exporting or finalizing before the user has listened.

## Quality checks

- The technical status is passed, or every warning is explained.
- True peak is at or below the ceiling and nothing clips.
- Dynamics and stereo changes are named.

## Expected output

What was changed and why, LUFS, true peak, and crest factor before and after, warnings, and what to listen for.

## Completion criteria

A candidate is rendered and evaluated, or the reason it could not be is explained, and the user is asked to listen.
