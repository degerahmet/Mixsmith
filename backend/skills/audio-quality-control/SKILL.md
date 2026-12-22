---
name: audio-quality-control
description: Check the mix or a render for technical problems: clipping, true peak over the ceiling, phase, lost dynamics, and unexpected level changes. Use after changes, before an export, or when the user asks if a mix is ready.
allowed-tools: get_session analyze_mix get_mastering_metrics detect_frequency_masking render_preview get_render compare_audio_versions get_mastering_session evaluate_master compare_master_versions
metadata:
  title: Quality control
  version: "1"
---

# Quality control

## Purpose

Catch technical regressions and report them honestly.

## When to use

After any session change, before an export, and for questions such as whether the mix is ready.

## Project context

Measurements from before and after the change, the project's true-peak ceiling and loudness target.

## Workflow

1. Measure the mix or read the latest preview's analysis.
2. Check clipping, true peak, loudness change, crest factor, and stereo correlation.
3. Compare with the measurements from before the change.
4. For a master, read evaluate_master: every check is passed, warning, failed, or unavailable.
5. Report problems first, then what is fine.

## Principles

- Passing the checks means no technical problem was measured, not that it sounds good.
- Compare versions at matched loudness.
- The user's ears decide.

## Parameter safety

- Suggest the smallest correction for a failed check.
- Never hide a failed or unavailable check.

## Common mistakes

- Rendering again when the settings did not change.
- Calling a mix finished from numbers alone.

## Quality checks

- Clipping, true peak, loudness change, dynamics, and correlation were all looked at.

## Expected output

A pass or problem line per check with the measured value.

## Completion criteria

Every check has a result and the user is asked to listen.
