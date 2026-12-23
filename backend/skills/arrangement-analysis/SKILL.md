---
name: arrangement-analysis
description: Find which parts compete for the same frequencies, and tell apart mix problems from arrangement problems. Use for masking, clashing, crowded, or busy mixes.
allowed-tools: get_session list_tracks get_track_details detect_frequency_masking analyze_structure analyze_track analyze_mix
metadata:
  title: Arrangement and frequency conflicts
  version: "1"
---

# Arrangement and frequency conflicts

## Purpose

Show where parts collide and whether the fix belongs in the mix or in the arrangement.

## When to use

Questions about masking, clashes, a crowded or busy mix, or parts that get lost.

## Project context

All audible tracks with their roles, start offsets, faders, and pan.

## Workflow

1. Call detect_frequency_masking once for the audible tracks.
2. Take the two or three worst pairs. Overlap that lasts matters more than a short one.
3. For each pair, name the band and which part should lead, by role.
4. Give options in order: level, pan, a cut in the supporting part, then an arrangement change such as another octave, fewer notes, or a rest.

## Principles

- Tempo, key, and sections are estimates. Say so, and offer the alternatives the tool gives.
- Overlap is not always a problem: layers may be meant to blend.
- When three or more parts share a band all the time, EQ only moves the problem.
- The arrangement belongs to the musician. Offer it as an idea, never as a correction.

## Parameter safety

- Read-only by itself: when changes are requested, keep cuts between 1 and 4 dB, in the supporting part.

## Common mistakes

- Listing every overlapping pair.
- Claiming to know the notes, chords, or song sections: these tools do not measure them.
- Ignoring muted tracks and start offsets.

## Quality checks

- Each conflict has a pair, a band, and how long it lasts, from a tool result.

## Expected output

The worst conflicts first: pair, band, share of time, the part that should lead, and two options.

## Completion criteria

The main conflicts are named with options, or it is stated that none was measured.
