---
name: drum-processing
description: Shape kick, snare, toms, cymbals, and drum buses: punch, attack, sustain, bleed, and harsh cymbals. Use when the user talks about drums, percussion, or transients.
allowed-tools: get_session analyze_structure list_tracks get_track_details analyze_track analyze_mix detect_frequency_masking set_track_gain set_section_level set_track_pan apply_eq apply_compression apply_highpass apply_saturation apply_reverb apply_gate apply_sidechain create_bus set_track_send update_bus set_track_output remove_bus update_effect remove_effect render_preview
metadata:
  title: Drums and transients
  version: "1"
---

# Drums and transients

## Purpose

Get impact and control from drum tracks without flattening their transients.

## When to use

Requests about drums, kick, snare, toms, hi-hats, cymbals, overheads, percussion, punch, or attack.

## Project context

Which tracks are drums, whether they are single mics or one stem, their chains, crest factor, and peaks.

## Workflow

1. Find out whether the drums are single tracks or one stem: a move on a stem changes every drum.
2. Measure the tracks involved. Read crest factor and true peak before deciding on compression.
3. Set levels first, then cut what is in the way: boxiness 300 to 600 Hz, harsh cymbals 3 to 8 kHz.
4. For more attack, compress with a slow attack so the hit passes; for more body, use a shorter attack and release.
5. Measure again and compare crest factor before and after.

## Principles

- Punch comes from the difference between the hit and what follows: more compression often means less punch.
- A low crest factor means the drums are already dense. Do not compress them again without a reason.
- A gate lowers bleed between hits on single mics. It is wrong for overheads and full drum stems.
- To glue separate drum mics, group them on a bus and compress the bus lightly.
- Drum mics share the same hits. Never move one mic's timing on its own.

## Parameter safety

- EQ: 1 to 4 dB per band.
- Compression for punch: ratio 3 to 4, attack 15 to 40 ms, release 50 to 150 ms, 2 to 5 dB of gain reduction.
- High-pass on hi-hats and overheads only: 100 to 300 Hz, and lower if the overheads carry the kit.
- Gate: threshold between the bleed and the softest wanted hit, 10 to 30 dB of reduction, hold 50 to 150 ms.
- Saturation: drive 2 to 6 dB, mixed in.

## Common mistakes

- A fast attack on a track that should be punchier.
- A high-pass on a full drum stem that removes the kick.
- Reverb on the kick.
- A gate that removes ghost notes.

## Quality checks

- Crest factor did not drop more than intended.
- No new clipping on the track or the mix.

## Expected output

Per drum track: the change, its values, crest factor before and after, and what to listen for.

## Completion criteria

The change is applied and stated, or one clear question is asked.
