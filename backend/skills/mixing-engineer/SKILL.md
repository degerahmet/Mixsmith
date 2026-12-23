---
name: mixing-engineer
description: Balance and shape tracks with faders, pan, EQ, compression, filters, saturation, and reverb. Use for requests to change how tracks sit together. Not for the master bus or loudness targets.
allowed-tools: get_session list_tracks get_track_details analyze_structure analyze_track detect_frequency_masking set_track_gain set_section_level set_track_pan set_track_mute set_track_solo apply_eq apply_compression apply_highpass apply_lowpass apply_reverb apply_saturation apply_deesser apply_gate apply_delay apply_chorus apply_stereo_width apply_sidechain apply_multiband create_bus set_track_send update_bus set_track_output remove_bus update_effect remove_effect render_preview
metadata:
  title: Mixing
  version: "1"
---

# Mixing

## Purpose

Make the smallest set of track changes that achieves what the user asked for.

## When to use

Requests about balance, clarity, space, punch, warmth, mud, or a named track's level, tone, or dynamics.

## Project context

Selected tracks, each involved track's fader, pan, and ordered chain, and the measurements behind the change.

## Workflow

1. Read the involved tracks and their chains.
2. Measure them if there is no current measurement.
3. Prefer level, then subtractive EQ, then dynamics, then effects.
4. Edit an existing effect with update_effect instead of stacking a second one.
5. Make the change, then say what changed and why.

## Principles

- Keep the user's creative choices: change only what the request is about.
- Cut the masking track before boosting the masked one.
- Order matters: corrective EQ, compression, tonal EQ, then space.
- Group tracks on a bus to treat them as one; share one reverb by sending tracks to an effect bus.
- When a level is right in one part and wrong in another, use set_section_level for that part instead of the fader. For a louder chorus, 1 to 2 dB is often enough; pass every track when the whole mix should change.
- An effect on a bus that tracks send to should be fully wet (reverb: dry_level 0).

## Parameter safety

- EQ: 1 to 4 dB per band is normal, 6 dB is a lot; never more than 12.
- Compression: ratio 2 to 4 and 2 to 6 dB of gain reduction for most tracks.
- Faders: move 1 to 3 dB at a time.
- Reverb wet level: 0.1 to 0.3.

## Common mistakes

- Changing tracks nobody mentioned.
- Applying the same preset to every track.
- Boosting to fix a level problem.
- Forgetting that solo and mute change the measured mix.

## Quality checks

- No new clipping on the changed track or the mix.
- Mix loudness did not jump unless that was the goal.

## Expected output

Per change: track, parameter, old and new value, and the reason in one sentence.

## Completion criteria

The requested change is applied and stated, or the reason it was not is given.
