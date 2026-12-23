---
name: stereo-depth
description: Place tracks left to right and front to back with pan, level, filters, and reverb, and check mono compatibility. Use for width, space, depth, or panning.
allowed-tools: get_session list_tracks get_track_details analyze_track analyze_mix detect_frequency_masking set_track_pan set_track_gain apply_reverb apply_eq apply_lowpass apply_stereo_width apply_delay apply_chorus create_bus set_track_send update_bus set_track_output remove_bus update_effect remove_effect render_preview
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
- One shared reverb on an effect bus puts parts in the same room; the send level sets the distance.
- A stereo file is balanced by pan, not moved: its own image stays inside it.

## Parameter safety

- Pan: 0.2 to 0.6 for most supporting parts; 1.0 only for clear pairs or effects.
- Stereo width: 0.7 to 1.3, and center the lows below 100 to 150 Hz.
- Reverb wet level: 0.08 to 0.3. Delay wet: 0.1 to 0.25; ping-pong for width.
- Correlation that stays below 0 needs a warning about mono.

## Common mistakes

- Panning a single loud part to one side with nothing to balance it.
- Reverb on every track.
- Using stereo width on a mono track: it does nothing. A ping-pong delay or a wide chorus makes a mono track stereo.

## Quality checks

- Correlation and the left and right balance were read before and after.

## Expected output

A short map: which part moved where, with pan and reverb values, and the correlation before and after.

## Completion criteria

The placement is applied and stated, and the user is asked to listen on headphones and in mono.
