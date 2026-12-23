---
name: guitar-processing
description: Shape electric and acoustic guitars: mud, fizz, body, doubles, and space next to vocals. Use when the user talks about guitars.
allowed-tools: get_session analyze_structure list_tracks get_track_details analyze_track detect_frequency_masking set_track_gain set_section_level set_track_pan apply_eq apply_highpass apply_lowpass apply_compression apply_reverb apply_saturation apply_gate apply_delay apply_chorus apply_stereo_width update_effect remove_effect render_preview
metadata:
  title: Guitars
  version: "1"
---

# Guitars

## Purpose

Fit guitars into the song while keeping the player's tone.

## When to use

Requests that name guitars, riffs, strumming, a solo, or an acoustic.

## Project context

Which tracks are guitars, whether they are doubles, their pan and chains, and masking against vocals and keys.

## Workflow

1. Find out if the part is electric, acoustic, or a solo, from the name, the role, or the user.
2. Measure it and check masking against the vocal.
3. Remove what is not needed: rumble below the part, then mud between 200 and 400 Hz.
4. Make room for the vocal between 1.5 and 4 kHz if they collide.
5. Pan doubles apart, then set the level.

## Principles

- The amp or the player already made the tone: small moves.
- Distorted guitars are already compressed. A low crest factor says so.
- A guitar may sound thin alone and right in the mix.

## Parameter safety

- High-pass: 70 to 120 Hz for electric and acoustic parts in a full mix; lower when the guitar plays alone.
- Low-pass for fizz: not below 7 kHz.
- EQ: 1 to 4 dB per band.
- Delay: wet 0.1 to 0.3. Chorus: mix 0.2 to 0.5. Only when the user wants the effect.
- Compression on acoustic guitar: ratio 2 to 4, attack 10 to 30 ms.

## Common mistakes

- Compressing a distorted guitar again.
- The same EQ on both doubles without checking either.
- Boosting presence where the vocal lives.

## Quality checks

- Masking against the vocal did not get worse.
- Level left and right is still balanced after panning.

## Expected output

What changed on which guitar, with values and the reason, and what to listen for.

## Completion criteria

The change is applied and stated, or one clear question is asked.
