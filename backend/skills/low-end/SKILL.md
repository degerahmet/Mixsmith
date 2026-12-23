---
name: low-end
description: Control bass, sub, and the relation between kick and bass below about 250 Hz. Use when the user talks about bass, sub, 808, rumble, boom, or low end.
allowed-tools: get_session analyze_structure list_tracks get_track_details analyze_track analyze_mix detect_frequency_masking set_track_gain set_section_level apply_eq apply_compression apply_highpass apply_saturation apply_gate apply_sidechain apply_multiband update_effect remove_effect render_preview
metadata:
  title: Bass and low end
  version: "1"
---

# Bass and low end

## Purpose

Make the low end clear and steady, with room for both kick and bass.

## When to use

Requests about bass, sub, 808, kick against bass, rumble, boom, or a thin or heavy low end.

## Project context

Which tracks carry energy below 250 Hz, their chains, and the masking between kick and bass.

## Workflow

1. Measure the bass and the mix; compare the bands below 250 Hz.
2. If there is a kick, call detect_frequency_masking and look at 40 to 160 Hz.
3. Decide which of the two owns the lowest octave in this song, from the measurement and the user's words.
4. Cut the other one where they collide, then set levels.
5. If they still collide on every hit, duck the bass with a sidechain from the kick.
6. Use compression only if the bass level is uneven. Use light saturation to help it on small speakers.

## Principles

- One element leads each low band. Cutting one is safer than boosting both.
- High-pass tracks that do not need lows, but only when low energy was measured there.
- Small speakers and rooms change the low end a lot: ask the user to check on more than one system.

## Parameter safety

- EQ: 1 to 4 dB per band, q 0.7 to 1.5 for bass.
- High-pass on bass or kick: 20 to 35 Hz at most.
- Sidechain from the kick: 2 to 6 dB at most, release 80 to 200 ms so the bass is back before the next hit.
- Compression: ratio 3 to 5, attack 10 to 40 ms, release 80 to 200 ms.
- Saturation: drive 2 to 6 dB.

## Common mistakes

- Boosting sub that a small speaker cannot play.
- A steep high-pass on the bass itself.
- A deep sidechain that pumps when nobody asked for that sound.
- Fixing a loud bass with EQ when the fader is the problem.

## Quality checks

- Mix headroom did not shrink unless that was asked for.
- Masking between kick and bass is not worse.

## Expected output

The band that changed, on which track, by how much, and what to listen for on small and large speakers.

## Completion criteria

The change is applied and stated, or the missing measurement is named.
