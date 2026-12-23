---
name: keys-synths
description: Shape piano, organ, pads, and synths: width, density, harshness, and space next to vocals and guitars. Use when the user talks about keys, piano, pads, or synths.
allowed-tools: get_session analyze_structure list_tracks get_track_details analyze_track detect_frequency_masking set_track_gain set_section_level set_track_pan apply_eq apply_highpass apply_lowpass apply_compression apply_reverb apply_saturation apply_delay apply_chorus apply_stereo_width update_effect remove_effect render_preview
metadata:
  title: Keys and synths
  version: "1"
---

# Keys and synths

## Purpose

Keep keys and synths full where the song needs them and out of the way elsewhere.

## When to use

Requests that name piano, keys, organ, pads, leads, or synths.

## Project context

Which tracks are keys or synths, their chains and channel counts, and what they mask.

## Workflow

1. Decide the part's job: pad, rhythm, lead, or bass.
2. Measure it and check masking against vocals, guitars, and bass.
3. Pads: high-pass and cut the busiest band. Leads: set the level first.
4. Soften harsh synths with a small cut between 2.5 and 6 kHz or a gentle low-pass.
5. Set space with pan and reverb last.

## Principles

- Many synth sounds already include reverb and width. Measure and ask before adding more.
- Pads fill gaps: lower is often clearer.
- Piano dynamics are part of the performance.

## Parameter safety

- High-pass for pads: 100 to 250 Hz, only if a bass part covers the lows.
- EQ: 1 to 4 dB per band.
- Piano compression: ratio 1.5 to 3, 1 to 3 dB of gain reduction.
- Delay: wet 0.1 to 0.3. Chorus: mix 0.2 to 0.5. Only when the user wants the effect.
- Reverb wet level: 0.05 to 0.2.

## Common mistakes

- High-passing a synth that plays the bass line.
- Reverb on a pad that is already wet.
- Boosting a lead instead of lowering what covers it.

## Quality checks

- Low end did not disappear if this part carried it.
- Masking against the main part did not get worse.

## Expected output

What changed on which part, with values and the reason, and what to listen for.

## Completion criteria

The change is applied and stated, or one clear question is asked.
