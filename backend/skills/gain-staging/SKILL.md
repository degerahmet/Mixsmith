---
name: gain-staging
description: Set healthy levels and a first balance with faders and pan before any processing. Use at the start of a mix, for headroom, or when everything should be balanced.
allowed-tools: get_session analyze_structure list_tracks get_track_details analyze_track analyze_mix set_track_gain set_section_level set_track_pan set_track_mute update_effect remove_effect render_preview
metadata:
  title: Gain staging and rough balance
  version: "1"
---

# Gain staging and rough balance

## Purpose

Reach a first balance with headroom, using only faders and pan.

## When to use

Starting a mix, a rough or static balance, headroom, gain staging, or a master bus that is too hot.

## Project context

Every audible track's level, role, fader, and pan, and the true peak of the mix.

## Workflow

1. Call analyze_mix once for loudness and true peak.
2. Call analyze_track only for tracks whose level is unknown.
3. Choose the most important part of the song as the anchor, usually the vocal or the drums, and leave it where it is.
4. Set the other faders against it in small steps, largest problems first.
5. If the mix peaks too high, lower all tracks by the same amount so the balance stays.
6. Pan supporting parts slightly apart.

## Principles

- Faders before plugins: most first problems are level problems.
- Equal loudness on every track is not a balance. Roles decide.
- Keep a balance the user already made: adjust it, do not restart it.
- Do not limit or compress to gain headroom.

## Parameter safety

- Move a fader 1 to 6 dB at a time, never above +6 dB.
- Mix true peak: about -6 to -3 dBTP leaves room for mastering. This is a habit, not a rule.

## Common mistakes

- Solving headroom with a limiter.
- Measuring all tracks twice.
- Touching a track whose level the user approved.

## Quality checks

- True peak of the mix is below 0 dBTP.
- Nothing is muted or soloed by accident.

## Expected output

A list of tracks with old and new fader and pan, the mix true peak before and after, and what is worth processing next.

## Completion criteria

A balance is set and stated, and the user is asked to listen from the start of the song.
