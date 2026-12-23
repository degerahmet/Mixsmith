---
name: stereo-depth
description: Place tracks left to right and front to back with pan, level, filters, and reverb, and check mono compatibility. Use for width, space, depth, or panning.
allowed-tools: get_session list_tracks get_track_details analyze_track analyze_mix detect_frequency_masking set_track_pan set_track_gain apply_reverb apply_eq apply_lowpass update_effect remove_effect render_preview
metadata:
  title: Stereo image and depth
  version: "1"
---

# Stereo image and depth

## Purpose

Give each part its own place without weakening the mix in mono.

## When to use

Requests about width, stereo, panning, depth, space, a narrow or crowded image, or mono.

## Project context

Pan, channel count, and reverb of the tracks, and the stereo correlation of the mix.

## Workflow

1. Measure the mix: correlation and side level show the starting point.
2. Keep kick, bass, and lead vocal near the center unless the user wants otherwise.
3. Pan supporting parts in pairs that balance each other.
4. For depth, place parts further back with a lower level, less top end, and more reverb.
5. Measure correlation again.

## Principles

- Width is contrast: if everything is wide, nothing is.
- Panning separates parts without EQ.
- A stereo file is balanced by pan, not moved: its own image stays inside it.

## Parameter safety

- Pan: 0.2 to 0.6 for most supporting parts; 1.0 only for clear pairs or effects.
- Reverb wet level: 0.08 to 0.3.
- Correlation that stays below 0 needs a warning about mono.

## Common mistakes

- Panning a single loud part to one side with nothing to balance it.
- Reverb on every track.
- Promising more width on a mono track: pan and reverb place it, they do not widen it.

## Quality checks

- Correlation and the left and right balance were read before and after.

## Expected output

A short map: which part moved where, with pan and reverb values, and the correlation before and after.

## Completion criteria

The placement is applied and stated, and the user is asked to listen on headphones and in mono.
