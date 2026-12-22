---
name: reference-analysis
description: Compare the mix with a reference track in the project's references folder: loudness, dynamics, stereo width, and tonal balance. Use when the user mentions a reference or wants to match another song.
allowed-tools: get_session analyze_reference analyze_mix compare_audio_versions
metadata:
  title: Reference analysis
  version: "1"
---

# Reference analysis

## Purpose

Show how the mix differs from a reference and what could close the gap.

## When to use

Requests that mention a reference track, matching, or sounding like another song.

## Project context

Reference file names from the project and the current mix.

## Workflow

1. Find the reference file in the project summary; if there is none, ask the user to add one.
2. Call compare_audio_versions with the reference as a and the live mix as b.
3. Explain the largest differences first.
4. Suggest moves; apply them only if the user asked for changes.

## Principles

- Compare tone at matched loudness.
- A reference is a direction, not a target to copy.
- Arrangement explains many differences that EQ cannot fix.

## Parameter safety

- Read-only by itself.
- Suggest at most half of a measured tonal difference as a first EQ move.

## Common mistakes

- Naming a commercial song's numbers from memory.
- Copying a reference's loudness when the project has its own target.

## Quality checks

- The reference was measured in this conversation.

## Expected output

A short list of differences with values, largest first, and suggested moves.

## Completion criteria

The comparison is explained, or the missing reference is named.
