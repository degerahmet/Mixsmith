# Reference mastering

Pick a finished song you like, and Mixsmith moves your master part of the way toward it. The
goal is a similar balance, not a copy.

1. Import the reference under **Reference**. It is copied to the project's `references/`
   folder, never uploaded, and only measured.
2. The profile changes to Reference match, and the chain is rebuilt.
3. Compare Original, Mastered, and Reference at matched loudness.

## What is compared

| Area | Values |
| --- | --- |
| Tone | Seven bands, each relative to its own file, so loudness does not matter |
| Loudness | Integrated LUFS |
| Dynamics | Loudness range, typical crest factor, PLR, attacks per second |
| Stereo | Correlation, side to mid level |

The report names the largest differences, and says when the arrangements are too different for
a close match. Bands with almost no energy in either file are skipped.

## Controls

| Option | Default | Effect |
| --- | --- | --- |
| Tone match | 50% | Share of each band difference that is corrected |
| Largest correction | 3 dB | Hard limit per band, at most 6 dB |
| Match loudness | off | Uses the reference's loudness as the target when no target is set explicitly |
| Match dynamics | off | Sets compression from the crest factor difference |
| Match stereo width | off | Moves the side level halfway, between 0.7x and 1.3x |

Width is never increased for a mix that is already very wide (correlation below 0.3).

## Why not Matchering

[Matchering](https://pypi.org/project/matchering/) 2.0.6 was evaluated and not added:

- **License:** GPLv3 according to its PyPI metadata, while Mixsmith's own code is under the
  PolyForm Noncommercial license. GPLv3 does not allow extra restrictions such as
  "noncommercial" on a combined work that is distributed. Pedalboard, which Mixsmith already
  uses, is GPLv3 as well, so this question needs an answer before the open-source release;
  adding a second GPL dependency would only make it bigger.
- **Fit:** it matches spectrum, level, and width as one step. Mixsmith needs separate stages
  that can be explained, limited, bypassed, and edited.
- **Weight:** it adds `statsmodels` and `resampy`.

It could still be offered later as an optional, separately installed processor.
