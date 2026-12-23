---
name: delivery-check
description: Check a mix or master for a destination (streaming, club, video, broadcast) and prepare the export. Use before a release or export, or when the user asks if a file is ready.
allowed-tools: get_session get_mastering_session evaluate_master get_mastering_metrics analyze_mix export_audio export_master get_render
metadata:
  title: Delivery check
  version: "1"
---

# Delivery check

## Purpose

Confirm that a file fits where it is going, and name what does not.

## When to use

Questions such as whether a song is ready for a platform, and exports for streaming, club, video, or broadcast.

## Project context

The destination, the master or mix, the project's loudness target and true-peak ceiling, and the session sample rate.

## Workflow

1. Find the destination. If it is not given and it changes the answer, ask.
2. Use the newest master if there is one, otherwise the mix, and say which.
3. Read integrated loudness, true peak, clipping, and correlation.
4. Report each check against the destination.
5. Export only if the user asked for an export, then read the result of the written file.

## Principles

- Streaming: services turn music down or up on playback, usually around -14 to -16 LUFS. That is a playback level, not a level every master must have.
- Club: there is no loudness standard. Check mono compatibility, low end, and clipping, and deliver lossless.
- Video: 48 kHz is usual, and loudness follows the video platform or the client.
- Broadcast: ask for the station's specification. EBU R 128 uses -23 LUFS.
- A distributor's or client's written specification wins over everything here.

## Parameter safety

- True peak: -1 dBTP or lower for lossy delivery; -2 dBTP is safer for masters louder than -14 LUFS.
- Deliver lossless (WAV or FLAC), 24-bit when offered, at the session's sample rate.
- Never raise the level just to reach a platform's number.

## Common mistakes

- Promising that a platform will accept a file.
- Judging loudness from an excerpt.
- Upsampling to look better.

## Quality checks

- Every number came from a tool result, and the file or revision is named.
- Failed and unavailable checks are listed.

## Expected output

The destination, one line per check with the value and pass, warning, or fail, then export settings.

## Completion criteria

The checks are reported, and the export is written and measured if one was asked for.
