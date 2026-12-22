# Mastering engine

Mixsmith masters a stereo mix, a finished render, or an imported file. Everything is
computed by the audio engine on your computer. A language model is never needed, and one
that is used only calls the same functions you can reach from the page.

| Part | Where |
| --- | --- |
| Measurements | `backend/app/audio/premaster.py` |
| Profiles, chain, loudness control, evaluation | `backend/app/audio/mastering.py` |
| Effects | `backend/app/audio/effects.py`, `dsp.py` |
| Sessions, queue, files, exports | `backend/app/services/masters.py` |
| Custom profiles, references | `services/mastering_profiles.py`, `services/references.py` |
| API | `backend/app/api/mastering.py` |
| Assistant and MCP tools | `backend/app/tools/mastering.py`, see [mastering-tools.md](mastering-tools.md) |
| Page | `frontend/src/components/mastering/` |

## How a master is made

1. **Freeze the source.** A mastering session stores a copy of the mixdown (or points to the
   render or original) with its SHA-256 and the mix's revision. The source is only read.
2. **Measure it** once, and cache the report.
3. **Build a chain** from the measurements, a [profile](mastering-profiles.md), the sound
   controls, and an optional [reference](reference-mastering.md). Stages the source does not
   need are left out, and each stage says why it is there.
4. **Render a candidate.** The chain runs once, then the final limiter's input gain is
   adjusted to reach the loudness target, in at most three passes.
5. **[Evaluate](mastering-evaluation.md)** the written file.
6. **Listen, compare, change, repeat.** Every candidate keeps its exact settings.
7. **[Export](audio-export.md)** a delivery file.

The same source and settings always give the same samples.

## Manual, automatic, reference, and assisted

These are not separate engines. Automatic mastering generates the chain; manual mastering
edits it (add, change, bypass, reorder, reset, undo); reference mastering generates it with a
comparison track; the assistant does any of these through tools.

Changing a profile, a sound control, or a reference option generates the chain again and
replaces edits made by hand. **Undo** restores them (the last 50 changes are kept). Changing a
target does not touch the effects.

## Measurements

| Value | Method |
| --- | --- |
| Integrated and momentary loudness | ITU-R BS.1770 K-weighting with gating (pyloudnorm) |
| Short-term loudness | 3 second windows, at most 600 points; each time is the window's end |
| Loudness range | EBU Tech 3342 style percentiles of gated short-term loudness |
| Sample peak | Highest absolute sample |
| True peak | Highest sample after 4x oversampling (2x from 96 kHz, 1x from 192 kHz) |
| PLR | True peak minus integrated loudness |
| Crest factor | Peak minus RMS; the "typical" value is the median over sections |
| Bands | Seven bands from 20 Hz to 20 kHz, relative to the sum of all bands |
| Correlation | Left/right correlation, overall, per band, and over time |
| Mono change | Level of the mono sum against the stereo file |

True peak is an estimate and always labelled dBTP; sample peak is labelled dBFS. Values that
cannot be measured (silence, very short files, bands above Nyquist) are `null` and shown as
"n/a". `ANALYSIS_VERSION` is raised when a method changes, so cached reports are renewed.

## Background work

Rows in SQLite are the queue. One mastering job runs at a time on the shared audio pool, so
ordinary renders keep moving and only one track is held in memory for mastering. Jobs can be
cancelled; the check happens between stages. Work that was running when the server stopped is
marked as failed with a clear message. At most six candidates may wait at once.

A region preview (up to 60 seconds; the page uses 15) processes 10 extra seconds before the
region, so compressors and filters are settled when it begins. Its loudness and checks cover
only that part, so it cannot be finalized or exported.

## Out-of-date masters

- **Older settings:** the chain or targets changed after a candidate was rendered.
- **Stale source:** the mix changed after the session was started. Exporting then needs an
  explicit confirmation, and "Master the current mix" starts over with the same settings.

Changes carry the settings revision they were based on. A change based on an old revision is
refused with 409, so two windows (or you and the assistant) cannot overwrite each other.

## Comparing by ear

Original, Mastered, and Reference are all loaded in the app's shared player, and only one is
audible. Switching is a short fade at the same position. With **Match loudness** on, louder
versions are turned down to the quietest one, in the player only. Nothing is turned up, so
matching cannot clip, and no file changes.

`PlaybackController.setComparison` takes any list of files, so version comparison (Prompt 8)
can reuse it.

## Speed and memory

Measured on a Mac with 8 GB of memory:

| Work | Time | Notes |
| --- | --- | --- |
| Render, 1 minute, 48 kHz stereo | 5 s | Profiler run |
| Render, 4 minutes, 48 kHz stereo | 31 to 51 s | While other builds and servers were running |
| Analysis, 4 minutes | 15 s | Same busy machine |

Peak memory for the 4 minute file was about 1.4 GB. Most time goes into true-peak
oversampling and loudness measurement. Use region previews while adjusting.

## Files

```
projects/<id>/references/                          reference tracks
projects/<id>/previews/mastering/<mastering-id>/   frozen source, candidates, waveform caches
projects/<id>/exports/                             delivery files
DATA_DIR/mastering_profiles.json                   your own profiles
```
