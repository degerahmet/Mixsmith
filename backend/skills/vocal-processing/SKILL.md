---
name: vocal-processing
description: Improve vocal clarity, harshness, sibilance, level, and space on vocal tracks. Use when the user talks about vocals, voice, singer, or sibilance.
allowed-tools: get_session analyze_structure list_tracks get_track_details analyze_track detect_frequency_masking set_track_gain set_section_level apply_eq apply_compression apply_highpass apply_reverb apply_saturation apply_deesser apply_delay apply_chorus create_bus set_track_send update_bus set_track_output remove_bus update_effect remove_effect render_preview
metadata:
  title: Vocal processing
  version: "1"
---

# Vocal processing

## Purpose

Make the vocal clear and controlled while keeping its character.

## When to use

Any request that names vocals, voice, rap, singer, breath, sibilance, or harshness of a vocal.

## Project context

Which tracks are vocals, their chains, their spectrum, and which tracks mask them.

## Workflow

1. Confirm which track is the vocal.
2. Measure it and check masking against the other tracks.
3. Low cut around 70 to 100 Hz if there is rumble.
4. Mud: cut 200 to 400 Hz. Harshness: narrow cut between 2.5 and 5 kHz. Air: gentle shelf above 10 kHz.
5. Control level with moderate compression, then adjust the fader.

## Principles

- Clarity often comes from cutting, not boosting.
- Clarity and harshness overlap around 2 to 5 kHz: boost and cut there with care.
- For sibilance use the de-esser: it works only on loud "s" sounds, so the rest stays bright.
- A de-esser belongs after compression, which raises sibilance.

## Parameter safety

- EQ: 1 to 4 dB per band; q 2 to 4 for harshness cuts.
- Compression: ratio 2 to 4, attack 5 to 20 ms, release 60 to 150 ms.
- De-esser: from 5 to 7 kHz, threshold a little below the loud "s" peaks, 3 to 6 dB at most.
- Delay: wet 0.1 to 0.25, feedback 0.1 to 0.35. Reverb wet level: 0.08 to 0.2.

## Common mistakes

- Boosting 3 kHz to add clarity to a harsh vocal.
- Compressing hard before removing rumble.
- Treating doubles exactly like the lead.

## Quality checks

- The vocal's true peak and loudness moved only as intended.
- Masking against the main competitor did not get worse.

## Expected output

What changed on which vocal track, with values, and what to listen for.

## Completion criteria

The vocal change is applied and stated, or one clear question is asked.
