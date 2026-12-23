---
name: backing-vocals
description: Blend backing vocals, harmonies, doubles, and ad-libs behind the lead with level, pan, filters, and space. Use when the user names backing vocals or harmonies.
allowed-tools: get_session analyze_structure list_tracks get_track_details analyze_track detect_frequency_masking set_track_gain set_section_level set_track_pan apply_highpass apply_eq apply_compression apply_lowpass apply_reverb apply_deesser apply_delay apply_chorus create_bus set_track_send update_bus set_track_output remove_bus update_effect remove_effect render_preview
metadata:
  title: Backing vocals
  version: "1"
---

# Backing vocals

## Purpose

Support the lead vocal without competing with it.

## When to use

Requests that name backing or background vocals, harmonies, doubles, choir, or ad-libs.

## Project context

Which track is the lead and which are backing, their levels, pan, chains, and masking.

## Workflow

1. Confirm the lead and the backing tracks. If it is unclear, ask.
2. Measure both and check masking.
3. Set the backing level against the lead first.
4. High-pass and cut presence between 2 and 5 kHz so words stay with the lead.
5. Even out the level with compression, pan in pairs, and add more space than on the lead.

## Principles

- The lead stays as it is unless the user asks.
- Several backing tracks are easier to hold together on one bus than one by one.
- Doubles stay tight to the lead; harmonies can be wide.
- Backing vocals usually need less top end than the lead.

## Parameter safety

- High-pass: 120 to 250 Hz.
- EQ: 1 to 5 dB cuts.
- Compression: ratio 3 to 6, 3 to 8 dB of gain reduction.
- De-esser: 3 to 8 dB at most; more than on the lead is normal.
- Chorus: mix 0.1 to 0.3 for a wider blend. Reverb wet level: 0.1 to 0.3.

## Common mistakes

- Copying the lead's chain to every backing track.
- Boosting air on every layer, which adds up to sibilance.
- Panning a single harmony hard to one side.

## Quality checks

- Masking of the lead did not get worse.
- The lead's fader and chain did not change.

## Expected output

Per backing track: level against the lead, pan, and chain changes, and what to listen for.

## Completion criteria

The blend is applied and stated, or the question about lead and backing is asked.
