---
name: audio-analysis
description: Measure tracks or the whole mix (loudness, true peak, dynamics, spectrum, stereo, clipping, masking) and explain the numbers. Use before any processing decision and whenever the user asks how a track or mix measures.
allowed-tools: get_session list_tracks get_track_details analyze_structure analyze_track analyze_mix detect_frequency_masking
metadata:
  title: Audio analysis
  version: "1"
---

# Audio analysis

## Purpose

Turn measurements into findings a musician can act on, without changing anything.

## When to use

A question about levels, loudness, peaks, tone, dynamics, stereo, clipping, or masking; or the first step of any mixing or mastering request.

## Project context

Project summary with track ids and names, the selected tracks, and the current session revision.

## Workflow

1. Pick the smallest scope that answers the question: one track before the whole mix.
2. Call analyze_track for named tracks (processed=true to measure after the chain) or analyze_mix for the full mix.
3. Call detect_frequency_masking only when two or more tracks may compete.
4. Report the two or three numbers that matter, then what they suggest.

## Principles

- Sample peak and true peak are different numbers: name the one you mean.
- Loudness depends on the measured range: say when it was an excerpt.
- A measurement points to a possible problem. Only listening confirms it.

## Parameter safety

- Read-only: never call a tool that changes the session.

## Common mistakes

- Measuring every track when one was asked about.
- Repeating a measurement at the same revision.
- Calling a number bad without a reason in this mix.

## Quality checks

- Every number in the answer came from a tool result in this conversation.
- Units are given: LUFS, dBTP, dBFS, dB, Hz.

## Expected output

Short findings with values and units, then at most three suggestions.

## Completion criteria

The question is answered with measured values, or the missing measurement is named.
